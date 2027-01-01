# Table export

Tutti writes the data of a group as tables that open in Excel, LibreOffice, or any other spreadsheet program. The tables belong to the account export (ZIP on the account page, version 5). They are meant for reading, analysing, and processing further; to move groups to another Tutti installation, use the account import with `export.json`.

## Structure of the archive

```
export.json                              complete data for the import into Tutti
files/<Group>/buchhaltung/buchhaltung.json    the books for the import, with IBANs in clear text
files/<Group>/mitglieder/mitglieder.json      the member records for the import, with IBANs in clear text
tables/<Group>/<module>.xlsx             all tables of a module, one sheet per table
tables/<Group>/<module>/<table>.csv      the same tables as CSV
files/<Group>/…                          files (parts, logos, photos, receipts) the tables refer to
```

- `<Group>` is the name of the group; with two groups of the same name, the short name follows in square brackets.
- The module `allgemein` ("General") holds what belongs to no module: group, members, roles, history, loans, loan terms, short links, value lists, the role log, and former short names. Every module that is switched on has its own workbook (`## <Module>` below).
- `files/<Group>/` has the same folder name as `tables/<Group>/`.
- References to files appear in the tables as the full path of the file in the archive, exactly as it is (`files/<Group>/allgemein/logo.png`).
- `buchhaltung.json` lies with the group that leads the accounting. When several legal entities of an account keep separate books, each has a file of its own with its group.
- The older files `metadata/*.csv` stay in the archive for now.

## Joining the tables

Every row has its `id` in the first column. A reference to another row is called `<thing>_id` and has the readable name next to it (`person_id` and `person_name`). To join tables (in Excel with VLOOKUP or XLOOKUP, in LibreOffice with VLOOKUP), use the ID and not the name, because names are not unique. IDs are text and stored as text in the XLSX file so that Excel does not read them as numbers.

## Format of the CSV files

- UTF-8 with BOM so that Excel reads umlauts correctly. The separator is the semicolon; text with a semicolon or a line break is in quotation marks.
- Dates are written as `YYYY-MM-DD`. After every date column `<column>` comes `<column>_de` with the same day as `DD.MM.YYYY`, because many programs misread ISO dates. The `_de` column is not listed in the tables below; every column of type date has one.
- Times are written as `YYYY-MM-DD hh:mm:ss` in the **local time of the instance** (the time zone `TZ` of the Tutti installation), without a time zone.
- Decimal numbers use a point as the separator and no thousands separator.
- Booleans are `ja` and `nein` (German for yes and no).
- Text that a spreadsheet program would run as a formula (starting with `=`, `+`, `-`, `@`) gets a leading apostrophe.

## Format of the XLSX files

- One sheet per table; the header row is bold and frozen when scrolling, with a filter.
- Dates are real dates (format `YYYY-MM-DD`), times are real times in the local time of the instance (format `YYYY-MM-DD hh:mm:ss`), numbers are numbers. Here too, every date column is followed by its `_de` column.
- The same rules for booleans and formula protection as for CSV.
- A cell holds at most 32,767 characters: longer texts are cut at 32,000 characters in the XLSX (with `…[gekürzt]`) and complete in the CSV.

## Export of a single module

Besides the account export, the administration of every module (and "General") has the page **Export** at `/g/<slug>/admin/export/<module>`. The button "Export" builds a ZIP in the background with just that module of that group: the same tables (`tables/<group>/<module>.xlsx` and the CSV files) and the files they refer to (`files/<group>/…`), without `export.json`. The ZIP appears in the list of the page with state, time, size, expiry date and download. Like the account export it is available for 7 days and deleted in the night after that; only one export per module and group runs at a time. Exporting also works in an account that is read-only. If a running export gives no sign of life for 15 minutes, for example after a restart of the server, it counts as failed and a new one can start.

| Module | Setup right | Also needed |
|---|---|---|
| General | `gruppe.verwalten` | nothing, the general part has no read right |
| Sheet music | `noten.schreiben` | `noten.lesen` |
| Import | `import.verwenden` | nothing, the import has no read right |
| Inventory | `inventar.schreiben` | `inventar.lesen` |
| Organization | `organisation.vorlagen` | `organisation.lesen` |
| Committee | `ausschuss.vorlagen` | `ausschuss.lesen` |
| Member records | `mitglieder.einrichten` | `mitglieder.lesen` |
| Accounting | `buchhaltung.einrichten` | `buchhaltung.lesen` |

The export needs the setup right **and** the read right of the module, because it never holds more than the person sees in the app. Without one of them the page answers 403 (view, start and download), and the entry "Export" is not in the sidebar. A foreign group or a module that is switched off answers 404. The download checks the rights again and also requires the restricted rights the export was built with: whoever lacks one of them (or no longer holds it) does not see the export in the list, and the download answers 404. If someone switches the module off between start and run, the export ends as failed. While an export of the module runs (also one of someone else) the page disables the button and only says that one is running; a module export does not block the account export.

The same steps work through the API under `/api/v1/g/<slug>/export` (name the parts, list exports, start, download the ZIP), with the same rights and answers; see [API](api/endpunkte.md).

What a person may not see is not in the export of its module; the account export holds everything except a few personal details (in the accounting expense claims somebody has begun and remembered bank data) and is reserved for the owners of the account. Without the respective right the following is left out:

| Module | Right | Left out of the export |
|---|---|---|
| Committee | `ausschuss.vertraulich` | confidential topics, agenda items, decisions, tasks, links and documents including their files; the states of the minutes (`snapshot` in `committee_meetings` and `committee_meeting_versions`) lose their confidential entries, their checksum `snapshot_sha256` stays as stored and then no longer matches the shortened text. A visible item whose topic is confidential does not name the topic, and a bylaw version or decision that points to a hidden decision does not name its ID. |
| Organization | `organisation.helfer` | the tables `org_people` (card index of helpers) and `org_requests` (requests to helpers) and phone, email and note in `org_contacts` |
| Organization | `organisation.schichten` | the tables `org_info_sheets` and `org_info_sheet_prints` (info sheets with the phone of the contact person) and the default texts `print_texts` in `org_settings` |
| Organization | `organisation.feedback` | the table `org_feedback` and documents and photos that belong to a feedback entry (rows in `org_attachments` with their files) |
| Organization | `organisation.kasse` | the tables of the cash registers (`org_cash_registers`, `org_cash_lines`, `org_cash_counts`, `org_cash_expenses`, `org_cash_people`, `org_cash_confirmations`) and the drinks (`org_drink_articles`, `org_drink_deliveries`, `org_drink_delivery_items`), and the receipts and sheets of the registers (rows in `org_attachments` with their files) |
| Organization | `inventar.lesen`, `noten.lesen` | rows of `org_reservations` and `org_references` that point to objects of the inventory or the score archive, as long as the person may not read that module |
| Inventory | `inventar.freigeben` | the table `shares` (grants to other groups) |
| General | per kind | the table `history` only holds events of kinds whose history the person may read (for agenda items, topics, decisions and tasks of the committee that means `ausschuss.vertraulich`, for requests to helpers `organisation.helfer`), `loans` only loans of kinds they may see |
| General | `mitglieder.beitraege` | in the history of the members (`history`) fees only say that they changed, not which fee kind and which days |
| General | `ausschuss.lesen` or `buchhaltung.buchen` | the table `addresses` (address book); one of the permissions is enough while its module is on |

Sheet music and Import have no such restrictions: whoever may export them sees everything stored there in the app.

- For new modules: a table, column or file can demand a permission in its schema (`requires`), a row rule comes through `ModuleSpec.export_restrict`, a field of the history through `HistoryKind.restricted`; the rights a module looks at are named by `ModuleSpec.export_rights`.

## What is never exported

Secrets (access links, tokens, keys) and data of the sign-in provider (subject, the provider's e-mail address). Members appear with their names and the IDs of the app only.

## Columns and types

The `Column` below is the stable key; the heading in the files is its German name. Types: text, number, decimal, yes/no, date (`YYYY-MM-DD`), time (local time), ID (text).

## General

Workbook `allgemein.xlsx`.

### group

The settings of the group, exactly one row.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the group |
| `slug` | text | Short name used in addresses (`/g/<slug>`) |
| `name` | text | Name of the group |
| `account_id` | ID | ID of the account the group belongs to |
| `account_name` | text | Name of the account |
| `accounting_books_id` | ID | ID of the further books in the account the group belongs to (e.g. those of the friends' association), empty for the main books |
| `accounting_books_name` | text | Name of the club that keeps these further books, empty for the main books |
| `enabled_modules` | text | Modules that are switched on, separated by commas |
| `module_order` | text | Order of the modules in the menu, separated by commas |
| `print_primary_color` | text | Main colour of the print templates (`#rrggbb`) |
| `print_accent_color` | text | Accent colour of the print templates |
| `print_font` | text | Font of the print templates |
| `print_heading_font_name` | text | Name of the own heading font |
| `logo_original_name` | text | Original file name of the logo |
| `logo_uploaded_at` | time | When the logo was uploaded |
| `logo_file` | text | Path of the file in the archive (`files/<Group>/allgemein/logo.<extension>`) |
| `heading_font_file` | text | Path of the file in the archive (`files/<Group>/allgemein/heading-font.<extension>`) |
| `slip_signatures` | yes/no | Signature lines on loan and issue slips |
| `slip_guardian_line` | yes/no | Line for a parent or guardian on the slip |
| `created_at` | time | When the group was created |

### members

The members of the group, one row per membership. Without sign-in data of the provider (subject, e-mail address).

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the membership |
| `user_id` | ID | ID of the user |
| `display_name` | text | Display name |
| `instruments` | text | Instruments, separated by semicolons |
| `roles` | text | Names of the roles, separated by commas |
| `last_seen_on` | date | Day the member last used the app |
| `source` | text | Where the membership comes from: `manual` (taken in by the board) or `register` (made by the member administration, it ends with the person's area) |

### roles

The roles of the group with their permissions.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the role |
| `key` | text | Fixed key of a predefined role, empty for own roles |
| `name` | text | Name of the role |
| `permissions` | text | Keys of the permissions, separated by commas (`noten.lesen`) |

### member_roles

Which member holds which role, one row per pair.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | Composed of `<membership_id>:<role_id>` |
| `membership_id` | ID | ID of the membership (`members.id`) |
| `user_id` | ID | ID of the user |
| `display_name` | text | Name of the member |
| `role_id` | ID | ID of the role (`roles.id`) |
| `role_name` | text | Name of the role |
| `source` | text | Where the role comes from: `manual` (given by the board) or `register` (given by a running function of the member administration, it ends with the function) |

### history

The history of all objects of the group (sheet music, inventory, loans …), oldest event first.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the event |
| `seq` | number | Running number, orders events of the same moment |
| `occurred_at` | time | When the event happened |
| `kind` | text | Kind of the object (`<module>.<object>`) |
| `object_id` | ID | ID of the object, even if it has been deleted since |
| `event` | text | Kind of the event |
| `user_id` | ID | ID of the user who caused it |
| `user_name` | text | Name of the user at the time of the event |
| `data` | text | Details as JSON |
| `note` | text | Note on the event |
| `origin` | text | Origin: `web`, `app` or `assistant` (AI assistant through the MCP server); empty for automatic changes and for events from before #1458 |

### loans

Every loan or issue of every module, open and returned, older first. Refers to objects through `kind` and `object_id`; `object_label` is their name today (empty if the object has been deleted).

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the loan |
| `kind` | text | Kind of the object (`<module>.<object>`) |
| `object_id` | ID | ID of the object |
| `object_label` | text | Name of the object |
| `quantity` | number | Number of units, 1 for a single object |
| `stock` | yes/no | Comes from a stock |
| `written_off` | yes/no | Written off as lost, not returned |
| `recipient_kind` | text | `member` (member of the group), `register` (person of the member register) or `text` (free text) |
| `recipient_membership_id` | ID | ID of the recipient's membership, empty for free text or after leaving |
| `recipient_user_id` | ID | ID of the recipient's user |
| `recipient_register_person_id` | ID | ID of the person in the member register (`register_people`), empty without a link (#721) |
| `recipient_name` | text | Name of the recipient |
| `recipient_contact` | text | Contact details of the recipient |
| `issued_on` | date | Day of issue |
| `issued_by_id` | ID | ID of the user who issued it |
| `issued_by_name` | text | Name of the issuer |
| `due_on` | date | Day the return is due |
| `returned_on` | date | Day of return, empty while open |
| `returned_by_id` | ID | ID of the user who took it back |
| `returned_by_name` | text | Name of the person who took it back |
| `condition_out` | text | Condition at issue (key) |
| `condition_in` | text | Condition at return (key) |
| `note` | text | Note |
| `confirmed_at` | time | When the recipient confirmed receipt in the app |
| `confirmed_terms` | text | Copy of the loan terms that were confirmed |
| `created_at` | time | When the loan was created |

### loan_terms

The loan terms of the group, one text per area.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the entry |
| `scope` | text | Area (`noten`, `inventar.instrument` …) |
| `text` | text | Text of the terms |
| `updated_at` | time | When last changed |
| `updated_by_id` | ID | ID of the user who last changed it |
| `updated_by_name` | text | Name of that user |

### object_links

The short links of objects (QR codes on printed labels). The code is part of the printed address `/l/<code>`, no secret, and grants no permissions.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the short link |
| `code` | text | Code of the short link |
| `kind` | text | Kind of the object (`<module>.<object>`) |
| `object_id` | ID | ID of the object |
| `created_at` | time | When the short link was created |

### value_lists

The lists the group chooses values from (manufacturers, models, locations, shops, circles), one row per value.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | Composed of `<list_id>:<position>` |
| `list_id` | ID | ID of the list |
| `kind` | text | Kind of the list (`manufacturer`, `model`, `location`, `shop`, `circle`) |
| `scope` | text | Scope: empty for the whole group, otherwise the area (for models `<area>/<manufacturer>`) |
| `position` | number | Place in the list, from 1 |
| `value` | text | The value |

### role_audit

Who changed which role or assignment when, oldest first.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the entry |
| `at` | time | When it was changed |
| `actor_id` | ID | ID of the user who made the change |
| `actor_name` | text | Name of that user |
| `action` | text | Kind of change |
| `subject` | text | Role or member concerned |
| `detail` | text | Details as text, only in older entries |
| `detail_data` | text | Details as JSON (role names, permissions) |
| `origin` | text | Origin: `web`, `app` or `assistant` (AI assistant through the MCP server); empty for automatic changes and for entries from before #1458 |

### slug_aliases

Former short names of the group; old addresses redirect to the current one.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the former short name |
| `slug` | text | Former short name in addresses (`/g/<slug>`) |
| `created_at` | time | When the short name was given up by a rename |

### addresses

The address book of the group: other clubs, companies and offices it writes to (#1435).

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `name` | text | Club or name |
| `contact_person` | text | Contact person |
| `address` | text | Street, postcode and town as lines |
| `email` | text | Email address |
| `salutation` | text | Salutation as a whole line |
| `note` | text | Note, never printed in a letter |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

## Sheet music

Workbook `noten.xlsx`. The module exports everything the score archive stores. Not included are the download jobs for folders (`FolderExport`, short-lived copies of what the tables already hold) and the deletion marks of the offline sync (`SyncDeletion`, plain bookkeeping). The public share link of a setlist is a secret and is not exported, only whether it is set up and until when it is valid. Works of the account for which the group has no score set are not exported. The PDFs of the parts and the receipts are in `files/<Group>/<score set>/`, the tables name their path in the archive.

### pieces

The works the group's score sets refer to, one row per work. Works of other groups of the account are left out.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the work |
| `title` | text | Title |
| `composer` | text | Composer |
| `arranger` | text | Arranger |
| `publisher` | text | Publisher |
| `genre` | text | Genre |
| `gema_work_number` | text | GEMA work number |
| `duration_seconds` | number | Duration in seconds |
| `difficulty` | text | Difficulty |
| `tags` | text | Tags, separated by semicolons |
| `tempo_bpm` | number | Tempo in beats per minute |
| `time_signature` | text | Time signature (`6/8`) |
| `musical_key` | text | Key as a short code (`Eb`, `F#m`) |
| `musical_key_name` | text | Key written out (`Es-Dur`) |
| `is_reference` | yes/no | The work comes from the operator's reference catalog, not from the account |

### score_sets

The group's score sets with purchase data and receipt.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the score set |
| `piece_id` | ID | ID of the work (`pieces`) |
| `piece_title` | text | Title of the work |
| `archive_number` | text | Archive number |
| `storage_location` | text | Where the paper scores are kept |
| `status` | text | Completeness (`complete`, `incomplete`, `missing`) |
| `file_count` | number | Number of files (`score_files`) |
| `purchase_date` | date | Purchase date |
| `purchase_shop` | text | Shop or publisher it was bought from |
| `invoice_number` | text | Invoice number |
| `purchase_cost` | decimal | Cost in euros |
| `receipt_filename` | text | File name of the receipt |
| `receipt_content_type` | text | File type of the receipt |
| `receipt_size_bytes` | number | Size of the receipt in bytes |
| `receipt_file` | text | Path of the receipt in the archive (`files/<Group>/<score set>/beleg-<name>`) |
| `publisher_url` | text | Web page of the publisher for this edition |
| `recording_url` | text | Web address of a recording |
| `created_at` | time | When the score set was created |

### score_set_lineup

The expected lineup of a score set: one row per instrument and tuning with the parts that should exist.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `score_set_id` | ID | ID of the score set |
| `score_set_title` | text | Title of the work |
| `instrument_id` | ID | ID of the instrument |
| `instrument_name` | text | Name of the instrument |
| `tuning` | text | Tuning (`B`, `Es`), empty for none |
| `parts` | text | Expected parts (`1; 2; Solo`), empty for a single part |

### score_files

The files of a score set, one row per PDF: parts, full scores and other files.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the file |
| `score_set_id` | ID | ID of the score set |
| `score_set_title` | text | Title of the work |
| `role` | text | Kind of file (`score`, `part`, `other`) |
| `instrument_id` | ID | ID of the instrument, empty for other files |
| `instrument_name` | text | Name of the instrument |
| `tuning` | text | Tuning |
| `part` | text | Part (`1`, `Solo`) |
| `label` | text | Label as the interface shows it (`Klarinette in B 2`) |
| `page_count` | number | Number of pages |
| `size_bytes` | number | Size in bytes |
| `sha256` | text | Checksum of the file |
| `uploaded_by_id` | ID | ID of the user who uploaded the file |
| `uploaded_by_name` | text | Name of that user |
| `created_at` | time | When the file was uploaded |
| `file` | text | Path of the file in the archive (`files/<Group>/<score set>/<part>.pdf`) |

### score_set_comments

The notes on score sets (for example which part is missing), oldest first.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the note |
| `score_set_id` | ID | ID of the score set |
| `score_set_title` | text | Title of the work |
| `author_id` | ID | ID of the user who wrote it |
| `author_name` | text | Name of that user |
| `body` | text | Text of the note |
| `created_at` | time | When it was written |

### setlist_types

The types a setlist can have (concert, rehearsal, parade or custom), in the order of the group.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the type |
| `name` | text | Name |
| `position` | number | Place in the list, from 0 |
| `setlist_count` | number | How many setlists have this type |
| `created_at` | time | When the type was created |

### setlists

The group's setlists and the folders of the repertoire (`kind` = `repertoire`).

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the setlist |
| `name` | text | Name |
| `kind` | text | Kind (`event` for an event or rehearsal, `repertoire` for a folder) |
| `type_id` | ID | ID of the type (`setlist_types`), empty for folders |
| `type_name` | text | Name of the type, e.g. Concert, empty for folders |
| `event_date` | date | Date of the event or rehearsal, empty for folders |
| `location` | text | Place |
| `status` | text | `planned` or `played` |
| `sort_mode` | text | How the pieces are ordered (`manual`, `alphabetical`) |
| `entry_count` | number | Number of entries (`setlist_entries`) |
| `played_at` | time | When the setlist was closed as played |
| `played_snapshot` | text | State of the list when it was closed, as JSON |
| `share_active` | yes/no | A public share link is set up (not the link itself) |
| `share_expires_at` | time | Until when the share link is valid |
| `share_show_recordings` | yes/no | The share link also shows the recordings |
| `recordings` | text | Own recordings of the event as JSON (list with `label` and `url`) |
| `created_at` | time | When the setlist was created |

### setlist_entries

The lines of the setlists and folders in order: pieces and headings.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the entry |
| `setlist_id` | ID | ID of the setlist |
| `setlist_name` | text | Name of the setlist |
| `position` | number | Place in the list, from 0 |
| `kind` | text | `piece` or `heading` |
| `score_set_id` | ID | ID of the score set for a piece |
| `score_set_title` | text | Title of the work |
| `text` | text | Text of a heading |
| `added_at` | time | When the entry came into the list |

### setlist_templates

The saved templates for setlists (`kind` = `event`) and folders (`kind` = `repertoire`).

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the template |
| `name` | text | Name, unique per kind |
| `kind` | text | `event` for a setlist template, `repertoire` for a folder template |
| `entry_count` | number | Number of entries (`setlist_template_entries`) |
| `created_at` | time | When the template was created |

### setlist_template_entries

The lines of the templates in order: pieces and headings.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the entry |
| `template_id` | ID | ID of the template |
| `template_name` | text | Name of the template |
| `position` | number | Place in the list, from 0 |
| `kind` | text | `piece` or `heading` |
| `score_set_id` | ID | ID of the score set for a piece, empty once it was deleted |
| `score_set_title` | text | Title of the work when the template was saved |
| `text` | text | Text of a heading |

### part_requests

The missing parts (#1467): which part somebody needs on paper and how far it is.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the request |
| `membership_id` | ID | ID of the membership, empty for somebody without an account |
| `person_name` | text | Who needs the music |
| `score_set_id` | ID | ID of the score set, empty for a piece that is not in the archive (any more) |
| `title` | text | Title of the piece |
| `instrument_id` | ID | ID of the instrument |
| `instrument_name` | text | Name of the instrument |
| `tuning` | text | Tuning |
| `part` | text | Part name |
| `reason` | text | `lost`, `no_printer` (cannot print it), `never_received` or `other` |
| `note` | text | Remark for the music librarian |
| `status` | text | `open`, `ready` (for pickup), `handed_over` or `declined` (rejected) |
| `answer` | text | Message of the music librarian |
| `created_by_id` | ID | ID of the user who entered it |
| `created_by_name` | text | Name of that user |
| `created_at` | time | When it was asked for |
| `status_at` | time | Since when the status holds |

## Import

Workbook `import.xlsx`. The module stores the PDFs uploaded to the import assistant until they are confirmed or deleted after the retention period. The PDFs are in `files/<Group>/import/<ID8>-<name>`, with the first eight characters of the job ID before the file name. Purely operational fields of the processing are not exported (`heartbeat_at`, the upload's `stored_name`).

### import_jobs

The group's import jobs, one row per uploaded PDF.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the job |
| `filename` | text | File name of the upload |
| `sha256` | text | Checksum of the file |
| `size_bytes` | number | Size in bytes |
| `page_count` | number | Number of pages |
| `status` | text | State of the job (`queued`, `running`, `done`, `failed`) |
| `progress` | number | Progress in percent |
| `message` | text | Message, for example the reason of a failure |
| `attempts` | number | Number of attempts |
| `created_by_id` | ID | ID of the user who uploaded |
| `created_by_name` | text | Name of that user |
| `created_at` | time | When it was uploaded |
| `started_at` | time | When processing began |
| `finished_at` | time | When it ended |
| `suggested_title` | text | Suggested title |
| `suggested_composer` | text | Suggested composer |
| `suggested_arranger` | text | Suggested arranger |
| `suggestion_confidence` | decimal | Confidence of the suggestion, 0 to 1 |
| `suggested_piece_id` | ID | ID of the work in the account's catalogue, not necessarily in `pieces` (which only holds works with a score set of this group) |
| `suggested_piece_title` | text | Title of that work, so the row stays readable without `pieces` |
| `target_score_set_id` | ID | ID of the score set chosen at the upload |
| `target_score_set_title` | text | Title of the work of that score set |
| `source_metadata` | text | Fields forScore kept for the PDF, as JSON |
| `setlist_id` | ID | ID of the draft setlist of the forScore upload |
| `setlist_name` | text | Name of that setlist |
| `setlist_placeholder` | text | Text of the placeholder in the setlist |
| `file` | text | Path of the PDF in the archive (`files/<Group>/import/<name>`) |

### import_pages

The header text the text recognition found on each page of a job.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the page |
| `job_id` | ID | ID of the job |
| `job_filename` | text | File name of the job |
| `page_number` | number | Page number, from 1 |
| `header_text` | text | Text recognised at the top of the page |
| `source` | text | Where the text came from (`text` text layer, `ocr` recognition, `none` nothing readable) |
| `rotation` | number | Turn in degrees that made the page readable |

### import_parts

The parts the assignment recognised in a job.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the part |
| `job_id` | ID | ID of the job |
| `job_filename` | text | File name of the job |
| `position` | number | Order of the parts in the PDF |
| `instrument_id` | ID | ID of the recognised instrument |
| `instrument_name` | text | Name of the instrument |
| `tuning` | text | Tuning |
| `part` | text | Part (`1`, `Solo`) |
| `pages` | text | Pages of the part in the PDF, separated by semicolons |
| `confidence` | decimal | Confidence of the recognition, 0 to 1 |
| `uncertain` | yes/no | The recognition is uncertain and needs a check |
| `vision_suggested` | yes/no | The instrument came from the image recognition |

## Inventory

Workbook `inventar.xlsx`. Only present when the module is switched on. The export has the group's own items, retired ones too, with every detail including the purchase and replacement values. Items that other groups shared with this group are in the export of their owner. Loans, history (log), short links, and value lists (makers, models, locations, shops) are in the part `allgemein`; the sync rows of the app for offline use are not part of the data and are left out. Also left out on purpose are the items' `receipt_*` (unused, receipts are files with `purchase_receipt`) and `change_seq` (sync counter) and the files' `stored_name`, `preview_stored_name` and `preview_size_bytes` (internal names and sizes of the copies).

### categories

The categories of the areas, in the order of their area.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the category |
| `area` | text | Key of the area (`instrument`, `clothing`, `office`, `technology`, `event`, `other`) |
| `area_name` | text | Name of the area |
| `name` | text | Name of the category |
| `number_prefix` | text | Prefix of new inventory numbers in this category |
| `position` | number | Place in the list of the area |
| `check_interval_months` | number | Default time between two inspections in months |
| `check_kinds` | text | Allowed kinds of inspection, separated by `; ` |
| `check_intervals` | text | Allowed inspection intervals in months, separated by `; ` |
| `size_options` | text | Sizes the items come in, in this order, separated by `; ` |
| `free_fields` | text | Fields that also accept values outside the list, separated by `; ` |
| `value_options` | text | Values of the other listed fields (colour, cut …) as JSON |
| `created_at` | time | When the category was created |

### items

The group's items, one row per item (per stock for stocks), by inventory number.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the item |
| `number` | text | Inventory number, unique per group |
| `name` | text | Name |
| `area` | text | Key of the area |
| `area_name` | text | Name of the area |
| `category_id` | ID | ID of the category |
| `category_name` | text | Name of the category |
| `parent_id` | ID | ID of the main item when the item is part of a set (case, mouthpiece) |
| `parent_number` | text | Inventory number of the main item |
| `parent_name` | text | Name of the main item |
| `manufacturer` | text | Manufacturer |
| `model` | text | Model |
| `serial_number` | text | Serial number |
| `quantity` | number | Quantity for stocks, otherwise 1 |
| `unit` | text | Unit of the quantity (piece …) |
| `condition` | text | Condition as a key (`new`, `very_good`, `good`, `used`, `needs_repair`, `defective`) |
| `location` | text | Location |
| `last_checked_on` | date | Day of the last inspection or service |
| `check_interval_months` | number | Inspection interval of this item in months, taking precedence over the category's |
| `check_kind` | text | Kind of inspection |
| `replacement_value` | decimal | Replacement value in euros (insurance) |
| `details` | text | Further fields of the area as JSON (tuning, size, colour, cut …) |
| `instrument_id` | ID | ID of the instrument from the shared list |
| `instrument_name` | text | Name of that instrument |
| `note` | text | Notes |
| `retired_on` | date | Day of retirement, empty for items in stock |
| `retired_reason` | text | Reason for retirement |
| `purchase_date` | date | Purchase date |
| `purchase_shop` | text | Shop |
| `invoice_number` | text | Invoice number |
| `purchase_cost` | decimal | Purchase cost in euros |
| `created_at` | time | When the item was created |
| `updated_at` | time | Time of the last change |

### item_attachments

The photos and documents of the items (manuals, invoices, inspection reports). The files are in the archive, the preview images are not.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the file |
| `item_id` | ID | ID of the item |
| `item_number` | text | Inventory number of the item |
| `item_name` | text | Name of the item |
| `maintenance_id` | ID | ID of the maintenance record the file belongs to |
| `kind` | text | Kind: `photo` or `document` |
| `title` | text | Title |
| `filename` | text | Name of the uploaded file |
| `content_type` | text | File type (MIME) |
| `size_bytes` | number | Size in bytes |
| `sha256` | text | Checksum of the file (SHA-256) |
| `position` | number | Place in the order on the item |
| `is_cover` | yes/no | Whether the photo is the cover shown in lists |
| `purchase_receipt` | yes/no | Whether the document is the receipt of the purchase |
| `created_by_id` | ID | ID of the user who uploaded the file; empty when they are no member of this group (they left or belong to a partner group) |
| `created_by_name` | text | Name of that user |
| `created_at` | time | When the file was uploaded |
| `updated_at` | time | Time of the last change |
| `file` | text | Path of the file in the archive (`files/<Group>/inventar/<ID>-<file name>`), empty when the stored file is missing |

### maintenance

Services, repairs, and inspections of the items, plus the damage and loss reports of members, oldest first.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the record |
| `item_id` | ID | ID of the item |
| `item_number` | text | Inventory number of the item |
| `item_name` | text | Name of the item |
| `kind` | text | Kind: `maintenance`, `repair`, or `inspection` |
| `status` | text | Status: `open`, `in_progress`, `done`, or `deferred` |
| `description` | text | Damage or work |
| `reported_on` | date | Day of the report |
| `done_on` | date | Day it was done |
| `result` | text | Result |
| `provider` | text | Workshop, company, or person who did the work |
| `invoice_number` | text | Invoice number |
| `cost` | decimal | Cost in euros |
| `next_due_on` | date | Agreed day of the next inspection, taking precedence over the interval of the category |
| `check_kind` | text | Kind of inspection for inspections |
| `note` | text | Notes |
| `report_kind` | text | For a member's report: `damage` or `loss`, otherwise empty |
| `reported_by_id` | ID | User ID of the member who reported; empty when they left the group or belong to a partner group |
| `reported_by_name` | text | Name of that member; for a partner group only the name of the group |
| `report_text` | text | Text of the report as the member sent it |
| `created_at` | time | When the record was created |
| `updated_at` | time | Time of the last change |

### shares

The grants the group gives to other groups of the account. Grants received are in the export of the granting group.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the grant |
| `recipient_group_id` | ID | ID of the group that gets access |
| `recipient_group_name` | text | Name of that group |
| `category_id` | ID | ID of the category the grant is limited to; empty for the whole inventory |
| `category_name` | text | Name of that category |
| `level` | text | Level: `read` (view), `issue` (issue), or `write` (change) |
| `created_at` | time | When the grant was created |
| `updated_at` | time | Time of the last change |

### counts

The stocktakings (counts of an area or location), oldest first.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the stocktaking |
| `area` | text | Key of the area counted, empty for all areas |
| `area_name` | text | Name of that area |
| `location` | text | Location counted, empty for all locations |
| `note` | text | Notes |
| `started_at` | time | Time it started |
| `started_by_id` | ID | ID of the user who started it |
| `started_by_name` | text | Name of that user |
| `finished_at` | time | Time it was finished, empty while it runs |
| `finished_by_id` | ID | ID of the user who finished it |
| `finished_by_name` | text | Name of that user |
| `updated_at` | time | Time of the last change |

### count_entries

The lines of the stocktakings, one per item. Number, name, and unit are those from the start of the count and stay even if the item is deleted later.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the line |
| `count_id` | ID | ID of the stocktaking |
| `item_id` | ID | ID of the item; empty if it was deleted |
| `number` | text | Inventory number at the start |
| `name` | text | Name at the start |
| `unit` | text | Unit |
| `single` | yes/no | Whether it is a single item (found or missing) rather than a stock |
| `listed` | yes/no | Whether the item was on the list from the start; “no” means it was found and added while counting |
| `expected_quantity` | number | Target quantity at the start |
| `shelf_quantity` | number | Target quantity of a stock at the moment it was counted (stock without issued units), otherwise empty |
| `counted_quantity` | number | Quantity counted, 0 means missing, empty while not checked |
| `condition` | text | Condition seen while counting, as a key |
| `note` | text | Remark or measure |
| `checked_at` | time | When the line was checked |
| `checked_by_id` | ID | ID of the user who checked the line |
| `checked_by_name` | text | Name of that user |

## Committee

Workbook `ausschuss.xlsx`. All tables start with `committee_`. The documents are files in `files/<Group>/ausschuss/documents/`, the PDFs of sent letters in `files/<Group>/ausschuss/letters/`, the column `file` names their path in the archive (links have no file, only the address in `url`). Confidential topics, agenda items and documents are included and carry the column `confidential` set to `ja`, because the account export is for the owners of the account. Points in time (`created_at`, `signed_at` and others) are in the local time of the instance, times of day without a date are text `HH:MM`. Not exported: the deletion records for the sync of the app, what former ids in imported minutes mean (`committee_stored_ids`, it travels in `export.json`) and the preview images of the documents (they are made from the original again).

### committee_offices

The offices of the club by its regulations, one row per office.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `name` | text | Name of the office |
| `seats_min` | number | Fewest people who hold the office at the same time |
| `seats_max` | number | Most people who hold the office at the same time |
| `in_committee` | yes/no | The office is part of the committee (not for e.g. auditors) |
| `appointment` | text | How the office is filled: `elected` or `appointed` |
| `term_years` | number | Length of a term in years |
| `is_chair` | yes/no | The office is the chair |
| `position` | number | Place in the order |
| `bylaw_ref` | text | Place in the regulations as typed (`§ 8 Abs. 2`) |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_settings

The settings of the module, exactly one row (defaults when nothing is stored).

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the group |
| `next_assembly_on` | date | Day of the next general meeting, entered by hand |
| `hint_many_offices` | yes/no | Show a hint when somebody holds many offices |
| `hint_chair_staffing` | yes/no | Show a hint when the chair is not filled |
| `hint_auditor_in_committee` | yes/no | Show a hint when auditors sit in the committee |
| `sign_without_drawing` | yes/no | A signature may be a plain confirmation |
| `sign_on_device` | yes/no | The keeper of the minutes may collect the signature of a person without an account on their device |
| `reminders_enabled` | yes/no | Reminder mail to the responsibles before a meeting is on (default: off) |
| `reminder_days_before` | number | How many days before the meeting the reminder goes out (1 to 14) |
| `reminder_hour` | number | Hour of the day (0 to 23, local time) the reminder goes out |
| `letter_sender` | text | Sender above the address of the letters |
| `letter_footer` | text | Footer of the letters, a blank line starts the next column |
| `updated_at` | time | Time of the last change |

### committee_seats

The seats of the committee, one row per person and term; ended seats stay as the chronicle.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `office_id` | ID | ID of the office (`committee_offices`), empty without one |
| `office_name` | text | Name of the office |
| `membership_id` | ID | ID of the membership (person), empty for a name without an account |
| `name` | text | Name (person): display name of the membership or the name typed in |
| `short_name` | text | Nickname the minutes use |
| `function` | text | Function in the committee (e.g. `Kassier`) |
| `kind` | text | How the person came to the seat: `elected`, `appointed`, `by_election` or `acting` |
| `elected_on` | date | Start of the term |
| `elected_until` | date | End of the term |
| `active_from` | date | First day in the seat |
| `active_to` | date | Last day in the seat, empty while it is held |
| `position` | number | Place in the order |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_rubrics

The rubrics of the agenda of the group (`Vorstand`, `Finanzen`), archived ones too.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `name` | text | Name of the rubric |
| `position` | number | Place in the order |
| `archived` | yes/no | The rubric is archived |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_rubric_responsibles

Who is responsible for a rubric, one row per person. The responsibles of a rubric apply to all its topics.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `rubric_id` | ID | ID of the rubric (`committee_rubrics`) |
| `rubric_name` | text | Name of the rubric |
| `membership_id` | ID | ID of the membership (person) |
| `member_name` | text | Name (person): display name of the membership |
| `created_at` | time | Time it was created |

### committee_templates

The templates meetings are made from, with the rules a meeting takes over.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `name` | text | Name of the template |
| `title` | text | Title a meeting made from it starts with |
| `location` | text | Place |
| `starts_at` | text | Start as `HH:MM` |
| `ends_at` | text | End as `HH:MM` |
| `is_default` | yes/no | Default template of the group |
| `quorum_mode` | text | Kind of quorum: `share` (share of the members) or `any` (anybody) |
| `quorum_numerator` | number | Numerator of the required share |
| `quorum_denominator` | number | Denominator of the required share |
| `online_counts` | yes/no | People taking part online count as present |
| `default_majority` | text | Majority a new decision starts with: `simple`, `two_thirds` or `three_quarters` |
| `casting_vote` | yes/no | The chair decides on a tie |
| `chair_from_offices` | yes/no | The chair of the offices is suggested as chair of the meeting |
| `signature_lines` | text | Roles of the signature lines under the minutes (`chair`, `minutes`, `other`), separated by commas |
| `kind` | text | `committee` (committee sitting) or `general_assembly` (general meeting) |
| `notice_days` | number | Days before the meeting by which the invitation has to be out |
| `notice_form` | text | Form of the invitation (free text) |
| `motion_days` | number | Days before the meeting by which motions have to be in |
| `extraordinary` | yes/no | Extraordinary meeting (shorter periods) |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_template_sections

The rubrics of a template in their order, with building blocks and text preset.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `template_id` | ID | ID of the template (`committee_templates`) |
| `template_name` | text | Name of the template |
| `rubric_id` | ID | ID of the rubric (`committee_rubrics`) |
| `rubric_name` | text | Name of the rubric |
| `position` | number | Place in the order |
| `blocks` | text | Building blocks of the rubric (`appointments`, `birthdays`), separated by commas |
| `preset` | text | Markdown a new item's preparation starts with |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_meetings

The meetings with status, leadership, rules and, once closed, the snapshot of the minutes.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `title` | text | Title |
| `day` | date | Day of the meeting |
| `starts_at` | text | Start as `HH:MM` |
| `ends_at` | text | End as `HH:MM` |
| `location` | text | Place |
| `online_url` | text | Address for taking part online |
| `status` | text | `planned`, `running`, `review`, `signing`, `final` or `cancelled` |
| `chair_membership_id` | ID | ID of the membership (chair), empty for a name without an account |
| `chair_name` | text | Name (chair): display name of the membership or the name typed in |
| `minutes_by_membership_id` | ID | ID of the membership (keeper of the minutes), empty for a name without an account |
| `minutes_by_name` | text | Name (keeper of the minutes): display name of the membership or the name typed in |
| `template_id` | ID | ID of the template (`committee_templates`), empty without one |
| `template_name` | text | Name of the template |
| `previous_meeting_id` | ID | ID of the meeting before (`committee_meetings`) |
| `previous_meeting_title` | text | Title of the meeting before |
| `imported` | yes/no | Minutes taken over from before Tutti |
| `published_on` | date | Day the invitation was published (general meeting) |
| `voters_present` | number | Number of voters present (general meeting) |
| `guests` | number | Number of guests (general meeting) |
| `quorum_mode` | text | Kind of quorum: `share` (share of the members) or `any` (anybody) |
| `quorum_numerator` | number | Numerator of the required share |
| `quorum_denominator` | number | Denominator of the required share |
| `online_counts` | yes/no | People taking part online count as present |
| `default_majority` | text | Majority a new decision starts with: `simple`, `two_thirds` or `three_quarters` |
| `casting_vote` | yes/no | The chair decides on a tie |
| `chair_from_offices` | yes/no | The chair of the offices is suggested as chair of the meeting |
| `signature_lines` | text | Roles of the signature lines under the minutes (`chair`, `minutes`, `other`), separated by commas |
| `kind` | text | `committee` (committee sitting) or `general_assembly` (general meeting) |
| `notice_days` | number | Days before the meeting by which the invitation has to be out |
| `notice_form` | text | Form of the invitation (free text) |
| `motion_days` | number | Days before the meeting by which motions have to be in |
| `extraordinary` | yes/no | Extraordinary meeting (shorter periods) |
| `finalised_at` | time | Time the minutes were closed |
| `finalised_by_id` | ID | ID of the user (closing) |
| `finalised_by_name` | text | Name of the user (closing) |
| `snapshot` | text | State when closed (appointments, attendance, tasks; birthdays only in minutes closed before 2026-12-23) as JSON |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_meeting_versions

Earlier closed versions of the minutes, kept when they were reopened.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `meeting_id` | ID | ID of the meeting (`committee_meetings`) |
| `meeting_title` | text | Title of the meeting |
| `snapshot` | text | The state then as JSON |
| `snapshot_sha256` | text | SHA-256 of the state |
| `finalised_at` | time | Time it was closed then |
| `finalised_by_id` | ID | ID of the user (closing) |
| `finalised_by_name` | text | Name of the user (closing) |
| `reopened_at` | time | Time it was reopened |
| `reopened_reason` | text | Reason for reopening |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_attendances

How a person took part in a meeting, one row per person and meeting.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `meeting_id` | ID | ID of the meeting (`committee_meetings`) |
| `meeting_title` | text | Title of the meeting |
| `membership_id` | ID | ID of the membership (person), empty for a name without an account |
| `name` | text | Name (person): display name of the membership or the name typed in |
| `status` | text | `expected`, `present`, `online`, `excused`, `absent` or `guest` |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_sections

The rubrics inside a meeting, with the name they had when it was made.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `meeting_id` | ID | ID of the meeting (`committee_meetings`) |
| `meeting_title` | text | Title of the meeting |
| `rubric_id` | ID | ID of the rubric (`committee_rubrics`), empty if it was deleted |
| `name` | text | Name of the rubric when the meeting was made |
| `position` | number | Place in the order |
| `blocks` | text | Building blocks (`appointments`, `birthdays`), separated by commas |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_topics

The topics of the topic store that live across meetings, including motions to general meetings.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `title` | text | Title |
| `description` | text | Description |
| `rubric_id` | ID | ID of the rubric (`committee_rubrics`) |
| `rubric_name` | text | Name of the rubric |
| `status` | text | `requested`, `scheduled`, `deferred` or `done` |
| `requested_by_membership_id` | ID | ID of the membership (requested by), empty for a name without an account |
| `requested_by_name` | text | Name (requested by): display name of the membership or the name typed in |
| `wanted_for` | date | Day of the meeting the topic is wanted for |
| `confidential` | yes/no | Confidential topic |
| `is_motion` | yes/no | Motion of a member to a general meeting |
| `received_on` | date | Day the motion came in |
| `motion_by` | text | Who put the motion, as text |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_topic_responsibles

Who is responsible for a topic, one row per person, in addition to the responsibles of the rubric. Confidential topics are included as in `committee_topics`, so their responsibles are listed too (see `confidential` there).

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `topic_id` | ID | ID of the topic (`committee_topics`) |
| `topic_title` | text | Title of the topic |
| `membership_id` | ID | ID of the membership (person) |
| `member_name` | text | Name (person): display name of the membership |
| `created_at` | time | Time it was created |

### committee_reminders_sent

The reminder mails to the responsibles before a meeting, one row per meeting and person. A row without `sent_at` is a mail that was not delivered and is tried again (at most 3 attempts).

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `meeting_id` | ID | ID of the meeting (`committee_meetings`) |
| `meeting_title` | text | Title of the meeting |
| `meeting_day` | date | Day of the meeting |
| `membership_id` | ID | ID of the membership (person) |
| `member_name` | text | Name (person): display name of the membership |
| `sent_at` | time | Time the mail was sent, empty after a failed attempt |
| `attempts` | number | Number of attempts, the first included |
| `last_attempt_at` | time | Time of the latest attempt |

### committee_items

The agenda items with preparation and result.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `meeting_id` | ID | ID of the meeting (`committee_meetings`) |
| `meeting_title` | text | Title of the meeting |
| `section_id` | ID | ID of the rubric in the meeting (`committee_sections`) |
| `section_name` | text | Name of the rubric in the meeting |
| `topic_id` | ID | ID of the topic (`committee_topics`), empty without one |
| `topic_title` | text | Title of the topic |
| `title` | text | Title of the item |
| `preparation` | text | Markdown written before the meeting |
| `result` | text | Markdown added in the meeting |
| `outcome` | text | `open`, `done` or `deferred` |
| `confidential` | yes/no | Confidential item (holds for its decisions, tasks and documents) |
| `position` | number | Place in the order |
| `version` | number | Counts every change |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_decisions

The decisions of the meetings, numbered per year, with votes, amount and condition.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `meeting_id` | ID | ID of the meeting (`committee_meetings`) |
| `meeting_title` | text | Title of the meeting |
| `item_id` | ID | ID of the agenda item (`committee_items`) |
| `item_title` | text | Title of the item |
| `year` | number | Year of the meeting |
| `number` | number | Running number in the year, empty until the meeting is closed |
| `text` | text | Wording of the decision |
| `result` | text | `accepted` or `rejected` |
| `votes_yes` | number | Votes in favour |
| `votes_no` | number | Votes against |
| `votes_abstain` | number | Abstentions |
| `majority` | text | Majority needed: `simple`, `two_thirds` or `three_quarters` |
| `casting_vote_used` | yes/no | The chair broke a tie |
| `casting_vote_for` | text | Result the casting vote went for (`accepted` or `rejected`) |
| `quorate_at_decision` | yes/no | The committee was quorate; empty when unknown |
| `kind` | text | `general`, `discharge` or `bylaw_change` |
| `discharge_body` | text | Body that is discharged |
| `bylaw_version_id` | ID | ID of the draft of the new version (`committee_bylaw_versions`) |
| `announced` | yes/no | The invitation named the change of the regulations |
| `amount` | decimal | Amount in euros |
| `condition` | text | Condition |
| `replaced_by_id` | ID | ID of the decision that replaces this one (`committee_decisions`) |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_decision_links

Objects of other modules (so far projects of the organisation) a decision refers to.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `decision_id` | ID | ID of the decision (`committee_decisions`) |
| `kind` | text | Kind of the object (`organisation.project`) |
| `ref_id` | ID | ID of the linked object |
| `label` | text | Title of the object when it was linked |
| `created_by_id` | ID | ID of the user (linking) |
| `created_by_name` | text | Name of the user (linking) |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_item_links

Objects of other modules (so far projects of the organisation) an agenda item refers to, with the state taken over.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `item_id` | ID | ID of the agenda item (`committee_items`) |
| `item_title` | text | Title of the item |
| `kind` | text | Kind of the object (`organisation.project`) |
| `ref_id` | ID | ID of the linked object |
| `label` | text | Title of the object when it was linked |
| `status_snapshot` | text | State of the object taken over at `taken_at`, as JSON |
| `taken_at` | time | Time the state was taken over |
| `created_by_id` | ID | ID of the user (linking) |
| `created_by_name` | text | Name of the user (linking) |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_tasks

The tasks that came out of meetings.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `meeting_id` | ID | ID of the meeting (`committee_meetings`) |
| `meeting_title` | text | Title of the meeting |
| `item_id` | ID | ID of the agenda item (`committee_items`) |
| `item_title` | text | Title of the item |
| `title` | text | Title of the task |
| `note` | text | Note |
| `due_on` | date | Due day |
| `status` | text | `open`, `in_progress`, `done` or `dropped` |
| `completed_at` | time | Time it was done |
| `completed_by_id` | ID | ID of the user (done by) |
| `completed_by_name` | text | Name of the user (done by) |
| `handover_kind` | text | Kind of the object the task was handed over to (`organisation.task`) |
| `handover_id` | ID | ID of the object the task was handed over to |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_task_assignees

Who is responsible for a task: a membership, a name or a seat, one row per person.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `task_id` | ID | ID of the task (`committee_tasks`) |
| `task_title` | text | Title of the task |
| `membership_id` | ID | ID of the membership (person), empty for a name without an account |
| `name` | text | Name (person): display name of the membership or the name typed in |
| `seat_id` | ID | ID of the seat (`committee_seats`): the task belongs to whoever holds the seat |
| `seat_name` | text | Function or name of the seat |
| `tentative` | yes/no | The question mark behind the name in the minutes |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_appointments

The appointments and invitations of the group, one record for both.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `title` | text | Title |
| `host` | text | Who invites, e.g. a friendly club |
| `location` | text | Place |
| `starts_on` | date | First day |
| `ends_on` | date | Last day |
| `starts_at` | text | Start as `HH:MM` |
| `ends_at` | text | End as `HH:MM` |
| `meeting_point` | text | Meeting point before leaving |
| `meeting_at` | text | Time of the meeting as `HH:MM` |
| `origin` | text | `own` or `invitation` |
| `status` | text | `open`, `polling`, `accepted`, `declined` or `cancelled` |
| `reply_sent` | yes/no | The answer to an invitation has been sent |
| `terms` | text | Conditions: fee, discount, return visit |
| `note` | text | Note |
| `link_kind` | text | Kind of the object of another module (`organisation.project`) |
| `link_id` | ID | ID of that object |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_birthdays

The birthdays the committee looks after: gift, serenade, visit.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `name` | text | Name of the person |
| `day` | date | Day of the birthday |
| `age` | number | Age that is turned |
| `member_kind` | text | `active`, `supporting` or `honorary` |
| `gift_amount` | decimal | Value of the gift in euros |
| `serenade` | text | `wanted`, `unwanted` or `unknown` |
| `visitors` | text | Who visits |
| `done` | yes/no | Done |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_letters

The letters of the committee, such as invitations to other clubs. The PDF of a sent letter is below `files/`.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `subject` | text | Subject |
| `salutation` | text | Salutation for recipients without their own |
| `body` | text | Text (Markdown) |
| `place` | text | Place next to the day |
| `written_on` | date | Day of the letter |
| `closing` | text | Closing |
| `signer` | text | Name below the signature |
| `signer_role` | text | Office below the name |
| `link_kind` | text | Kind of the object of another module (`organisation.project`) |
| `link_id` | ID | ID of this object |
| `sent_on` | date | Day it was marked as sent; empty for a draft |
| `size_bytes` | number | Size of the filed PDF in bytes |
| `sha256` | text | SHA-256 of the filed PDF |
| `file` | text | Path of the PDF in the archive (`files/<Group>/ausschuss/letters/…`), empty for a draft |
| `created_by_id` | ID | ID of the user (author) |
| `created_by_name` | text | Name of the user (author) |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_letter_recipients

The recipients of the letters with the address the letter went to.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `letter_id` | ID | ID of the letter (`committee_letters`) |
| `letter_subject` | text | Subject of the letter |
| `position` | number | Place in the list |
| `address_id` | ID | ID in the address book (`addresses` in the part "General"), empty for data of its own |
| `name` | text | Club or name |
| `contact_person` | text | Contact person |
| `address` | text | Street, postcode and town as lines |
| `email` | text | Email address |
| `salutation` | text | Salutation as a whole line |
| `page_count` | number | Pages of this recipient in the filed PDF |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_letter_templates

The templates of the letters, with placeholders such as `{projekt}`.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `name` | text | Name |
| `subject` | text | Subject |
| `salutation` | text | Salutation |
| `body` | text | Text (Markdown) |
| `closing` | text | Closing |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_documents

Documents, photos and links of a meeting or one of its items; the files are below `files/`.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `meeting_id` | ID | ID of the meeting (`committee_meetings`) |
| `meeting_title` | text | Title of the meeting |
| `item_id` | ID | ID of the agenda item (`committee_items`), empty for a document of the meeting |
| `item_title` | text | Title of the item |
| `kind` | text | `photo` or `document` |
| `title` | text | Title |
| `url` | text | Address of a link; a link has no file |
| `filename` | text | Original file name |
| `content_type` | text | MIME type |
| `size_bytes` | number | Size of the file in bytes |
| `sha256` | text | SHA-256 of the file |
| `confidential` | yes/no | Confidential document |
| `file` | text | Path of the file in the archive (`files/<group>/ausschuss/…`), empty for a link |
| `created_by_id` | ID | ID of the user (creator) |
| `created_by_name` | text | Name of the user (creator) |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_signatures

The signatures under the minutes, revoked ones too. A drawn signature is stored as path data (SVG).

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `meeting_id` | ID | ID of the meeting (`committee_meetings`) |
| `meeting_title` | text | Title of the meeting |
| `role` | text | `chair`, `minutes` or `other` |
| `role_label` | text | Text printed for the role `other` (e.g. `Kassenprüfer`) |
| `membership_id` | ID | ID of the membership (person), empty for a name without an account |
| `name` | text | Name (person): display name of the membership or the name typed in |
| `signed_by_id` | ID | ID of the user (signed with their own account) |
| `signed_by_name` | text | Name of the user (signed with their own account) |
| `on_device_of_id` | ID | ID of the user (account whose device was used) |
| `on_device_of_name` | text | Name of the user (account whose device was used) |
| `on_device_name` | text | Name of the person on whose device it was signed |
| `kind` | text | `drawn` or `confirmed` |
| `drawing` | text | Path data of the drawn signature |
| `snapshot_sha256` | text | SHA-256 of the state of the minutes that was signed |
| `signer_name` | text | name of the person when signing, stays after they leave |
| `signer_membership_ref` | text | ID of the membership when signing, stays after they leave |
| `signer_account_ref` | text | ID of the account when signing, empty for a signature on a device |
| `device_account_ref` | text | ID of the account on whose device it was signed |
| `fields_sha256` | text | SHA-256 over the fields of the signature that never change |
| `signed_at` | time | Time of the signature |
| `revoked_at` | time | Time of the revocation, empty while valid |
| `revoked_reason` | text | Reason for the revocation |
| `meeting_version_id` | ID | ID of the earlier version (`committee_meeting_versions`) a revoked signature belongs to |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_bylaws

The regulations of the club (statute, rules of procedure, youth and fee regulations); the text is in the versions.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `kind` | text | `statute`, `procedure`, `youth`, `fees` or `other` |
| `title` | text | Title |
| `sort` | number | Place in the order |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_bylaw_versions

The versions of a regulation: draft, adopted, in force or superseded.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `bylaw_id` | ID | ID of the regulation (`committee_bylaws`) |
| `bylaw_title` | text | Title of the regulation |
| `status` | text | `draft`, `adopted`, `in_force` or `superseded` |
| `label` | text | Name of the version (e.g. `Fassung 2026`) |
| `adopted_on` | date | Day it was adopted |
| `adopted_by` | text | Body that adopted it (free text) |
| `in_force_from` | date | Day it came into force |
| `decision_id` | ID | ID of the decision that adopted it (`committee_decisions`) |
| `based_on_id` | ID | ID of the version this was copied from (`committee_bylaw_versions`) |
| `created_by_id` | ID | ID of the user (creator) |
| `created_by_name` | text | Name of the user (creator) |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_bylaw_sections

The sections of a version with number (`8`, `8a`) and heading.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `version_id` | ID | ID of the version (`committee_bylaw_versions`) |
| `version_label` | text | Label of the version |
| `sort` | number | Place in the order |
| `number` | text | Number as text (`8`, `8a`) |
| `heading` | text | Heading |

### committee_bylaw_paragraphs

The paragraphs of a section as restricted Markdown.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `section_id` | ID | ID of the section (`committee_bylaw_sections`) |
| `section_number` | text | Number of the section |
| `sort` | number | Place in the order |
| `number` | text | Number of the paragraph |
| `text` | text | Text as Markdown |

### committee_elections

The result of each election of a general meeting: one place of an office.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `meeting_id` | ID | ID of the meeting (`committee_meetings`) |
| `meeting_title` | text | Title of the meeting |
| `office_id` | ID | ID of the office (`committee_offices`) |
| `office_name` | text | Name of the office as the minutes show it |
| `seat_id` | ID | ID of the seat of the predecessor (`committee_seats`) |
| `position` | number | Place in the order |
| `by_election` | yes/no | Election to fill a place early |
| `term_starts_on` | date | Start of the term, empty is the day of the meeting |
| `accepted` | yes/no | The person elected accepts; empty while unanswered |
| `adopted_seat_id` | ID | ID of the new seat that came from the result (`committee_seats`) |
| `adopted_at` | time | Time the result was taken over |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### committee_election_candidates

The candidates of an election with their votes.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `election_id` | ID | ID of the election (`committee_elections`) |
| `office_name` | text | Name of the office of the election |
| `membership_id` | ID | ID of the membership (person), empty for a name without an account |
| `name` | text | Name (person): display name of the membership or the name typed in |
| `votes` | number | Votes |
| `elected` | yes/no | Elected |
| `position` | number | Place in the order |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

## Organization

Workbook `organisation.xlsx`.

All tables start with `org_`. The files of the documents and pictures are in `files/<Group>/organisation/`, columns that refer to a file name its path in the archive. Times of day without a date (`start_time`, `starts_at`) are text `HH:MM`. Not exported: the deletion records for the sync of the app and the preview images.

### org_projects

The projects and events of the group, one row per project.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the project |
| `name` | text | Name of the project |
| `kind` | text | Kind: `event` (with an event day) or `project` |
| `description` | text | Description |
| `location` | text | Location |
| `starts_on` | date | First day of the planning |
| `ends_on` | date | Last day of the planning (follow-up) |
| `event_starts_on` | date | First day of the event |
| `event_ends_on` | date | Last day of the event |
| `status` | text | `draft`, `planning`, `running`, `done` or `cancelled` |
| `closed_on` | date | Day the project was finished or cancelled |
| `lead_membership_id` | ID | ID of the membership of the project lead, empty for a typed name |
| `lead_name` | text | Name of the project lead |
| `lead_role` | text | Function of the lead as the template names it |
| `origin_project_id` | ID | ID of the previous project it was copied from |
| `origin_project_name` | text | Name of the previous project it was copied from |
| `origin_template_id` | ID | ID of the template it was made from |
| `origin_template_name` | text | Name of the template it was made from |
| `review` | text | Review after the event |
| `review_updated_at` | time | When the review was last changed |
| `review_updated_by_id` | ID | ID of the user who last changed the review |
| `review_updated_by_name` | text | Name of the user who last changed the review |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_packages

The work packages of the projects.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the package |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `name` | text | Name of the package |
| `description` | text | Description |
| `position` | number | Place in the order |
| `assignee_membership_id` | ID | ID of the membership of the person in charge, empty for a typed name |
| `assignee_name` | text | Name of the person in charge (member or typed in) |
| `assignee_role` | text | Function as the template names it (`Cash`) |
| `starts_on` | date | First day |
| `ends_on` | date | Last day |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_tasks

The tasks of the projects.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the task |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `package_id` | ID | ID of the package |
| `package_name` | text | Name of the package |
| `title` | text | Title of the task |
| `description` | text | Description |
| `position` | number | Place in the order |
| `assignee_membership_id` | ID | ID of the membership of the person in charge, empty for a typed name |
| `assignee_name` | text | Name of the person in charge (member or typed in) |
| `assignee_role` | text | Function as the template names it (`Cash`) |
| `starts_on` | date | First day |
| `start_time` | text | Time of the start (`HH:MM`) |
| `due_on` | date | Day the task is due |
| `due_time` | text | Time of the deadline (`HH:MM`) |
| `status` | text | `open`, `in_progress`, `done` or `dropped` |
| `priority` | text | `low`, `normal` or `high` |
| `completed_at` | time | When the task was completed |
| `completed_by_id` | ID | ID of the user who completed it |
| `completed_by_name` | text | Name of the user who completed it |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_milestones

The milestones of the projects.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the milestone |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `package_id` | ID | ID of the package |
| `package_name` | text | Name of the package |
| `name` | text | Name of the milestone |
| `due_on` | date | Day of the milestone |
| `due_time` | text | Time (`HH:MM`) |
| `reached_on` | date | Day it was reached |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_dependencies

Dependencies between tasks and milestones: the waiting end is a task or a milestone, and so is the predecessor.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the dependency |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `task_id` | ID | ID of the waiting task |
| `task_title` | text | Name of the waiting task |
| `milestone_id` | ID | ID of the waiting milestone |
| `milestone_name` | text | Name of the waiting milestone |
| `predecessor_task_id` | ID | ID of the task that is waited for |
| `predecessor_task_title` | text | Name of the task that is waited for |
| `predecessor_milestone_id` | ID | ID of the milestone that is waited for |
| `predecessor_milestone_name` | text | Name of the milestone that is waited for |
| `created_at` | time | When it was created |

### org_checklists

The checklists of the projects.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the checklist |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `package_id` | ID | ID of the package |
| `package_name` | text | Name of the package |
| `name` | text | Name of the checklist |
| `position` | number | Place in the order |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_checklist_items

The items of the checklists.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the item |
| `checklist_id` | ID | ID of the checklist |
| `checklist_name` | text | Name of the checklist |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `title` | text | Text of the item |
| `position` | number | Place in the order |
| `assignee_membership_id` | ID | ID of the membership of the person in charge, empty for a typed name |
| `assignee_name` | text | Name of the person in charge (member or typed in) |
| `assignee_role` | text | Function as the template names it (`Cash`) |
| `at_time` | text | Time of the item (`HH:MM`) |
| `checked_at` | time | When it was ticked, empty while open |
| `checked_by_id` | ID | ID of the user who ticked it |
| `checked_by_name` | text | Name of the user who ticked it |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_notes

The notes of the projects.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the note |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `package_id` | ID | ID of the package |
| `package_name` | text | Name of the package |
| `title` | text | Title of the note |
| `body` | text | Text of the note |
| `noted_on` | date | Day of the note |
| `author_id` | ID | ID of the author |
| `author_name` | text | Name of the author |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_attachments

Documents and photos of the projects. The files are in the archive, the column `file` names the path. The preview images are not exported, they are made from the original again. Photos of a feedback entry (`feedback_id`) are as private as the entry, receipts and sheets of a cash register (`cash_register_id`) belong to the register.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the document |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `task_id` | ID | ID of the task it belongs to |
| `task_title` | text | Name of the task it belongs to |
| `feedback_id` | ID | ID of the feedback entry the photo belongs to |
| `cash_register_id` | ID | ID of the cash register the receipt or sheet belongs to |
| `kind` | text | Kind: `document` or `photo` |
| `title` | text | Title |
| `filename` | text | Name of the uploaded file |
| `content_type` | text | File type (MIME) |
| `size_bytes` | number | Size of the file in bytes |
| `sha256` | text | SHA-256 of the file |
| `file` | text | Path of the file in the archive (`files/<Group>/organisation/documents/<id>-<name>`) |
| `created_by_id` | ID | ID of the user who uploaded the file |
| `created_by_name` | text | Name of the user who uploaded the file |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_contacts

The contacts of the group (suppliers, authorities, landlords).

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the contact |
| `name` | text | Name of the contact |
| `company` | text | Company or office |
| `phone` | text | Phone number |
| `email` | text | E-mail address |
| `note` | text | Note |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_contact_links

Which contact belongs to which project, and in which role.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the link |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `contact_id` | ID | ID of the contact |
| `contact_name` | text | Name of the contact |
| `role` | text | Role of the contact in the project (`landlord`) |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_templates

The templates for new projects.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the template |
| `name` | text | Name of the template |
| `kind` | text | Kind: `event` or `project` |
| `description` | text | Description |
| `location` | text | Location |
| `event_days` | number | Number of days of the event |
| `starts_offset` | number | Start of the planning in days before (negative) or after the first event day |
| `ends_offset` | number | End of the planning in days before or after the first event day |
| `lead_role` | text | Function of the project lead |
| `source_project_id` | ID | ID of the project the template was made from |
| `source_project_name` | text | Name of the project the template was made from |
| `extras` | text | Further parts of the template (shift plan, info sheet, list to bring) as JSON |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_template_packages

The work packages of the templates.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the package |
| `template_id` | ID | ID of the template |
| `template_name` | text | Name of the template |
| `name` | text | Name |
| `description` | text | Description |
| `position` | number | Place in the order |
| `assignee_role` | text | Function of the person in charge |
| `starts_offset` | number | Start in days before or after the reference day of the template |
| `ends_offset` | number | End in days before or after the reference day |

### org_template_tasks

The tasks of the templates.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the task |
| `template_id` | ID | ID of the template |
| `template_name` | text | Name of the template |
| `package_id` | ID | ID of the package |
| `package_name` | text | Name of the package |
| `title` | text | Title of the task |
| `description` | text | Description |
| `position` | number | Place in the order |
| `assignee_role` | text | Function of the person in charge |
| `starts_offset` | number | Start in days before or after the reference day |
| `start_time` | text | Time of the start (`HH:MM`) |
| `ends_offset` | number | Deadline in days before or after the reference day |
| `due_time` | text | Time of the deadline (`HH:MM`) |
| `priority` | text | `low`, `normal` or `high` |
| `origin` | text | Where the entry came from (feedback), empty for an own one |

### org_template_milestones

The milestones of the templates.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the milestone |
| `template_id` | ID | ID of the template |
| `template_name` | text | Name of the template |
| `package_id` | ID | ID of the package |
| `package_name` | text | Name of the package |
| `name` | text | Name |
| `due_offset` | number | Day in days before or after the reference day |
| `due_time` | text | Time (`HH:MM`) |

### org_template_dependencies

The dependencies of the templates, built like `org_dependencies`.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the dependency |
| `template_id` | ID | ID of the template |
| `template_name` | text | Name of the template |
| `task_id` | ID | ID of the waiting task |
| `task_title` | text | Name of the waiting task |
| `milestone_id` | ID | ID of the waiting milestone |
| `milestone_name` | text | Name of the waiting milestone |
| `predecessor_task_id` | ID | ID of the task that is waited for |
| `predecessor_task_title` | text | Name of the task that is waited for |
| `predecessor_milestone_id` | ID | ID of the milestone that is waited for |
| `predecessor_milestone_name` | text | Name of the milestone that is waited for |

### org_template_checklists

The checklists of the templates.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the checklist |
| `template_id` | ID | ID of the template |
| `template_name` | text | Name of the template |
| `package_id` | ID | ID of the package |
| `package_name` | text | Name of the package |
| `name` | text | Name |
| `position` | number | Place in the order |

### org_template_checklist_items

The items of the checklists of the templates.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the item |
| `checklist_id` | ID | ID of the checklist |
| `checklist_name` | text | Name of the checklist |
| `template_id` | ID | ID of the template |
| `template_name` | text | Name of the template |
| `title` | text | Text of the item |
| `position` | number | Place in the order |
| `assignee_role` | text | Function of the person in charge |
| `at_time` | text | Time of the item (`HH:MM`) |
| `origin` | text | Where the entry came from (feedback), empty for an own one |

### org_people

The card index of helpers: people who help at events, members or outsiders. Holds personal data (phone, e-mail).

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the person |
| `first_name` | text | First name |
| `last_name` | text | Last name |
| `phone` | text | Phone number |
| `email` | text | E-mail address |
| `circle` | text | Circle the person belongs to (`parents`, `friends`) |
| `affiliation` | text | Affiliation (club, company) |
| `note` | text | Note |
| `membership_id` | ID | ID of the membership when the person is a member |
| `membership_name` | text | Name of the membership when the person is a member |
| `register_person_id` | ID | ID of the person in the member register (`register_people`) when the helper is linked there (#721) |
| `former_register_person_id` | ID | ID of the person in the member register the card belonged to when their membership ended or their login was unlinked (#1152) |
| `archived` | yes/no | The person is archived |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_requests

Requests to people of the card index to help at a project.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the request |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `person_id` | ID | ID of the person asked |
| `person_name` | text | Name of the person asked |
| `status` | text | `open` (nobody asked yet), `asked`, `yes` or `no` |
| `requested_by_membership_id` | ID | ID of the membership that asked |
| `requested_by_name` | text | Name of the membership that asked |
| `requested_on` | date | Day of the request |
| `note` | text | Note |
| `shifts` | number | Number of shifts asked for |
| `wishes` | text | Wishes of the person |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_settings

The settings of the module, exactly one row (defaults when nothing is stored).

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the group |
| `helper_retention_years` | number | Years without a request or duty after which the card index suggests deleting a person |
| `print_texts` | text | Default texts of the printed sheets by kind, as JSON |
| `updated_at` | time | When it was last changed |

### org_shift_days

The days of the shift plan: set-up, event or tear-down.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the day |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `day` | date | The day |
| `kind` | text | `setup`, `event` or `teardown` |
| `title` | text | Title of the day |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_shift_areas

The areas of the shift plan (bar, kitchen).

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the area |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `name` | text | Name of the area |
| `position` | number | Place in the order |
| `color` | text | Colour (`#rrggbb`) |
| `location` | text | Location of the area |
| `hint` | text | Hint for the helpers |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_shifts

The shifts of the shift plan.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the shift |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `area_id` | ID | ID of the area |
| `area_name` | text | Name of the area |
| `day_id` | ID | ID of the day in `org_shift_days` |
| `day` | date | The day of the shift |
| `starts_at` | text | Start of the shift (`HH:MM`) |
| `ends_at` | text | End of the shift, empty with `until_close` (`HH:MM`) |
| `until_close` | yes/no | The shift lasts until closing |
| `needed` | number | Number of helpers needed |
| `label` | text | Label of the shift |
| `version` | number | Counter of edits (protection against editing at the same time) |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_shift_assignments

Who is in which shift: a person of the card index or a placeholder (e.g. a friendly club).

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the assignment |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `shift_id` | ID | ID of the shift |
| `shift_label` | text | Name of the shift |
| `person_id` | ID | ID of the person assigned, empty for a placeholder or an anonymised row |
| `person_name` | text | Name of the person assigned, empty for a placeholder or an anonymised row |
| `placeholder` | text | Name of a group filling places without names |
| `places` | number | Number of places the row fills |
| `starts_at` | text | Own start, empty for that of the shift (`HH:MM`) |
| `ends_at` | text | Own end, empty for that of the shift (`HH:MM`) |
| `tentative` | yes/no | The commitment is tentative |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_shift_roles

Duties besides the shifts: who is responsible for an area, who comes first and who leaves last.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the duty |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `day_id` | ID | ID of the day in `org_shift_days` |
| `day` | date | The day of the duty |
| `area_id` | ID | ID of the area, empty for the whole event |
| `area_name` | text | Name of the area, empty for the whole event |
| `kind` | text | `lead`, `first` or `last` |
| `person_id` | ID | ID of the person of the card index |
| `person_name` | text | Name of the person of the card index |
| `membership_id` | ID | ID of the membership when a member holds the duty |
| `membership_name` | text | Name of the membership when a member holds the duty |
| `role` | text | Label of the duty |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_info_sheets

The info sheet of the projects for the helpers, one row per project with its own sheet. The row has the ID of the project.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `intro` | text | Introduction on the front |
| `plan_note` | text | Note on the shift plan |
| `work_note` | text | Hints for set-up, tear-down and food |
| `closing` | text | Thanks and sender at the bottom of the front |
| `contact_name` | text | Name of the contact for questions |
| `contact_phone` | text | Phone number of the contact |
| `image_id` | ID | ID of the document with the picture (`org_attachments`) |
| `image_title` | text | Name of the document with the picture (`org_attachments`) |
| `show_setup_days` | yes/no | Show set-up and tear-down days |
| `show_team` | yes/no | Show the team |
| `show_pledges` | yes/no | Show the pledges to bring |
| `show_tentative` | yes/no | Show tentative commitments |
| `updated_at` | time | When it was last changed |

### org_info_sheet_prints

What the info sheet of a person showed when it was last printed (for “changed since the last print”).

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the entry |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `person_key` | text | `p:<ID>` for a person of the card index, `m:<ID>` for a member |
| `fingerprint` | text | Hash of the printed content |
| `printed_at` | time | When it was printed |

### org_bring_slip_templates

The templates of the slips for things to bring (e.g. “cake donation”).

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the template |
| `name` | text | Name in the lists |
| `title` | text | Heading of the slip |
| `body` | text | Text of the slip |
| `image_file` | text | Path of the picture in the archive (`files/<Group>/organisation/slip-templates/<id>-<name>`) |
| `ingredients` | text | Ingredients as JSON |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_bring_categories

The categories of the list to bring on a day (cake, salad).

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the category |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `day_id` | ID | ID of the day in `org_shift_days` |
| `day` | date | The day |
| `name` | text | Name of the category |
| `needed` | number | Quantity wanted |
| `position` | number | Place in the order |
| `slip_template_id` | ID | ID of the slip template |
| `slip_template_name` | text | Name of the slip template |
| `drop_off_place` | text | Where to hand it in |
| `drop_off_from` | text | From when it can be handed in (`HH:MM`) |
| `next_slip_number` | number | Next number of a slip |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_bring_pledges

Who brings what.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the pledge |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `category_id` | ID | ID of the category |
| `category_name` | text | Name of the category |
| `person_id` | ID | ID of the person of the card index |
| `person_name` | text | Name of the person of the card index |
| `name` | text | Name typed in when no person of the card index is chosen |
| `variety` | text | Variety (`marble cake`) |
| `quantity` | number | Quantity pledged |
| `hint` | text | Hint |
| `tentative` | yes/no | The pledge is tentative |
| `slip_numbers` | text | Numbers of the printed slips, separated by commas |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_reservations

Objects of other modules (e.g. inventory) reserved for a project.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the reservation |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `kind` | text | Kind of the object (`inventar.item`) |
| `object_id` | ID | ID of the reserved object |
| `object_label` | text | Name of the object, empty when it is gone |
| `quantity` | number | Quantity reserved |
| `starts_on` | date | First day |
| `ends_on` | date | Last day |
| `note` | text | Note |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_references

Links from a project to objects of other modules (e.g. a setlist).

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the link |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `kind` | text | Kind of the object (`noten.setlist`) |
| `object_id` | ID | ID of the linked object |
| `object_label` | text | Name of the object, empty when it is gone |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_feedback

Feedback entries on a project (what went well, what to change). The rows may be confidential.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the entry |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `client_id` | ID | ID under which the app created the entry |
| `body` | text | Text of the entry |
| `category` | text | `setup`, `technology`, `catering`, `staff`, `process` or `other` |
| `importance` | text | `low`, `normal` or `high` |
| `status` | text | `new`, `adopt`, `later`, `rejected` or `done` |
| `phase` | text | `before`, `during` or `after`: phase in which the entry arose |
| `package_id` | ID | ID of the package |
| `package_name` | text | Name of the package |
| `task_id` | ID | ID of the task |
| `task_title` | text | Name of the task |
| `shift_id` | ID | ID of the shift |
| `shift_label` | text | Name of the shift |
| `merged_into_id` | ID | ID of the entry this one was merged into |
| `author_id` | ID | ID of the author |
| `author_name` | text | Name of the author |
| `noted_at` | time | When it was noted |
| `applied_template_id` | ID | ID of the template that was changed |
| `applied_template_name` | text | Name of the template that was changed |
| `applied_at` | time | When the change of the template was applied |
| `applied_by_id` | ID | ID of the user who applied it |
| `applied_by_name` | text | Name of the user who applied it |
| `applied_change` | text | What was changed in the template, as JSON |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_cash_registers

Cash registers of events with their result: income = counted − change + expenses.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the register |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `name` | text | Name of the register |
| `position` | number | Order within the project |
| `area_id` | ID | ID of the area of the shift plan |
| `area_name` | text | Name of the area |
| `money_account_id` | ID | ID of the money account of the accounting the income goes to |
| `money_account_name` | text | Name of the money account |
| `status` | text | `open` or `closed` |
| `start_amount` | decimal | Change at the start in euros |
| `counted_amount` | decimal | What was taken out and what was left at the end, in euros |
| `expenses_amount` | decimal | Expenses paid out of the register in euros |
| `income_amount` | decimal | Income in euros |
| `split_basis` | text | What the split into several lines is based on |
| `closed_at` | time | When it was closed |
| `protocol_id` | ID | ID of the stored sheet in `org_attachments` |
| `version` | number | Counter, goes up with every change |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_cash_lines

Income lines of the registers, for example food and drinks.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the line |
| `register_id` | ID | ID of the register |
| `register_name` | text | Name of the register |
| `position` | number | Order within the register |
| `text` | text | What it is |
| `ledger_account_id` | ID | ID of the ledger account |
| `ledger_account_name` | text | Number and name of the ledger account |
| `sphere` | text | Area of the club (sphere): `ideal`, `asset_management`, `purpose_business`, `commercial`, empty where none applies |
| `tax_key` | text | Tax key: `not_taxable`, `exempt`, `exempt_counting`, `small_business`, `output_reduced`, `output_standard`, `input_reduced`, `input_standard`, `reverse_charge`, `no_input_tax` |
| `amount` | decimal | Share of the income in euros, empty before the split |

### org_cash_counts

Counts of the registers: change, money taken out and the end.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the count |
| `register_id` | ID | ID of the register |
| `register_name` | text | Name of the register |
| `kind` | text | `float` (change), `skim` (taken out) or `final` (end) |
| `pieces` | text | Number of each note and coin as JSON, the key is its value in cents |
| `amount` | decimal | Sum in euros |
| `counted_at` | time | When it was counted |
| `note` | text | Note |
| `client_id` | ID | ID under which the app created it, empty for one entered on the web |
| `created_by_id` | ID | ID of the user who entered it |
| `created_by_name` | text | Name of the user who entered it |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_cash_expenses

Expenses paid in cash out of a register.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the expense |
| `register_id` | ID | ID of the register |
| `register_name` | text | Name of the register |
| `text` | text | What was bought |
| `amount` | decimal | Amount in euros |
| `receipt_id` | ID | ID of the receipt in `org_attachments` |
| `client_id` | ID | ID under which the app created it, empty for one entered on the web |
| `created_by_id` | ID | ID of the user who entered it |
| `created_by_name` | text | Name of the user who entered it |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_cash_people

Who is responsible for a register (without `count_id`) or did a count.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `register_id` | ID | ID of the register |
| `register_name` | text | Name of the register |
| `count_id` | ID | ID of the count, empty for whoever is responsible |
| `position` | number | Order |
| `membership_id` | ID | ID of the membership, empty for a name typed in |
| `name` | text | Name of the person |

### org_cash_confirmations

Who confirmed the figures of a register.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the confirmation |
| `register_id` | ID | ID of the register |
| `register_name` | text | Name of the register |
| `user_id` | ID | ID of the user |
| `name` | text | Name at the time of the confirmation |
| `counted` | yes/no | Whether the person took part in the count: counted, or entered or changed a count |
| `confirmed_at` | time | When it was confirmed |

### org_drink_articles

Drinks of events with quantities, consumption and expected income.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the item |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `name` | text | Name of the item |
| `position` | number | Order within the project |
| `container` | text | Container: `keg`, `crate` or `bottle` |
| `portions` | decimal | Servings per container |
| `price` | decimal | Selling price per serving in euros |
| `purchase_price` | decimal | Purchase price per container without deposit in euros |
| `deposit` | decimal | Deposit per container in euros |
| `register_id` | ID | ID of the cash register it is compared with |
| `register_name` | text | Name of the register |
| `line_id` | ID | ID of the income line of the register when only that one counts |
| `line_text` | text | What the line is |
| `area_id` | ID | ID of the area of the shift plan instead of a register |
| `area_name` | text | Name of the area |
| `delivered` | number | Containers of all deliveries |
| `returned` | number | Containers returned full |
| `leftover` | decimal | Left over in servings |
| `free` | decimal | Free drinks in servings |
| `broken` | decimal | Broken in servings |
| `used` | decimal | Servings used: delivered without returned full and left over |
| `expected_amount` | decimal | Expected income in euros, without free and broken |
| `cost_amount` | decimal | Cost of goods in euros, empty without a purchase price |
| `version` | number | Counter, goes up with every change |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_drink_deliveries

Deliveries of drinks.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the delivery |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `delivered_on` | date | Day of the delivery |
| `note` | text | Supplier or number of the delivery note |
| `version` | number | Counter, goes up with every change |
| `created_at` | time | When it was created |
| `updated_at` | time | When it was last changed |

### org_drink_delivery_items

What came with a delivery.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `delivery_id` | ID | ID of the delivery |
| `delivered_on` | date | Day of the delivery |
| `article_id` | ID | ID of the item |
| `article_name` | text | Name of the item |
| `quantity` | number | Containers delivered |

## Member records

Workbook `mitglieder.xlsx`.

All tables start with `register_`. The card index belongs to the club (the account), not to the group: the export of a group that has the module on holds the whole card index of the account, every person and every value list. The account export therefore repeats it in every group folder with the module, with the same data. The date of birth is part of it. The note (`memo`) is always in the account export, in the export of the module only with the right to edit members (`mitglieder.bearbeiten`). The files (photos, certificates of honours, proofs of qualifications) are in the archive below `files/<group folder>/mitglieder/`; the columns `photo_file`, `certificate_file` and `proof_file` name the path (#726). In the export of the module they are only there with the right to edit members. Only the internal keys in the file store are not exported.

### register_values

The value lists of the club: statuses, areas and functions, one row per entry.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the entry |
| `kind` | text | List: `status`, `area`, `function`, `qualification` or `relation` |
| `name` | text | Name of the entry |
| `meaning` | text | Statuses only: what it means whatever its name, `active`, `supporting`, `honorary`, `external`, `helper`, `guest`, `left` or `deceased`; empty for a membership without a rule of its own |
| `other_club` | yes/no | Statuses only: whether it stands for the time in another club (#1440) |
| `position` | number | Place in the list, from 0; the first running status is the main status |
| `group_id` | ID | Areas only: ID of the group the area stands for |
| `group_name` | text | Name of that group |
| `role_id` | ID | Functions only: ID of the role the holder has while the function runs |
| `role_name` | text | Name of that role |
| `archived` | yes/no | Whether the entry is no longer offered |
| `reverse_name` | text | Relation kinds only: the name seen from the other side, empty when both sides carry the same name |
| `guardian` | yes/no | Relation kinds only: person A is guardian of person B |
| `association_name` | text | Functions only: what the association calls it, empty when it uses the same name |

### register_people

The master sheets, one row per person.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the person |
| `member_number` | text | Member number |
| `salutation` | text | Salutation |
| `first_name` | text | First name |
| `last_name` | text | Last name |
| `birth_name` | text | Name at birth |
| `birth_date` | date | Date of birth |
| `birth_place` | text | Place of birth |
| `marital_status` | text | Marital status |
| `wedding_date` | date | Wedding date |
| `occupation` | text | Occupation |
| `street` | text | Street and house number |
| `postal_code` | text | Postal code |
| `city` | text | City |
| `district` | text | District |
| `country` | text | Country |
| `remark` | text | Short remark shown in lists |
| `memo` | text | Note, the long text for editors only (module export: only with the right to edit) |
| `gema_free` | yes/no | Whether the person is exempt from the club's GEMA fee |
| `no_honours` | yes/no | Whether the person wants no further honours (#1410) |
| `user_id` | ID | ID of the user when the person can log in |
| `user_name` | text | Name of that user |
| `has_photo` | yes/no | Whether a photo is stored |
| `photo_file` | text | Path of the photo in the archive (`files/<group folder>/mitglieder/photos/…`), empty without a photo; in the export of the module only with `mitglieder.bearbeiten` |
| `erased_on` | date | Day the personal data were erased after the retention period (#724), otherwise empty |
| `created_at` | time | Time it was created |
| `updated_at` | time | Time of the last change |

### register_contacts

Phone numbers and email addresses of the people.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the contact |
| `person_id` | ID | ID of the person |
| `person_name` | text | Name of the person |
| `kind` | text | Kind: `phone`, `mobile`, `fax` or `email` |
| `scope` | text | `private` or `business` |
| `value` | text | Number or address |
| `remark` | text | Remark |
| `sharing` | text | Up to which level the value may be passed on: `intern` (board only), `verein` (own club), `verband` (association) |
| `position` | number | Place in the person's list |

### register_status_periods

The statuses of the people with their period, several at the same time are possible.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the entry |
| `person_id` | ID | ID of the person |
| `person_name` | text | Name of the person |
| `value_id` | ID | ID of the status in `register_values` |
| `value_name` | text | Name of the status |
| `valid_from` | date | First day, empty when unknown |
| `valid_to` | date | Last day, empty while it runs |
| `remark` | text | Remark |
| `counts_for_honours` | yes/no | Whether the time counts towards the years of membership for honours |

### register_area_periods

The areas (instrument groups, youth, supporters) a person belongs to.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the entry |
| `person_id` | ID | ID of the person |
| `person_name` | text | Name of the person |
| `value_id` | ID | ID of the area in `register_values` |
| `value_name` | text | Name of the area |
| `valid_from` | date | First day, empty when unknown |
| `valid_to` | date | Last day, empty while it runs |
| `remark` | text | Remark |

### register_function_periods

The functions (chair, treasurer, conductor) a person holds for a time.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the entry |
| `person_id` | ID | ID of the person |
| `person_name` | text | Name of the person |
| `value_id` | ID | ID of the function in `register_values` |
| `value_name` | text | Name of the function |
| `valid_from` | date | First day, empty when unknown |
| `valid_to` | date | Last day, empty while it runs |
| `remark` | text | Remark |

### register_instruments

The instruments a person plays.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the entry |
| `person_id` | ID | ID of the person |
| `person_name` | text | Name of the person |
| `instrument_id` | ID | ID of the instrument |
| `instrument_name` | text | Name of the instrument |
| `rank` | number | Rank, 1 is the main instrument |
| `valid_from` | date | First day, empty when unknown |
| `valid_to` | date | Last day, empty while it is played |
| `remark` | text | Remark |

### register_access_links

The personal access links of the people (#713), also used, expired and revoked ones. Neither the token nor its hash is included, only who made the link when and what became of it.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the link |
| `person_id` | ID | ID of the person |
| `person_name` | text | Name of the person |
| `created_at` | time | When the link was made |
| `created_by_id` | ID | ID of the user who made the link, empty after their deletion |
| `created_by_name` | text | Name of this user |
| `expires_at` | time | Until when the link works |
| `used_at` | time | When the person confirmed the link, empty while it is unused |
| `used_by_id` | ID | ID of the user who confirmed it |
| `used_by_name` | text | Name of this user |
| `revoked_at` | time | When the link was revoked or replaced by a new one |

### register_consents

The consents of the people (#715): "Photo on the website", "Photo in Tutti", "Passing on to the association" and "Birthday in lists". A row exists once a consent was set for the first time; a withdrawn one stays with the date of the withdrawal. The history of each change is in the history of the person.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the consent |
| `person_id` | ID | ID of the person |
| `person_name` | text | Name of the person |
| `kind` | text | Which consent: `photo_web`, `photo_tutti`, `association` or `birthday` |
| `granted` | yes/no | Whether the consent is given now |
| `changed_at` | time | When it was last given or withdrawn |
| `changed_by_id` | ID | ID of the user who set it last (the person themselves or the keeper on paper), empty after their deletion |
| `changed_by_name` | text | Name of this user |

### register_change_notices

The notices "Changed data" (#715): what a member changed on their own address, contacts, sharing or consents. A notice never names the values, only the part.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the notice |
| `person_id` | ID | ID of the person |
| `person_name` | text | Name of the person |
| `part` | text | What changed: `address`, `contact`, `sharing`, `consent` or `photo` |
| `changed_at` | time | When this part last changed |
| `changed_by_id` | ID | ID of the user who changed it |
| `changed_by_name` | text | Name of this user |
| `done_at` | time | When the keeper ticked the notice off, empty while it is open |
| `done_by_id` | ID | ID of the user who ticked it off |
| `done_by_name` | text | Name of this user |

### register_fields

The custom fields of the club (#716): the definitions, not the values. The name is unique in the club.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the field |
| `name` | text | Name of the field |
| `kind` | text | Kind of the values: `text`, `number`, `date`, `bool` or `choice` |
| `choices` | text | The options of a choice field, separated by "; ", else empty |
| `visibility` | text | Who sees the values: `lesen` (everybody who reads the card index) or `bearbeiten` (only who may edit members) |
| `position` | number | Place in the list, the first is 0 |
| `created_at` | time | When it was created |

### register_field_values

The values of the custom fields (#716) that everybody who reads the card index sees (visibility `lesen`). Numbers use a dot, dates are `YYYY-MM-DD`, yes/no is `1` or `0`, a choice is its name. A row exists only where the person has a value.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the value |
| `person_id` | ID | ID of the person |
| `person_name` | text | Name of the person |
| `field_id` | ID | ID of the field |
| `field_name` | text | Name of the field |
| `value` | text | The value |

### register_field_values_restricted

Like `register_field_values`, but for the fields with the visibility `bearbeiten` (#716). This table is in the export of the module only with the right to edit members (`mitglieder.bearbeiten`), in the account export always.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the value |
| `person_id` | ID | ID of the person |
| `person_name` | text | Name of the person |
| `field_id` | ID | ID of the field |
| `field_name` | text | Name of the field |
| `value` | text | The value |

### register_own_lists

The lists the club put together itself (#1439), one row per list: filters, order and paper. They hold no people, a list looks for them each time it is opened.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the list |
| `name` | text | Name of the list, unique in the club |
| `description` | text | Description, empty for none |
| `query` | text | Search words of the filter, empty for none |
| `status_id` | ID | ID of the status in `register_values` the list filters by, empty for none |
| `status_name` | text | Name of that status. A name without an ID is a value that was deleted (for every filter with ID and name) |
| `area_id` | ID | ID of the area in `register_values` |
| `area_name` | text | Name of that area |
| `function_id` | ID | ID of the function in `register_values` |
| `function_name` | text | Name of that function |
| `instrument_id` | ID | ID of the instrument |
| `instrument_name` | text | Name of that instrument |
| `field_id` | ID | ID of the custom field in `register_fields` |
| `field_name` | text | Name of that field |
| `field_value` | text | Value the custom field must have, written as in `register_field_values`. Only with `mitglieder.bearbeiten` |
| `age_from` | number | Lowest age, empty for none |
| `age_to` | number | Highest age, empty for none |
| `birth_month` | number | Month of birth from 1 to 12, empty for none |
| `unguarded` | yes/no | Only minors without a guardian |
| `incomplete` | text | Only people who lack something: `any`, `contacts` or `mandate`, empty for none |
| `former` | yes/no | Also people who left or died |
| `sort` | text | Order: `name`, `number`, `city`, `status`, `age` or `birthday`, reversed with a leading `-` |
| `group_by` | text | Grouping: `area`, `status`, `function`, `instrument` or `city`, empty for none |
| `landscape` | yes/no | PDF in landscape |
| `created_at` | time | Time of creation |

### register_own_list_columns

The columns of these lists (#1439), one row per column.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the column |
| `list_id` | ID | ID of the list in `register_own_lists` |
| `list_name` | text | Name of the list |
| `position` | number | Place from the left, the first is 0 |
| `kind` | text | What the column shows, for example `name`, `city` or `birthday`, `field` for a custom field and `blank` for an empty column (all values in the [API docs](api/modelle.md#listcolumnkind)) |
| `field_id` | ID | ID of the custom field in `register_fields`, only for `field` |
| `field_name` | text | Name of that field, also after it was deleted |
| `label` | text | Heading of an empty column |

### register_relations

The relations between people (#716), one row per relation: "person A is <relation kind> of person B". The kinds are in `register_values` (list `relation`).

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the relation |
| `person_a_id` | ID | ID of person A |
| `person_a_name` | text | Name of person A |
| `kind_value_id` | ID | ID of the relation kind in `register_values` |
| `kind_name` | text | Name of the relation kind (what A is to B) |
| `person_b_id` | ID | ID of person B |
| `person_b_name` | text | Name of person B |
| `created_at` | time | Time of creation |
| `created_by_id` | ID | ID of the user who created it |
| `created_by_name` | text | Name of that user |

### register_honours

The honour catalogue of the club (#717), one row per honour. The name is unique in the club.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the honour |
| `name` | text | Name of the honour |
| `issuer` | text | Who awards it: `verband` (association), `verein` (club) or `kreis` (district) |
| `basis` | text | What the years count: `active_years`, `member_years`, `function_years`, `supporting_years`, `total_years` (whole membership), `conditions` (one of several conditions, see `register_honour_conditions`) or `none` (no rule, never falls due) |
| `years` | number | Full years that must be reached, empty without a rule and with `conditions` |
| `function_id` | ID | ID of the function in `register_values`, only for `function_years` with exactly one function (empty: any function or several, see `register_honour_offices`) |
| `function_name` | text | Name of that function |
| `min_active_years` | number | Active years `total_years` asks for at least, 0 without a minimum |
| `max_years_after_end` | number | How many years before the day of reckoning the counted time may have ended at most, empty without a limit |
| `own_club_only` | yes/no | Whether only the time in the own club counts, without the statuses with `other_club` (#1440) |
| `grants_honorary` | yes/no | Whether the honour is the honorary membership (#1441) |
| `position` | number | Place in the catalogue, the first is 0 |
| `archived` | yes/no | Whether the honour is archived (no longer offered or computed) |
| `created_at` | time | Time of creation |

### register_honour_conditions

The conditions of the honours with the basis `conditions` (#1441), one row per condition. One of them is enough.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the condition |
| `honour_id` | ID | ID of the honour in `register_honours` |
| `honour_name` | text | Name of the honour |
| `position` | number | Place in the honour, the first is 0 |
| `member_years` | number | Years of membership that must be reached |
| `office_years` | number | Years in office that must be reached as well, 0 for none |

### register_honour_offices

The functions whose time counts for an honour, one row per honour and function: with `function_years` the chosen ones (#1454, any function counts without a row), with `conditions` those for the years in office (#1441).

| Column | Type | Meaning |
|---|---|---|
| `honour_id` | ID | ID of the honour in `register_honours` |
| `honour_name` | text | Name of the honour |
| `function_id` | ID | ID of the function in `register_values` |
| `function_name` | text | Name of the function |

### register_person_honours

The honours of the people (#717), one row per honour of a person: planned for a year or awarded on a day. A person holds each honour of the catalogue at most once. The certificate itself is a file in the archive, `certificate_file` names the path, `has_certificate` tells whether one is stored.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the entry |
| `person_id` | ID | ID of the person |
| `person_name` | text | Name of the person |
| `honour_id` | ID | ID of the honour in `register_honours` |
| `honour_name` | text | Name of the honour |
| `state` | text | `planned` or `awarded` |
| `year` | number | Year of the honour, the planned year for planned honours |
| `awarded_on` | date | Day of the award, only for awarded honours |
| `occasion` | text | Occasion (annual concert, general assembly, free text) |
| `remark` | text | Remark |
| `has_certificate` | yes/no | Whether a certificate is stored |
| `certificate_name` | text | File name of the certificate |
| `certificate_file` | text | Path of the certificate in the archive, empty without one; in the export of the module only with `mitglieder.bearbeiten` |
| `created_at` | time | Time of creation |
| `created_by_id` | ID | ID of the user who created it |
| `created_by_name` | text | Name of that user |
| `updated_at` | time | Time of the last change |

### register_qualifications

The qualifications of the people (#718), one row per entry: a badge, a course or a card with the day it was earned and an optional end. A person can hold the same qualification several times (a renewed first-aid course). The proof itself is a file in the archive, `proof_file` names the path, `has_proof` tells whether one is stored.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the entry |
| `person_id` | ID | ID of the person |
| `person_name` | text | Name of the person |
| `kind_value_id` | ID | ID of the qualification in `register_values` (list `qualification`) |
| `kind_name` | text | Name of the qualification |
| `obtained_on` | date | Day it was earned or, for a certificate of good conduct, inspected; empty when unknown |
| `valid_to` | date | Last day it counts, empty when it never expires |
| `remark` | text | Remark |
| `has_proof` | yes/no | Whether a proof is stored |
| `proof_name` | text | File name of the proof |
| `proof_file` | text | Path of the proof in the archive, empty without one; in the export of the module only with `mitglieder.bearbeiten` |
| `created_at` | time | Time of creation |
| `created_by_id` | ID | ID of the user who created it |
| `created_by_name` | text | Name of that user |
| `updated_at` | time | Time of the last change |

### register_teachers

The teacher data of the people (#718), one row per person who teaches. The hourly rate belongs to the fees and is not in this table.

| Column | Type | Meaning |
|---|---|---|
| `person_id` | ID | ID of the person |
| `person_name` | text | Name of the person |
| `instruments` | text | Instruments taught, free text |
| `students` | number | Number of students, empty when not stated |
| `weekly_hours` | text | Hours per week as a decimal number, empty when not stated |
| `remark` | text | Remark |
| `updated_at` | time | Time of the last change |

### register_fee_kinds

The fee kinds of the club (#719), one row per fee kind. The export holds the tables on fees and bank data (up to `register_fee_debit_charges`) only for members with the right “Fees and bank data”.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the fee kind |
| `name` | text | Name |
| `books_id` | ID | ID of the books of the legal entity the fee goes to, for the club itself the ID of the account (#1391) |
| `legal_entity` | text | Name of that legal entity |
| `amount` | text | Amount in euros with two decimal places |
| `rhythm` | text | `yearly`, `half_yearly`, `quarterly` or `monthly` |
| `due_month` | number | Due in month (1 to 12) |
| `due_day` | number | Due on day (1 to 28) |
| `suggest_max_age` | number | Suggested up to this age, empty without a suggestion |
| `suggest_status_id` | ID | ID of the status the kind is suggested for |
| `suggest_status_name` | text | Name of that status |
| `family` | yes/no | Family fee: one person pays for several |
| `archived` | yes/no | Archived, no longer offered |
| `position` | number | Order in the list |
| `created_at` | time | Time of creation |

### register_person_fees

The fees of the people (#719), one row per assignment of a fee kind to a person with its period.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the assignment |
| `person_id` | ID | ID of the person |
| `person_name` | text | Name of the person |
| `fee_kind_id` | ID | ID of the fee kind |
| `fee_kind_name` | text | Name of the fee kind |
| `valid_from` | date | First day the fee counts |
| `valid_to` | date | Last day, empty when open |
| `amount` | text | Own amount in euros, empty when the amount of the fee kind counts |
| `exempt` | yes/no | Exempt from the fee |
| `payer_person_id` | ID | ID of the person who pays a family fee |
| `payer_name` | text | Name of that person |
| `remark` | text | Remark |

### register_bank_accounts

The bank data of the people (#719), one row per person with bank data. The mandate is the one for the club itself, further ones are in `register_mandates`. The IBAN is never part of the export: it is encrypted in the database, the export only holds the shortened form (`DE•• •••• 3000`).

| Column | Type | Meaning |
|---|---|---|
| `person_id` | ID | ID of the person |
| `person_name` | text | Name of the person |
| `payment_method` | text | `direct_debit`, `transfer` or `cash` |
| `has_iban` | yes/no | Whether an IBAN is stored |
| `iban_hint` | text | Country and last four digits of the IBAN |
| `bic` | text | BIC |
| `holder_name` | text | Account holder |
| `holder_person_id` | ID | ID of the person who is the holder, empty when only text |
| `mandate_reference` | text | Mandate reference |
| `mandate_date` | date | Day the SEPA mandate was signed |
| `mandate_first_used` | date | Day of the first direct debit |
| `mandate_last_used` | date | Day of the last direct debit |
| `mandate_outdated` | yes/no | Whether the IBAN changed since the mandate, nothing is collected then until there is a new one |
| `last_mandate_reference` | text | Reference of the last mandate that was entered completely, kept when the day of signature is emptied |
| `last_mandate_date` | date | Day of signature of that mandate |
| `updated_at` | time | Time of the last change |

### register_settings

The settings of the card index (#719, #720), one row once the creditor ID or the account of the club is set, honorary members pay no fee or the declaration of joining has texts of its own. Those of further legal entities are in `register_creditors`.

| Column | Type | Meaning |
|---|---|---|
| `creditor_id` | text | Creditor identifier of the club for SEPA direct debits |
| `iban_hint` | text | Country and last four digits of the IBAN the bank credits collected fees to |
| `account_holder` | text | Holder of that account, empty for the name of the club |
| `honorary_exempt` | yes/no | Whether honorary members pay the club no fee (#1409) |
| `joining_form` | text | Own texts of the declaration of joining (#1429) as JSON, empty without any |

### register_mandates

The SEPA mandates for further legal entities of the account, for example a friends' association (#1391), one row per person and legal entity. The mandate for the club itself is in `register_bank_accounts`, and so is the bank account all mandates are for.

| Column | Type | Meaning |
|---|---|---|
| `person_id` | ID | ID of the person |
| `person_name` | text | Name of the person |
| `books_id` | ID | ID of the books of the legal entity |
| `legal_entity` | text | Name of that legal entity |
| `mandate_reference` | text | Mandate reference |
| `mandate_date` | date | Day the SEPA mandate was signed |
| `mandate_first_used` | date | Day of the first direct debit |
| `mandate_last_used` | date | Day of the last direct debit |
| `mandate_outdated` | yes/no | Whether the IBAN changed since the mandate |
| `last_mandate_reference` | text | Reference of the last mandate that was entered completely |
| `last_mandate_date` | date | Day of signature of that mandate |
| `updated_at` | time | Time of the last change |

### register_creditors

What further legal entities of the account collect fees with (#1391), one row per legal entity with such data. Those of the club itself are in `register_settings`.

| Column | Type | Meaning |
|---|---|---|
| `books_id` | ID | ID of the books of the legal entity |
| `legal_entity` | text | Name of that legal entity |
| `creditor_id` | text | Its creditor identifier for SEPA direct debits |
| `iban_hint` | text | Country and last four digits of the IBAN the bank credits collected fees to |
| `account_holder` | text | Holder of that account, empty for the name of the legal entity |
| `honorary_exempt` | yes/no | Whether honorary members pay it no fee (#1409) |
| `joining_form` | text | Own texts of the declaration of joining (#1429) as JSON, empty without any |

### register_fee_runs

The fee runs (#720), one row per run, drafts included. The file for the bank is not in the export because it holds the IBANs of the payers.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the run |
| `title` | text | Name of the run |
| `books_id` | ID | ID of the books of the legal entity it collects for, for the club itself the ID of the account (#1391) |
| `legal_entity` | text | Name of that legal entity |
| `group_id` | ID | ID of the group it was made in |
| `group_name` | text | Name of that group |
| `status` | text | `draft`, `closed` or `cancelled` (taken back) |
| `fee_kind_names` | text | Names of the fee kinds, separated by `; ` |
| `due_from` | date | First due day |
| `due_to` | date | Last due day |
| `collect_on` | date | Day of the collection |
| `reference` | text | Reference of the file, empty for a draft |
| `creditor_id` | text | Creditor identifier in the file, empty without a direct debit |
| `charge_count` | number | Number of charges |
| `charge_total` | text | Sum of the charges in euros |
| `debit_count` | number | Number of direct debits |
| `debit_total` | text | Sum of the direct debits in euros |
| `created_at` | time | Created |
| `closed_at` | time | Closed, empty for a draft |
| `cancelled_at` | time | Taken back, empty if not |

### register_fee_run_exclusions

Which payers were taken out of a run by hand (#720).

| Column | Type | Meaning |
|---|---|---|
| `run_id` | ID | ID of the run |
| `person_id` | ID | ID of the person who does not pay in this run |
| `person_name` | text | Name of that person |

### register_fee_charges

What the members owe, paid or no longer have to pay (#720), one row per fee and period.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the charge |
| `run_id` | ID | ID of the run that charged it |
| `books_id` | ID | ID of the books of the legal entity the money is owed to, for the club itself the ID of the account (#1391) |
| `legal_entity` | text | Name of that legal entity |
| `payer_person_id` | ID | ID of the person who pays, empty once they were deleted |
| `payer_name` | text | Name of that person when it was charged |
| `payer_number` | text | Member number of that person |
| `person_id` | ID | ID of the person the fee is for, empty once they were deleted |
| `person_name` | text | Name of that person |
| `person_number` | text | Member number of that person |
| `fee_kind_id` | ID | ID of the fee kind, empty for the fee of a returned debit |
| `title` | text | Name of the fee kind when it was charged |
| `period_from` | date | First day of the period |
| `period_to` | date | Last day of the period |
| `due_on` | date | Due day |
| `amount` | text | Amount in euros |
| `status` | text | `open`, `paid` or `waived` |
| `to_collect` | yes/no | Whether the next run collects it by direct debit |
| `paid_on` | date | Day it was paid |
| `paid_via` | text | `direct_debit`, `transfer` or `cash` |
| `waived_on` | date | Day it was waived (#1225) |
| `waive_reason` | text | Why it was waived, empty once the data of the person are erased |
| `created_at` | time | Created |

### register_fee_coverage

For whom which period of a fee kind is charged (#720), for a family fee one row per person of the family. A period listed here is not charged again.

| Column | Type | Meaning |
|---|---|---|
| `person_id` | ID | ID of the person the fee is for |
| `person_name` | text | Name of that person |
| `fee_kind_id` | ID | ID of the fee kind |
| `period_from` | date | First day of the period |
| `period_to` | date | Last day of the period |
| `charge_id` | ID | ID of the charge for it |

### register_fee_debits

The direct debits of the closed runs (#720), one row per payer and run, without the IBAN.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the direct debit |
| `run_id` | ID | ID of the run |
| `payer_person_id` | ID | ID of the person who pays, empty once they were deleted |
| `payer_name` | text | Name of that person when the run was closed |
| `payer_number` | text | Member number of that person |
| `holder_name` | text | Account holder |
| `mandate_reference` | text | Mandate reference |
| `mandate_date` | date | Day the mandate was signed |
| `sequence` | text | `first` (first debit) or `recurring` (recurrent debit) |
| `amount` | text | Amount in euros |
| `end_to_end_id` | text | Reference on the statement |
| `purpose` | text | Purpose |
| `returned_on` | date | Day the bank gave it back, empty if it did not |
| `return_reason` | text | Reason given by the bank |
| `return_fee` | text | Fee of the bank in euros |

### register_fee_debit_charges

Which charges a direct debit collected (#720).

| Column | Type | Meaning |
|---|---|---|
| `debit_id` | ID | ID of the direct debit |
| `charge_id` | ID | ID of the charge |
| `active` | yes/no | No after a returned debit, the charge can then be collected again |

### register_retention

The retention periods of the card index (#724), one row once they have been saved.

| Column | Type | Meaning |
|---|---|---|
| `left_months` | number | Months after leaving until the data may be erased |
| `deceased_months` | number | Months after death, empty: the deceased stay for the chronicle |
| `keep_chronicle` | yes/no | Whether name, number, honours and periods stay as a chronicle after an erasure |

### register_honour_settings

The rules for all honours (#1440, #1442), one row once the club has saved them.

| Column | Type | Meaning |
|---|---|---|
| `active_covers_supporting` | yes/no | Whether an awarded honour for active years stands for the steps for supporting years and the whole membership of the same issuer up to the same number of years |
| `honorary_ends_club_honours` | yes/no | Whether honorary members get no further honours of the club |

### register_bank_access

Who looked at, changed, deleted, took bank data into an information file or downloaded them with the file of a fee run (#724, #720), only with `mitglieder.protokoll`. The bank data themselves are not in it.

| Column | Type | Meaning |
|---|---|---|
| `at` | time | Time |
| `action` | text | `view`, `change`, `delete`, `information` or `collect` (file of a fee run) |
| `person_id` | ID | ID of the person, empty if they were deleted |
| `member_number` | text | Member number of the person |
| `user_id` | ID | ID of the user, empty if they were deleted |
| `user_name` | text | Name of the user |

### register_import_matches

What was assigned when member lists were imported (#722), so the next import suggests it again.

| Column | Type | Meaning |
|---|---|---|
| `kind` | text | `column`, `status`, `area`, `function`, `qualification`, `instrument`, `honour`, `relation`, `fee`, `salutation` or `person` |
| `source` | text | Name in the list, for a person only a checksum of the row |
| `target` | text | Role of the column, chosen salutation, ID of the honour, relation type (with the side) or fee kind, or `skip` for "not taken" |
| `person_id` | ID | ID of the person |
| `value_id` | ID | ID of the entry of the value list |
| `instrument_id` | ID | ID of the instrument |

## Accounting

Workbook `buchhaltung.xlsx`.

All tables start with `accounting_`. The books belong to the club and are therefore in the export once, in the folder of the leading group. When the account keeps further books, such as those of the friends' association, they are kept apart in the folder of the group that leads them. The receipts are below `files/<group>/buchhaltung/documents/`, also those whose file lies in another module. Not exported are the IBANs of the money accounts and members (only country and last four digits) and the internal keys of the file store.

### accounting_settings

The settings of the books, one row.

| Column | Type | Meaning |
|---|---|---|
| `fiscal_year_start_month` | number | Month in which the fiscal year starts (1 to 12) |
| `nonprofit` | yes/no | Whether the club is a non-profit |
| `tax_number` | text | Tax number of the club |
| `tax_office` | text | Tax office in charge |
| `datev_consultant_number` | text | Consultant number of the tax adviser at DATEV |
| `datev_client_number` | text | Client number of the club at DATEV |
| `account_number_length` | number | How many digits an account number has |
| `chart` | text | Chart the list of accounts started with (`skr42` or empty) |
| `locked_until` | date | Last locked day, empty while nothing is locked |
| `integrity_checked_at` | time | When the audit log and the locked bookings were checked last |
| `integrity_findings` | text | What that check found, as JSON; empty when all is unchanged |
| `second_approval_from` | decimal | Amount from which an expense claim needs a second approval, empty for never |
| `expense_sheet_note` | text | Hint on the blank sheet for expenses (#1429), empty for the built-in one |
| `expense_sheet_footer` | text | Footer of that sheet |
| `expenses_told_on` | date | When the treasurer last got a mail about expense claims |
| `last_claim_number` | number | Number given to an expense claim last, also a deleted one |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_vat_periods

The VAT status with the day from which it applies. Before the first row the club counts as a small business.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `valid_from` | date | First day on which the status applies |
| `status` | text | `small_business` (§ 19 UStG) or `standard` (regular taxation) |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_fiscal_years

The fiscal years.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `name` | text | Name, e.g. `2026` or `2026-27` |
| `starts_on` | date | First day |
| `ends_on` | date | Last day |
| `status` | text | `open` or `closed` |
| `closed_at` | time | When the year was closed |
| `closed_by_id` | ID | ID of the person who closed it |
| `closed_by_name` | text | Name of that person |
| `last_number` | number | Running number given out last |
| `retain_until` | date | Last day the data has to be kept |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_ledger_groups

The account groups for the budget and the reports.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `direction` | text | `in` (income) or `out` (expenses) |
| `position` | number | Place among the groups of the same direction, from 1 |
| `name` | text | Name |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_ledger_accounts

The chart of accounts: what money comes in and goes out for.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `number` | text | Account number |
| `name` | text | Name of the account |
| `kind` | text | `income`, `expense`, `asset` (purchase for years), `money` (belongs to a money account), `transit` (passing through) or `tax` (VAT with the tax office) |
| `sphere` | text | Area of the club (sphere): `ideal`, `asset_management`, `purpose_business`, `commercial`, empty where none applies |
| `default_tax_key` | text | Tax key a line with this account gets first |
| `ledger_group_id` | ID | ID of the account group |
| `ledger_group_name` | text | Name of the account group, empty for none |
| `from_chart` | yes/no | Whether the account comes from the shipped chart |
| `archived` | yes/no | Whether the entry is no longer offered |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_proposal_accounts

Which ledger account a proposal of another module gets, one row per occasion.

| Column | Type | Meaning |
|---|---|---|
| `topic` | text | Occasion: `score_purchase` (sheet music bought), `item_purchase` (something bought for the inventory), `repair` (repair and maintenance), `cash_desk` (takings of a cash desk), `expense` (expense claim of a member) or `membership_fee` (membership fees) |
| `ledger_account_id` | ID | ID of the ledger account |
| `ledger_account_number` | text | Number of the ledger account |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_money_accounts

The money accounts: bank accounts, cash boxes and PayPal. The IBAN itself is not in the export.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `name` | text | Name of the money account |
| `kind` | text | `bank`, `cash`, `paypal` or `other` |
| `ledger_account_id` | ID | ID of the ledger account |
| `ledger_account_number` | text | Number of the ledger account |
| `has_iban` | yes/no | Whether an IBAN is stored |
| `iban_hint` | text | Country and last four digits of the IBAN |
| `csv_mapping` | text | Which columns the CSV files of the bank have, as JSON; empty while only the known layouts are read |
| `archived` | yes/no | Whether the entry is no longer offered |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_opening_balances

The opening balances, one row per fiscal year and money account.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `fiscal_year_id` | ID | ID of the fiscal year |
| `fiscal_year_name` | text | Name of the fiscal year |
| `money_account_id` | ID | ID of the money account |
| `money_account_name` | text | Name of the money account |
| `amount` | decimal | Balance on the first day in euros, negative for a debt |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_cost_centers

The cost centers: groups, projects and custom ones.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `code` | text | Code, at most 36 characters |
| `name` | text | Name |
| `kind` | text | `group`, `project` or `custom` |
| `group_id` | ID | ID of the group it stands for |
| `group_name` | text | Name of the group |
| `planning_project_id` | ID | ID of the project of the module Organisation |
| `planning_project_name` | text | Name of that project |
| `archived` | yes/no | Whether the entry is no longer offered |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_budget_lines

The budget: one planned amount per fiscal year, cost center and ledger account or account group.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `fiscal_year_id` | ID | ID of the fiscal year |
| `fiscal_year_name` | text | Name of the fiscal year |
| `ledger_account_id` | ID | ID of the ledger account, empty for a plan of a group |
| `ledger_account_number` | text | Account number |
| `ledger_group_id` | ID | ID of the account group |
| `ledger_group_name` | text | Name of the account group, empty for none |
| `cost_center_id` | ID | ID of the cost center, empty for entries without one |
| `cost_center_code` | text | Code of the cost center |
| `amount` | decimal | Planned amount in euros, always positive; the account or the group tells whether it is income or an expense |
| `note` | text | Note |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_documents

The receipts.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `filename` | text | File name at the upload |
| `file` | text | Path of the file in the archive |
| `content_type` | text | File type |
| `size` | number | Size in bytes |
| `sha256` | text | Checksum of the file, to compare it with the archive |
| `file_error_at` | time | When a check found the file missing or changed, empty when all is well |
| `from_other_module` | yes/no | Whether the file lies in another module, e.g. with a score set |
| `kind` | text | `invoice`, `receipt`, `bank_statement`, `cash_count`, `donation` or `other` |
| `document_date` | date | Date on the receipt |
| `amount` | decimal | Amount on the receipt in euros |
| `issuer` | text | Who issued the receipt |
| `datev_guid` | ID | Identifier under which DATEV finds the receipt |
| `uploaded_by_id` | ID | ID of the person who uploaded it |
| `uploaded_by_name` | text | Name of that person |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_entries

The bookings with their head, drafts and reversals included. What the money was for is in `accounting_entry_lines`.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `display_number` | text | Receipt number of fiscal year and running number, e.g. `2026-0001`, empty for a draft |
| `status` | text | `draft` or `booked` (posted) |
| `fiscal_year_id` | ID | ID of the fiscal year |
| `fiscal_year_name` | text | Name of the fiscal year |
| `number` | number | Running number in the fiscal year, without gaps |
| `booked_on` | date | Day on which the money moved |
| `document_date` | date | Date on the receipt |
| `service_date` | date | Day of the service, if it differs from the date of the receipt |
| `document_number` | text | Own receipt number of the club |
| `external_reference` | text | Invoice number of the other party |
| `counterparty` | text | Who paid or received the money |
| `text` | text | Booking text |
| `no_document_reason` | text | Why there is no receipt, empty with one |
| `direction` | text | `in` (income), `out` (expense) or `transfer` (between two money accounts) |
| `amount` | decimal | Amount in euros, gross; negative only for a reversal |
| `money_account_id` | ID | ID of the money account |
| `money_account_name` | text | Name of the money account |
| `transfer_money_account_id` | ID | Transfers only: ID of the money account the money went to |
| `transfer_money_account_name` | text | Name of that money account |
| `reversal_of_id` | ID | Reversals only: ID of the booking it cancels |
| `reversal_of_number` | text | Reversals only: receipt number of that booking |
| `recurring_entry_id` | ID | ID of the recurring booking it was made from |
| `recurring_entry_name` | text | Name of that recurring booking |
| `recurring_on` | date | Date it was made for |
| `booked_at` | time | When it was posted |
| `booked_by_id` | ID | ID of the person who posted it |
| `booked_by_name` | text | Name of that person |
| `locked_at` | time | When the booking was locked |
| `exported_at` | time | When it was handed over to DATEV |
| `version` | number | Counts up with every change |
| `created_by_id` | ID | ID of the person who created it |
| `created_by_name` | text | Name of that person |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_entry_lines

The split of the bookings, one row per ledger account. The amounts of the lines add up to the amount of the booking, a transfer has no lines.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `entry_id` | ID | ID of the booking |
| `entry_number` | text | Receipt number of the booking, empty for a draft |
| `position` | number | Order, from 1 |
| `ledger_account_id` | ID | ID of the ledger account |
| `ledger_account_number` | text | Number of the ledger account |
| `ledger_account_name` | text | Name of the ledger account |
| `cost_center_id` | ID | ID of the cost center, empty without one |
| `cost_center_code` | text | Code of the cost center |
| `sphere` | text | Area of the club (sphere): `ideal`, `asset_management`, `purpose_business`, `commercial`, empty where none applies |
| `tax_key` | text | Tax key: `not_taxable`, `exempt`, `exempt_counting`, `small_business`, `output_reduced`, `output_standard`, `input_reduced`, `input_standard`, `reverse_charge`, `no_input_tax` |
| `tax_rate` | decimal | Tax rate in percent on the day of the booking |
| `amount` | decimal | Amount in euros, gross |
| `net_amount` | decimal | Net in euros |
| `tax_amount` | decimal | Tax in euros, on top of the amount for `reverse_charge` |
| `text` | text | Text of the line |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_entry_documents

Which receipt belongs to which booking. One receipt may belong to several bookings.

| Column | Type | Meaning |
|---|---|---|
| `entry_id` | ID | ID of the booking |
| `entry_number` | text | Receipt number of the booking, empty for a draft |
| `document_id` | ID | ID of the receipt |
| `document_name` | text | File name of the receipt |
| `created_at` | time | Created |

### accounting_proposals

Proposals for bookings from other modules.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `status` | text | `open`, `accepted`, `rejected` or `changed` (the source changed after it was accepted) |
| `source_kind` | text | Kind of the object the proposal comes from |
| `source_id` | ID | ID of that object |
| `group_id` | ID | ID of the group |
| `group_name` | text | Name of the group |
| `direction` | text | `in` (income), `out` (expense) or `transfer` (between two money accounts) |
| `amount` | decimal | Amount in euros, gross |
| `occurred_on` | date | Day of the purchase |
| `text` | text | Proposed booking text |
| `counterparty` | text | Who paid or received the money |
| `external_reference` | text | Invoice number |
| `money_account_id` | ID | ID of the proposed money account |
| `money_account_name` | text | Name of the proposed money account |
| `document_id` | ID | ID of the receipt |
| `document_name` | text | File name of the receipt |
| `entry_id` | ID | ID of the booking made from it |
| `entry_number` | text | Receipt number of that booking |
| `reason` | text | Why it was rejected |
| `withdrawn` | yes/no | Whether the object is gone or has no amount any more |
| `decided_at` | time | When it was decided last |
| `decided_by_id` | ID | ID of the person who decided |
| `decided_by_name` | text | Their name |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_proposal_lines

The proposed split, for example of a festival cash box into food and drinks.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `proposal_id` | ID | ID of the proposal |
| `position` | number | Order, from 1 |
| `text` | text | Text of the line |
| `ledger_account_id` | ID | ID of the ledger account |
| `ledger_account_number` | text | Number of the ledger account |
| `cost_center_id` | ID | ID of the cost center, empty without one |
| `cost_center_code` | text | Code of the cost center |
| `sphere` | text | Area of the club (sphere): `ideal`, `asset_management`, `purpose_business`, `commercial`, empty where none applies |
| `tax_key` | text | Tax key: `not_taxable`, `exempt`, `exempt_counting`, `small_business`, `output_reduced`, `output_standard`, `input_reduced`, `input_standard`, `reverse_charge`, `no_input_tax` |
| `amount` | decimal | Amount in euros, gross |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_recurring_entries

Recurring bookings (#1004); on every date a draft is made of them.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the recurring booking |
| `name` | text | Name |
| `rhythm` | text | How often: `monthly`, `quarterly`, `half_yearly`, `yearly` |
| `next_on` | date | Next date |
| `due_day` | number | Day of the month the dates follow; shorter months take their last day |
| `ends_on` | date | Last day a draft is made for, empty without an end |
| `paused` | yes/no | Whether no drafts are made at the moment |
| `direction` | text | `in`, `out`, `transfer` |
| `amount` | decimal | Amount in euros, gross |
| `money_account_id` | ID | ID of the money account |
| `money_account_name` | text | Name of the money account |
| `transfer_money_account_id` | ID | Transfers only: ID of the target |
| `transfer_money_account_name` | text | Transfers only: name of the target |
| `counterparty` | text | Payer or payee |
| `text` | text | Text of the booking |
| `no_document_reason` | text | Reason when there is never a receipt |
| `created_by_id` | ID | ID of the person who added it |
| `created_by_name` | text | Name of that person |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_recurring_lines

The split every draft gets.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `recurring_entry_id` | ID | ID of the recurring booking |
| `position` | number | Order, from 1 |
| `ledger_account_id` | ID | ID of the ledger account |
| `ledger_account_number` | text | Number of the ledger account |
| `cost_center_id` | ID | ID of the cost center, empty without one |
| `cost_center_code` | text | Code of the cost center |
| `sphere` | text | Area of the club (sphere): `ideal`, `asset_management`, `purpose_business`, `commercial`; empty for the usual one of the ledger account |
| `tax_key` | text | Tax key: `not_taxable`, `exempt`, `exempt_counting`, `small_business`, `output_reduced`, `output_standard`, `input_reduced`, `input_standard`, `reverse_charge`, `no_input_tax`; empty for the usual one of the ledger account |
| `amount` | decimal | Amount in euros, gross |
| `text` | text | Text of the line |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_bank_imports

The imported bank statements (#696). The file itself is in `accounting_documents`.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `money_account_id` | ID | ID of the money account |
| `money_account_name` | text | Name of the money account |
| `document_id` | ID | ID of the receipt with the file |
| `document_name` | text | File name |
| `file_format` | text | `camt` or `csv` |
| `starts_on` | date | First day |
| `ends_on` | date | Last day |
| `opening_balance` | decimal | Opening balance, empty when the file names none |
| `closing_balance` | decimal | Closing balance, empty when the file names none |
| `turnover` | decimal | Sum of all transactions of the file |
| `transaction_count` | number | Transactions in the file |
| `duplicate_count` | number | How many of them were there already |
| `ignored_count` | number | Rows left out |
| `created_by_id` | ID | ID of the person who imported it |
| `created_by_name` | text | Name of that person |
| `created_at` | time | Imported |

### accounting_bank_transactions

The transactions of the bank statements. The IBAN of the other side is only there in short.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `import_id` | ID | ID of the statement it came with first |
| `money_account_id` | ID | ID of the money account |
| `money_account_name` | text | Name of the money account |
| `position` | number | Order in the file, from 0 |
| `booked_on` | date | Booking day |
| `value_date` | date | Value date |
| `amount` | decimal | Amount in euros, negative for money out |
| `fee` | decimal | Fee that is part of the amount, empty without one |
| `counterparty` | text | Name of the other side |
| `has_iban` | yes/no | Whether an IBAN is stored |
| `iban_hint` | text | Country and last four digits of the IBAN |
| `purpose` | text | Purpose |
| `booking_text` | text | Kind of the transaction as the bank wrote it |
| `reference` | text | Reference of the bank |
| `payment_reference` | text | Reference of the payment file (#699), empty without one |
| `status` | text | `open`, `matched` (assigned to an entry) or `booked` (an entry was made from it) |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_bank_links

Which transaction belongs to which entry.

| Column | Type | Meaning |
|---|---|---|
| `transaction_id` | ID | ID of the transaction |
| `entry_id` | ID | ID of the entry |
| `entry_number` | text | Number of the entry, empty for a draft |
| `created_by_id` | ID | ID of the person who assigned them |
| `created_by_name` | text | Name of that person |
| `created_at` | time | Assigned |

### accounting_bank_rules

The bank rules: where transactions of an IBAN or with a text belong.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `direction` | text | `in` (income) or `out` (expense) |
| `has_iban` | yes/no | Whether an IBAN is stored |
| `iban_hint` | text | Country and last four digits of the IBAN |
| `counterparty` | text | Name behind the IBAN |
| `search_text` | text | Text in name, purpose or kind |
| `ledger_account_id` | ID | ID of the ledger account |
| `ledger_account_number` | text | Number of the ledger account |
| `cost_center_id` | ID | ID of the cost center, empty without one |
| `cost_center_code` | text | Code of the cost center |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_expense_claims

The expense claims of the members (#699). The receipts are in `files/<group>/buchhaltung/expenses/`.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `number` | number | Running number within the club |
| `label` | text | Number as it is shown (`AL-00017`) |
| `user_id` | ID | ID of the member, empty when the user was deleted |
| `member_name` | text | Name of the member |
| `status` | text | `submitted`, `question`, `second_approval` (waits for the second approval), `approved`, `handed_over` (in a payment file), `reimbursed`, `rejected` or `donated` |
| `amount` | decimal | Amount in euros |
| `spent_on` | date | Day on the receipt |
| `purpose` | text | What the money was for |
| `cost_center_id` | ID | ID of the cost center, empty without one |
| `cost_center_code` | text | Code of the cost center |
| `has_iban` | yes/no | Whether an IBAN is still stored |
| `iban_hint` | text | Country and last four digits of the IBAN |
| `account_holder` | text | Account holder |
| `donate` | yes/no | Whether the member does without the money |
| `filename` | text | File name of the receipt |
| `content_type` | text | File type of the receipt |
| `size` | number | Size of the receipt in bytes |
| `file` | text | Path of the receipt in the archive |
| `client_id` | ID | ID under which the app created it, empty for one entered on the web |
| `question` | text | Last question of the treasurer |
| `answer` | text | Answer of the member |
| `reason` | text | Reason of the rejection |
| `ledger_account_id` | ID | ID of the ledger account, empty before the approval |
| `ledger_account_number` | text | Number of the ledger account |
| `approved_at` | time | When it was approved |
| `approved_by_id` | ID | ID of who approved it |
| `approved_by_name` | text | Name of that person |
| `second_approved_at` | time | When the second approval came |
| `second_approved_by_id` | ID | ID of the second person |
| `second_approved_by_name` | text | Name of the second person |
| `payment_id` | ID | ID of the payment file |
| `payment_reference` | text | Reference of the payment file |
| `done_at` | time | When it was reimbursed, rejected or donated |
| `told_at` | time | When the treasurer last got a mail about it |
| `notice` | text | Which mail to the member is still due, else empty |
| `notice_tries` | number | How often Tutti tried to send that mail |
| `created_by_id` | ID | ID of who entered it |
| `created_by_name` | text | Name of that person |
| `created_at` | time | Handed in |
| `updated_at` | time | Last changed |

### accounting_expense_payments

The payment files for expense claims. The file itself is stored nowhere.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `reference` | text | Reference of the file, the bank shows it too. It counts on when a claim is taken out (`…-2`) |
| `money_account_id` | ID | ID of the money account |
| `money_account_name` | text | Name of the money account |
| `execute_on` | date | Day to carry it out |
| `debtor_name` | text | Name of the club as it is in the file, empty for older imports |
| `has_iban` | yes/no | Whether the IBAN the file pays from is stored |
| `iban_hint` | text | Country and last four digits of that IBAN |
| `created_by_id` | ID | ID of who made it |
| `created_by_name` | text | Name of that person |
| `created_at` | time | Made, or a claim was last taken out |

### accounting_payout_details

Bank data members keep for their next claim.

| Column | Type | Meaning |
|---|---|---|
| `user_id` | ID | ID of the member |
| `user_name` | text | Name of the member |
| `iban_hint` | text | Country and last four digits of the IBAN |
| `account_holder` | text | Account holder |
| `updated_at` | time | Last changed |

### accounting_donation_settings

What the donation receipts say about the club (#700), one row. The picture of the signature is not exported.

| Column | Type | Meaning |
|---|---|---|
| `club_name` | text | Name of the club in its statutes |
| `street` | text | Street and house number |
| `postal_code` | text | Postal code |
| `city` | text | City |
| `notice_kind` | text | `exemption` (exemption notice), `assessment` (annex to the corporation tax assessment) or `statutes` (finding under § 60a AO), empty without one |
| `notice_date` | date | Date of the notice |
| `notice_period` | text | Last assessment period |
| `purposes` | text | Purposes the club promotes |
| `fees_deductible` | yes/no | Whether membership fees are tax deductible |
| `machine_reported_on` | date | When the tax office was told about receipts without a signature by hand |
| `signer` | text | Name and office of who signs |
| `has_signature` | yes/no | Whether a picture of the signature is stored |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_donors

Who gave something to the club.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `person_id` | ID | ID of the person in the member register, empty without a link |
| `user_id` | ID | ID of the member who waived the refund of an expense, else empty |
| `name` | text | Name of the person or company |
| `street` | text | Street and house number |
| `postal_code` | text | Postal code |
| `city` | text | City |
| `country` | text | Country, empty for Germany |
| `email` | text | Email address |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_donations

The donations to the club. The columns from `description` to `document_name` are only for a thing.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `donor_id` | ID | ID of the donor |
| `donor_name` | text | Name of the donor |
| `kind` | text | `money`, `in_kind` (a thing) or `expense_waiver` (waived refund of an expense) |
| `amount` | decimal | Amount or value of the thing in euros |
| `donated_on` | date | Day of the donation |
| `purpose` | text | Note what it is for |
| `entry_id` | ID | ID of the booking that holds the money |
| `entry_number` | text | Number of the booking |
| `claim_id` | ID | ID of the expense claim that was waived |
| `claim_number` | text | Number of the expense claim |
| `description` | text | What the thing is |
| `age` | text | Age of the thing |
| `condition` | text | Condition of the thing |
| `purchase_price` | decimal | Former purchase price in euros |
| `origin` | text | `business` (out of a business), `private` or `unknown` (the donor did not say) |
| `valuation` | text | How the value was found |
| `document_id` | ID | ID of the document about the value |
| `document_name` | text | File name of the document |
| `created_by_id` | ID | ID of who entered it |
| `created_by_name` | text | Name of that person |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_donation_receipts

The donation receipts, with the cancelled ones. The PDFs are in `files/<group>/buchhaltung/donation-receipts/`.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `year` | number | Year of the donations |
| `number` | number | Running number within the year |
| `label` | text | Number as it is on the receipt (`ZB-2026-0001`) |
| `kind` | text | Official template: `money`, `in_kind` (a thing) or `collective` (several donations) |
| `donor_id` | ID | ID of the donor |
| `donor_name` | text | Name on the day of issue |
| `donor_street` | text | Street on the day of issue |
| `donor_postal_code` | text | Postal code on the day of issue |
| `donor_city` | text | City on the day of issue |
| `donor_country` | text | Country, empty for Germany |
| `amount` | decimal | Confirmed amount in euros |
| `period_start` | date | First day of the period |
| `period_end` | date | Last day of the period |
| `issued_on` | date | Day of issue |
| `issued_by_id` | ID | ID of who issued it |
| `issued_by_name` | text | Name of that person at that time |
| `machine_made` | yes/no | Whether it is valid without a signature by hand |
| `size` | number | Size of the PDF in bytes |
| `sha256` | text | Checksum of the PDF |
| `file` | text | Path of the PDF in the archive |
| `replaces_id` | ID | ID of the cancelled receipt it replaces |
| `replaces_number` | text | Number of the replaced receipt |
| `cancelled_at` | time | When it was cancelled |
| `cancelled_by_id` | ID | ID of who cancelled it |
| `cancelled_by_name` | text | Name of that person |
| `cancel_reason` | text | Reason of the cancellation |
| `mail_state` | text | `none` (not sent), `queued` (about to go out), `sent` or `failed` |
| `mail_to` | text | Email address it went or goes to |
| `mail_tries` | number | How often Tutti tried to send the mail |
| `mailed_at` | time | When it was sent |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_donation_receipt_items

Which donations a receipt confirms.

| Column | Type | Meaning |
|---|---|---|
| `receipt_id` | ID | ID of the receipt |
| `receipt_number` | text | Number of the receipt |
| `donation_id` | ID | ID of the donation |

### accounting_audits

The audits of the books (#704), with the running ones. The audit reports are in `files/<group>/buchhaltung/audits/`.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `label` | text | Name of the fiscal year, or the days when only a part of it is audited |
| `fiscal_year_id` | ID | ID of the fiscal year |
| `fiscal_year_name` | text | Name of the fiscal year |
| `starts_on` | date | First day of the audited period |
| `ends_on` | date | Last day of the audited period |
| `first_auditor_id` | ID | ID of the auditor, empty once their account is deleted |
| `first_auditor_name` | text | Name of the auditor when the audit was started |
| `second_auditor_id` | ID | ID of the second auditor |
| `second_auditor_name` | text | Name of the second auditor, empty when only one person audits |
| `advice` | text | Recommendation to the general assembly: `discharge` or `no_discharge`, empty while the audit is running |
| `findings` | text | What the auditors wrote themselves |
| `closed_at` | time | When the audit was closed |
| `closed_by_id` | ID | ID of the person who closed it |
| `closed_by_name` | text | Name of the person |
| `size` | number | Size of the audit report in bytes |
| `sha256` | text | Checksum of the audit report |
| `file` | text | Path of the audit report in the archive |
| `created_by_id` | ID | ID of the person who started it |
| `created_by_name` | text | Name of the person |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_audit_samples

The samples of the audits. A random one can be repeated: the bookings with the smallest SHA-256 checksum of `<seed>:<running number>` were drawn.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `audit_id` | ID | ID of the audit |
| `audit_label` | text | Name of the audit |
| `kind` | text | `random` or `amount` (all from an amount on) |
| `seed` | number | Seed of the random draw |
| `size` | number | Number that was asked for in a random draw |
| `min_amount` | decimal | Amount in euros from which on all were drawn |
| `population` | number | Bookings of the period at that moment |
| `drawn` | number | Bookings that were drawn |
| `created_at` | time | Drawn |

### accounting_audit_marks

What the auditors noted about a booking, with question and answer.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `audit_id` | ID | ID of the audit |
| `audit_label` | text | Name of the audit |
| `entry_id` | ID | ID of the booking |
| `entry_number` | text | Number of the booking |
| `sampled` | yes/no | Whether the booking is part of a sample |
| `state` | text | `open` (drawn, not looked at yet), `checked`, `question` (waiting for an answer), `answered` or `finding` (objected to) |
| `notes` | text | History as JSON, the oldest note first: kind, time, person and text |
| `entry_digest` | text | Checksum of the booking when an auditor looked at it last |
| `created_at` | time | Created |
| `updated_at` | time | Last changed |

### accounting_audit_log

The audit log of the books (#695): who booked, changed, reversed, locked or closed what. Every row carries a checksum over itself and the row before, so any later change shows.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the row |
| `seq` | number | Number of the row, without gaps |
| `occurred_at` | time | When |
| `actor_id` | ID | ID of the person, empty for Tutti itself |
| `actor_name` | text | Name of the person at that time |
| `action` | text | `booked`, `updated`, `reversed`, `locked`, `period_locked`, `year_closed`, `year_deleted`, `retention_lifted`, `retention_restored`, `bank_matched`, `bank_released`, `second_approval_changed`, `vat_status_changed`, `donation_setup_changed`, `donation_signature_stored`, `donation_signature_removed`, `receipt_issued`, `receipt_cancelled`, `audit_started`, `audit_closed`, `audit_deleted`, `books_renamed` (legal entity renamed), `books_imported` (bookings of another program taken over) or `imported` (taken over from an account export) |
| `object_kind` | text | `buchhaltung.entry` (booking), `buchhaltung.document` (receipt), `buchhaltung.fiscal_year` (fiscal year), `buchhaltung.donation_receipt` (donation receipt), `buchhaltung.audit` (audit) or `buchhaltung.books` (the books) |
| `object_id` | ID | ID of the object, empty for a period |
| `label` | text | What people know it by, e.g. the receipt number |
| `data` | text | Details as JSON, for a change the old and the new value |
| `prev_hash` | text | Checksum of the row before |
| `hash` | text | Checksum of the row (SHA-256) |
| `origin_account_id` | ID | ID of the account the checksum was computed with: the account the row was written in. After a move that is the former account for old rows |
