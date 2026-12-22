# Table export

Tutti writes the data of a group as tables that open in Excel, LibreOffice, or any other spreadsheet program. The tables belong to the account export (ZIP on the account page, version 4). They are meant for reading, analysing, and processing further; to move groups to another Tutti installation, use the account import with `export.json`.

## Structure of the archive

```
export.json                              complete data for the import into Tutti
tables/<Group>/<module>.xlsx             all tables of a module, one sheet per table
tables/<Group>/<module>/<table>.csv      the same tables as CSV
files/<Group>/…                          files (parts, logos, photos, receipts) the tables refer to
```

- `<Group>` is the name of the group; with two groups of the same name, the short name follows in square brackets.
- The module `allgemein` ("General") holds what belongs to no module: group, members, roles, history, loans, loan terms, short links, value lists, the role log, and former short names. Every module that is switched on has its own workbook (`## <Module>` below).
- `files/<Group>/` has the same folder name as `tables/<Group>/`.
- References to files appear in the tables as the full path of the file in the archive, exactly as it is (`files/<Group>/allgemein/logo.png`).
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

Besides the account export, the administration of every module (and "General") has the page **Export** at `/g/<slug>/admin/export/<module>`. The button "Export" builds a ZIP in the background with just that module of that group: the same tables (`tables/<group>/<module>.xlsx` and the CSV files) and the files they refer to (`files/<group>/…`), without `export.json`. The ZIP appears in the list of the page with state, time, size, expiry date and download. Like the account export it is available for 7 days and deleted afterwards; only one export per module and group runs at a time.

| Module | Setup right | Also needed |
|---|---|---|
| General | `gruppe.verwalten` | nothing, the general part has no read right |
| Sheet music | `noten.schreiben` | `noten.lesen` |
| Import | `import.verwenden` | nothing, the import has no read right |
| Inventory | `inventar.schreiben` | `inventar.lesen` |
| Organization | `organisation.vorlagen` | `organisation.lesen` |
| Committee | `ausschuss.vorlagen` | `ausschuss.lesen` |
| Member records | `mitglieder.einrichten` | `mitglieder.lesen` |

The export needs the setup right **and** the read right of the module, because it never holds more than the person sees in the app. Without one of them the page answers 403 (view, start and download), and the entry "Export" is not in the sidebar. A foreign group or a module that is switched off answers 404. The download checks the rights again and also requires the restricted rights the export was built with: whoever lacks one of them (or no longer holds it) does not see the export in the list, and the download answers 404. If someone switches the module off between start and run, the export ends as failed. While an export of the module runs (also one of someone else) the page disables the button and only says that one is running; a module export does not block the account export.

The same steps work through the API under `/api/v1/g/<slug>/export` (name the parts, list exports, start, download the ZIP), with the same rights and answers; see [API](api/endpunkte.md).

What a person may not see is not in the export of its module; the account export always holds everything and is reserved for the owners of the account. Without the respective right the following is left out:

| Module | Right | Left out of the export |
|---|---|---|
| Committee | `ausschuss.vertraulich` | confidential topics, agenda items, decisions, tasks, links and documents including their files; the states of the minutes (`snapshot` in `committee_meetings` and `committee_meeting_versions`) lose their confidential entries, their checksum `snapshot_sha256` stays as stored and then no longer matches the shortened text. A visible item whose topic is confidential does not name the topic, and a bylaw version or decision that points to a hidden decision does not name its ID. |
| Organization | `organisation.helfer` | the tables `org_people` (card index of helpers) and `org_requests` (requests to helpers) and phone, email and note in `org_contacts` |
| Organization | `organisation.schichten` | the tables `org_info_sheets` and `org_info_sheet_prints` (info sheets with the phone of the contact person) and the default texts `print_texts` in `org_settings` |
| Organization | `organisation.feedback` | the table `org_feedback` and documents and photos that belong to a feedback entry (rows in `org_attachments` with their files) |
| Organization | `inventar.lesen`, `noten.lesen` | rows of `org_reservations` and `org_references` that point to objects of the inventory or the score archive, as long as the person may not read that module |
| Inventory | `inventar.freigeben` | the table `shares` (grants to other groups) |
| General | per kind | the table `history` only holds events of kinds whose history the person may read (for agenda items, topics, decisions and tasks of the committee that means `ausschuss.vertraulich`, for requests to helpers `organisation.helfer`), `loans` only loans of kinds they may see |

Sheet music and Import have no such restrictions: whoever may export them sees everything stored there in the app.

- For new modules: a table, column or file can demand a permission in its schema (`requires`), a row rule comes through `ModuleSpec.export_restrict`; the rights a module looks at are named by `ModuleSpec.export_rights`.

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

### slug_aliases

Former short names of the group; old addresses redirect to the current one.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the former short name |
| `slug` | text | Former short name in addresses (`/g/<slug>`) |
| `created_at` | time | When the short name was given up by a rename |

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
| `created_by_id` | ID | ID of the user who uploaded the file |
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
| `reported_by_id` | ID | User ID of the member who reported; empty when they left the group |
| `reported_by_name` | text | Name of that member |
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
| `expected_quantity` | number | Target quantity at the start |
| `counted_quantity` | number | Quantity counted, 0 means missing, empty while not checked |
| `condition` | text | Condition seen while counting, as a key |
| `note` | text | Remark or measure |
| `checked_at` | time | When the line was checked |
| `checked_by_id` | ID | ID of the user who checked the line |
| `checked_by_name` | text | Name of that user |

## Committee

Workbook `ausschuss.xlsx`. All tables start with `committee_`. The documents are files in `files/<Group>/ausschuss/documents/`, the column `file` names their path in the archive (links have no file, only the address in `url`). Confidential topics, agenda items and documents are included and carry the column `confidential` set to `ja`, because the account export is for the owners of the account. Points in time (`created_at`, `signed_at` and others) are in the local time of the instance, times of day without a date are text `HH:MM`. Not exported: the deletion records for the sync of the app and the preview images of the documents (they are made from the original again).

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
| `snapshot` | text | State when closed (appointments, birthdays, attendance, tasks) as JSON |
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
| `fields_sha256` | text | SHA-256 over the fields of the signature |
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

Documents and photos of the projects. The files are in the archive, the column `file` names the path. The preview images are not exported, they are made from the original again. Photos of a feedback entry (`feedback_id`) are as private as the entry.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the document |
| `project_id` | ID | ID of the project |
| `project_name` | text | Name of the project |
| `task_id` | ID | ID of the task it belongs to |
| `task_title` | text | Name of the task it belongs to |
| `feedback_id` | ID | ID of the feedback entry the photo belongs to |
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
| `helper_retention_years` | number | Years without a request after which the card index suggests deleting a person |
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
| `position` | number | Place in the list, from 0; the first running status is the main status |
| `group_id` | ID | Areas only: ID of the group the area stands for |
| `group_name` | text | Name of that group |
| `role_id` | ID | Functions only: ID of the role the holder has while the function runs |
| `role_name` | text | Name of that role |
| `archived` | yes/no | Whether the entry is no longer offered |
| `reverse_name` | text | Relation kinds only: the name seen from the other side, empty when both sides carry the same name |
| `guardian` | yes/no | Relation kinds only: person A is guardian of person B |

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
| `valid_from` | date | First day |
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
| `valid_from` | date | First day |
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
| `valid_from` | date | First day |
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
| `basis` | text | What the years count: `active_years`, `member_years`, `function_years` or `none` (no rule, never falls due) |
| `years` | number | Full years that must be reached, empty without a rule |
| `function_id` | ID | ID of the function in `register_values`, only for `function_years` (empty: any function) |
| `function_name` | text | Name of that function |
| `position` | number | Place in the catalogue, the first is 0 |
| `archived` | yes/no | Whether the honour is archived (no longer offered or computed) |
| `created_at` | time | Time of creation |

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
| `obtained_on` | date | Day it was earned or, for a certificate of good conduct, inspected |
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

The fee kinds of the club (#719), one row per fee kind. The export holds the four tables on fees and bank data only for members with the right “Fees and bank data”.

| Column | Type | Meaning |
|---|---|---|
| `id` | ID | ID of the fee kind |
| `name` | text | Name |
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

The bank data of the people (#719), one row per person with bank data. The IBAN is never part of the export: it is encrypted in the database, the export only holds the shortened form (`DE•• •••• 3000`).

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
| `updated_at` | time | Time of the last change |

### register_settings

The settings of the card index (#719), one row once the creditor ID is set.

| Column | Type | Meaning |
|---|---|---|
| `creditor_id` | text | Creditor identifier of the club for SEPA direct debits |

### register_retention

The retention periods of the card index (#724), one row once they have been saved.

| Column | Type | Meaning |
|---|---|---|
| `left_months` | number | Months after leaving until the data may be erased |
| `deceased_months` | number | Months after death, empty: the deceased stay for the chronicle |
| `keep_chronicle` | yes/no | Whether name, number, honours and periods stay as a chronicle after an erasure |

### register_bank_access

Who looked at, changed, deleted or took bank data into an information file (#724), only with `mitglieder.protokoll`. The bank data themselves are not in it.

| Column | Type | Meaning |
|---|---|---|
| `at` | time | Time |
| `action` | text | `view`, `change`, `delete` or `information` |
| `person_id` | ID | ID of the person, empty if they were deleted |
| `member_number` | text | Member number of the person |
| `user_id` | ID | ID of the user, empty if they were deleted |
| `user_name` | text | Name of the user |
