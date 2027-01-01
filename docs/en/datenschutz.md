# Data protection for operators

Whoever runs Tutti for the data of a club (on their own or for others) should be able to show a data protection officer, the general assembly or a supervisory authority which measures exist. This page sums up what Tutti does and what the operator has to do, and offers templates for the documents that are usually asked for.

> **Not legal advice.** The page describes how Tutti behaves and gives hints from practice. Whether a measure is enough, a period fits or a notification is due is for the club to decide with its data protection officer or legal advice. Periods and figures in the tables are suggestions to check, not a statement of the law.

The page complements [Operation with Docker](betrieb.md), [Backup and updates](sicherung-und-updates.md) and [Roles and permissions](rollen-und-rechte.md), it does not replace them. Retention periods and disclosure inside the app itself (member management) are described in [Features](funktionen.md).

## What is encrypted and what is not

| Data | How it is stored |
|---|---|
| IBAN of the members, also for expense claims (#699), of the money accounts in the accounting (also with every payment file that leaves them) and of the payers and payees in bank statements (#696) | **encrypted** in the database (Fernet: AES-128-CBC with HMAC, key `DATA_ENCRYPTION_KEY`). The app only shows the country and the last four digits, the IBAN never appears in the API, the history or the log, nor in any table of the export. **Exceptions:** the IBAN of an expense claim is shown to the member and to who transfers the money (`buchhaltung.buchen`), also through the API, never to an AI assistant, and the payment file for the bank holds it. The direct debit file of a fee run (#720) likewise holds the IBANs of the payers; it is stored encrypted in the database, only a person with `mitglieder.beitraege` can download it, and every download is logged. The file of an imported bank statement is a receipt and stays unchanged, with names and complete IBANs, in the file storage and in the export. Whoever has `buchhaltung.lesen` can download it. The account export, which only the owners of the account get, holds the IBANs of the books (`buchhaltung.json`) and of the members (`mitglieder.json`) in clear text, because the key never leaves the installation; the import encrypts them with the key of the new one (#706, #1042). So keep the ZIP file in a protected place |
| Everything else (names, addresses, birth dates, contacts, remark and note, qualifications, loans, minutes, helper data) | **plain text** in the database |
| Files (sheet music, imports, exports, profile pictures, proofs, documents) | plain text in the file storage (`TUTTI_DATA_DIR` or S3 bucket) |
| Backups | as the operator stores them (see [Encrypt dumps and backups](#encrypt-dumps-and-backups)) |

So Tutti encrypts only the IBAN itself. Postgres has no built-in encryption of its database files. Whoever holds a copy of the database or of a backup reads everything except the IBAN. That is why disk encryption is one of the requirements on the host, see below.

Recommendation for operation: disk encryption, TLS between the browser and the reverse proxy, narrow access rights on the server and on dump and backup files.

**Special categories (Art. 9 GDPR).** Details on health, religion, trade union membership and the like do not belong in the remark or note of a person, nor in custom fields or minutes. The app is not built for them, and the fields are not encrypted.

Encrypting further fields or switching to AES-256 is not part of Tutti. That would be a change of its own with a data migration.

## Requirements on the host

A Compose volume cannot encrypt itself. The requirement is therefore: **disk encryption underneath everything Tutti stores.** That includes the database and the directory of the files (sheet music, imports, exports).

| Operation | Encryption |
|---|---|
| Docker Compose on your own server | LUKS or ZFS encryption on the pool that holds `TUTTI_DB_DIR` and `TUTTI_DATA_DIR` |
| Docker Compose at a cloud provider | the provider's encrypted disk, also for additionally mounted volumes |
| Kubernetes | StorageClass with encryption (cloud provider, Longhorn, Ceph RBD) or encrypted disks of the nodes |
| Kubernetes with CloudNativePG | the encryption comes from the StorageClass of the PVCs of the cluster |
| S3 storage for files | switch on encryption at rest at the provider or the storage, access only with the key of Tutti |

Encrypting the disk protects against a stolen disk and against discarded drives. It does not protect against someone who is logged in on the running server. Access rights, updates and a user of their own for Tutti are for that.

## Create the key `DATA_ENCRYPTION_KEY` before the first start

The key has to be ready before the first start of an installation with member management. It is a Fernet key: 32 random bytes, written URL-safe in Base64 (44 characters). Without a running container:

```bash
# from the image, a single run is enough
docker run --rm ghcr.io/tutti-verein/tutti:<version> python -m tutti.data_crypto new

# or without Docker
openssl rand -base64 32 | tr '+/' '-_'
```

The output goes into `.env.local` (`DATA_ENCRYPTION_KEY=…`) and into the password manager, never into `.env`, into Git or into the log.

**Not suitable:** `openssl rand -hex 32`. The result is not a valid Fernet key. The command is only right for `SECRET_KEY` and `METRICS_TOKEN`. If `DATA_ENCRYPTION_KEY` is set but invalid, Tutti still starts but writes a warning to the log at the start (`DATA_ENCRYPTION_KEY is set but is no valid key`), and the bank data stay locked until a valid key is set.

The key must not be lost: a backup of the database is worthless for the IBANs without it. It is kept apart from the database backup, and the password of the backup repository is kept apart from both. Changing the key and the way back are described in [Rotate secrets](betrieb.md#rotate-secrets).

## Technical and organisational measures (Art. 32)

A template to adopt. The column "State in Tutti" describes what the software does, the column "Operator" what the operator has to add.

| Area | State in Tutti | Operator |
|---|---|---|
| Encryption | IBAN stored encrypted (see above), connections over HTTPS (cookies with `Secure` when `BASE_URL` is `https://`) | disk encryption, TLS at the reverse proxy, key in the password manager |
| Sign-in | Only through the OIDC provider, Tutti stores no passwords. Users are recognised by their ID at the provider, not by email or name | secure the provider (passkeys or a second factor), lock the accounts of people who left, see [Setting up sign-in](anmeldung.md) |
| Session | Signed cookie (`SECRET_KEY`), `SameSite=Lax`, valid for 30 days. Signing out also ends the session at the provider when it supports that | rotate `SECRET_KEY` when sessions are to become invalid ([Rotate secrets](betrieb.md#rotate-secrets)) |
| Permissions | Roles and permissions per group in the app, checked on every request, a withdrawn permission applies at once. The permission for bank data (`mitglieder.beitraege`) is separate from the rest of the card index. Members see their own under "My data", the IBAN only shortened; the sheet of a minor never holds any. Whoever maintains the card index but may not see bank data cannot link their own login to a person who has some. A second account at the sign-in provider and an access link would get around this, but the linking is in the history of the person | grant roles sparingly, review them regularly ([Roles and permissions](rollen-und-rechte.md)) |
| Tenant separation | An installation belongs to one club. Within it, accounts and groups separate the data. Other groups and non-members get `404`, not `403`. Automated tests check every route for tenant separation and permissions | for several clubs, one installation per club |
| Traceability | Changes to people, sheet music and inventory appear in the history (who, when, which fields). For bank data the history only says "Bankdaten geändert" | keep logs and access log in a protected place ([Metrics and logs](metriken-und-logs.md)), `ACCESS_LOG_CLIENT_IPS=false` if addresses are not to be stored |
| Data on phones | The native apps keep data on the device for work without a network. The sync delivers only what the member may see, and never bank data. When they lose the permission, the app gets no more data and deletes what it has as soon as it reaches the server again | require devices with a lock and encryption, lock the account at the provider when one is lost |
| Disclosure | Nothing leaves the server while the optional components are off (see below) | switch on optional components only after a check |
| Backups | Instructions for backup and restore in [Backup and updates](sicherung-und-updates.md) | back up daily, encrypt, test restores |
| Updates | Releases with notes ("What's new", GitHub release), fixed image tags, migrations run at the start. Tutti is a beta | raise the tag deliberately, back up first. Update host, Docker, Postgres and the sign-in service promptly |
| Access to the server | The container does not run as root (`PUID`/`PGID`), the Compose publishes no port | SSH access with a key only, rights on `.env.local`, dumps and the data directory for the owner only, never mount the Docker socket into a container |
| Recovery | Dump and files can be restored on a new server | test restores quarterly, set the time to get running again |

## Record of processing activities

A template, one row per module. Purpose, legal basis and recipients are set by the club. The columns name what Tutti stores and who may see it. The modules can be switched on and off per group, a module that is off stores nothing new.

| Module | Data subjects | Data | Who sees it | Deletion |
|---|---|---|---|---|
| Sign-in | everybody who signs in | ID at the provider, display name, email address, profile picture, last login, memberships and roles | board of the group, app admin | with the deletion of the account, users otherwise stay |
| Sheet music | members, parts | sets, parts, assignment of parts to members, loans, notes, part requests with reason and remark (who needs which part on paper, also people without an account, #1467) | members of the group, permissions by role; part requests only the person themselves and who has `noten.schreiben` | with the group or the account, part requests earlier (see retention periods) |
| Inventory | members | items, issues to people, history | `inventar.lesen`, own equipment with `inventar.eigene` | with the group or the account |
| Organisation | members, helpers | projects, tasks, helper card index (name, phone, email), shift plans, bring lists, feedback, cash registers of events (who counted and confirmed, #698) | `organisation.*` by permission, helpers without membership only the organisation | helpers after the period of the helper card index (see retention periods), otherwise with the group |
| Committee | committee members, members at assemblies | meetings, minutes, decisions, attendance, elections, offices; birthdays of third persons entered by hand (deleted a year after the day and in no minutes closed since 2026-12-23); letters with contact persons of other clubs (deleted by hand) | `ausschuss.*`, confidential parts only with the permission | with the group or the account |
| Address book (committee, accounting) | contact persons of other clubs and companies | name, address, email address, salutation, note | `ausschuss.lesen` or `buchhaltung.buchen` | by hand, otherwise with the group or the account |
| Member management | members, relatives | master data, address, birthday, contacts, status, areas, functions, instruments, honours, qualifications with proofs, consents, relations, custom fields; with `mitglieder.beitraege` fees, bank data (IBAN encrypted), SEPA mandates, fee runs with charges and direct debits (#720) | `mitglieder.*` by permission | retention period after leaving (see retention periods), disclosure as PDF and JSON |
| Accounting | members with expense claims, payers and payees, donors, people on receipts | bookings, receipts, bank statements, expense claims (amount, purpose, receipt, IBAN encrypted, #699), donations with name, address and email address of the donors, donation receipts, picture of the signature (#700) | `buchhaltung.*` by permission, own claims with `buchhaltung.auslagen` | retention period of the books, IBAN earlier (see retention periods) |
| Import | members who upload sheet music | uploaded files, import jobs | `import.verwenden` | files after the import, depending on the setting |

**Several legal entities in one account (#1390).** The club and its friends' association are two legal entities and therefore usually two controllers, even when they use the same account. Their books are separate: only the roles of the group that leads each of them give access. The member records, on the other hand, are shared, whoever may read them sees the people of both, and whoever manages fees sees the mandates for both (#1391). So clarify whether both are joint controllers (Art. 26, arrangement) or one processes the data on behalf of the other (Art. 28), and list the processing in the records of both. Whoever does not want shared member records creates an account of its own for the second legal entity.

The table is a framework. Whoever adopts it adds the club's purpose, legal basis, recipients, transfers to third countries and retention period.

## Retention periods by kind of data

Suggestions to check. The column "In Tutti" names what the app lets you set or does on its own.

| Kind of data | In Tutti | Suggestion to check |
|---|---|---|
| Members who left | Period after leaving in *Member management → Administration → Datenschutz*, default 24 months. After it the app points to the deletion, which is done by a click | set the period to fit the bylaws and the club's practice |
| Deceased | period can be set or left empty, the deceased then stay for the chronicle. It goes before the period after leaving | clarify with relatives and the bylaws |
| Chronicle after deletion | can be set: name, number, honours and periods stay. Whoever gets new data later is due for erasure again. The history only keeps the values of these details. | only what the club's history needs |
| Qualifications and proofs | removed by "Daten löschen" of the person, proofs included | proofs only as long as the purpose lasts (such as the validity of a qualification) |
| Bank data | removed by "Daten löschen" | after leaving and the last collection not longer than necessary |
| SEPA mandates | count as expired when unused for 36 months, and are removed by "Daten löschen" | clarify the retention period after the last collection with the bank and the tax adviser |
| Fee bookings | stay in the accounting | statutory retention periods for bookings and vouchers apply there |
| Fee runs, charged fees and direct debits (#720) | stay with name, member number, account holder, amount and mandate reference, also when the person is deleted; they hold no IBAN. The reason of a waiver (#1225) is deleted with the data of the person. The file for the bank holds the IBANs of all payers and is stored encrypted in the database, every download is in the access log. Tutti has no period for deleting them yet | the legal basis is the statutory duty to keep accounting records (§ 147 AO, Art. 17(3)(b) GDPR). Clarify the period with your tax adviser |
| Bookings, receipts, bank statements and audit log of the books (#695, #696) | ten years after the end of the calendar year in which the fiscal year ends. Afterwards the app points it out, deletion takes a click. Names in bookings and in the log stay that long, even when the user account is deleted. The invoice of a booked purchase stays that long too, even when it is deleted at the score set or item (#697). The same goes for the cash report of an event with the names of those who counted and confirmed (#698) and for audits with their report, the names of the auditors, questions and answers (#704) | the legal basis is the statutory duty to keep them (§ 147 AO, Art. 17(3)(b) GDPR). Discuss shorter periods for receipts with your tax adviser |
| Expense claims of members (#699) | Tutti deletes the IBAN at once when the claim is rejected or donated, with the account holder, else 90 days after the reimbursement. The claim with name, purpose, receipt, account holder and the last four digits of the IBAN goes with the fiscal year after ten years. Until it is approved and after a rejection the member can delete it. They delete the remembered bank data at any time; at the latest it goes with the user account. Only the member sees drafts (#707); they hold no bank data, and Tutti deletes them with their receipt one year after the last change | the receipt belongs to the booking, the statutory duty to keep it applies |
| Donors and donation receipts (#700) | a donation receipt stays with PDF, name and address for ten years after the end of the year it was issued in, also a cancelled one. Donation and donor go with the fiscal year as soon as no receipt needs them. A donor without donations can be deleted at any time. A donor linked to the member records keeps the copy of name and address even after "Daten löschen" of the person. The club deletes the picture of the signature in the setup at any time; it stays on receipts that were issued | the legal basis is the duty to keep a duplicate (§ 50 Abs. 7 EStDV, Art. 17(3)(b) GDPR). Whoever may not read the member records still sees the address of linked donors with `buchhaltung.lesen` |
| Data in other modules | go along when a person of the card index is deleted or their data are erased (#1152), in all groups of the club and also with the module off: phone, email and note of the helper card are emptied, on request the whole card is deleted. This also goes for cards of former members. Name and affiliation stay, and so do note and wishes of requests. On returned loans "Deleted person" stands instead of the name and the contact is emptied, also in the history of the object, even when that has been deleted since. Only for objects deleted before this version the name of a member stays in the history. Part requests (#1467) are deleted; the dialog names those where only the name is the same as a hint. A birthday in the committee is deleted when name and day match exactly. As long as something is on loan, nothing can be deleted. The dialog tells before what was found, without the permission in the other module only the number. Loans without a link to the card index (only a name was entered) are not changed automatically: with exactly the same name the dialog names them as a hint, the club has to check them itself. Remarks on loans and in histories stay. When a membership ended before this version, the link is missing: Tutti does not find such a helper card, the period of the helper card index applies to it. Loans and helper cards of a login go on counting as those of the person it was linked to after the link is cut, unless "The link was wrong" is chosen when cutting it. What has been noted for the person since a membership ended is not changed by the checkbox. When a membership made by the card index ends with the cut, the checkbox leaves its loans and helper cards without any link, also when the login is linked to the right person afterwards: the dialog then names loans only as a hint with the same name, and Tutti does not find the helper cards. The checkbox is noted in the history of the person and in the change history of the roles. When the login gets another person, the things of its running memberships count as theirs, also with a login shared by a family. When an account is moved (export and import), loans, their history and helper cards lose the link to the card index; when a group moves to another club, loans and helper cards lose it | write no names or contacts into remarks. Do due deletions before a move and before a family login is linked to somebody else |
| Part requests (#1467) | Tutti deletes those handed over or rejected by itself after a year, all of a member when their membership ends. Open ones for people without an account stay until the music librarian deals with them or deletes them | no setting needed |
| Helpers without membership | period in the helper card index, people neither asked nor on duty for too long are suggested for deletion | period by the rhythm of events |
| Accounts and groups | final deletion by the app admin cannot be undone, removes groups, data and files | export first if the club needs the data |
| Answers of the API to requests with an `Idempotency-Key` (#1061) | 7 days, so an app creates nothing twice after losing reception. They can hold personal data, also data erased in the meantime, and are encrypted with a key derived from `SECRET_KEY` | no setting needed |
| Access log | logs rotate by the settings of Docker and the reverse proxy | set a retention, leave addresses out with `ACCESS_LOG_CLIENT_IPS=false` |
| Backups | keep deleted data until they expire | choose a retention short enough not to undo the club's retention period (for example 7 daily, 4 weekly, 12 monthly states, see [Backup and updates](sicherung-und-updates.md#procedure-and-retention)). When a backup is restored, run the deletions made since again |

The app provides disclosure under Art. 15 from the master sheet of a person ("Auskunft (PDF)" and "Auskunft (JSON)", permission `mitglieder.bearbeiten`). It also covers what accounting, committee and organisation keep about the person. Its last section "Nicht enthalten" names what is not in it, with the reason. Go through that section before handing the file out: if something is missing because of a permission, somebody with that permission requests the information, and the minutes of the committee have to be searched for the name by hand. The account export provides the data of an account to take along, see [Table export](export.md).

## Encrypt dumps and backups

A database dump (`pg_dump`, `pg_dumpall`) holds all master data in plain text, only the IBAN stays encrypted. A dump therefore never belongs unencrypted on a foreign or shared storage.

- A dump is kept only with `chmod 600` (`umask 077` when creating it) and only on encrypted storage until it is cleared away.
- A one-time dump before an update (such as a Postgres major update) is deleted after the check, not kept for good.
- Backups belong in an **encrypted repository**, for example with restic or Borg (example in [Backup and updates](sicherung-und-updates.md#procedure-and-retention)). The password of the repository is in the password manager, kept apart from the backup and from `DATA_ENCRYPTION_KEY`.
- An off-site backup is only one if it can be restored: the password of the repository and `DATA_ENCRYPTION_KEY` must be available even when the server itself is gone.
- The files (`TUTTI_DATA_DIR`) and the S3 bucket belong in the same backup and under the same protection.

## Optional components and third parties

Tutti sends no data to third parties by itself. These components are off and change that:

| Component | What goes to whom | Precaution |
|---|---|---|
| Gravatar fallback (`GRAVATAR_FALLBACK=true`) | hash of the email address and address of the server to Gravatar, at every login | name it in the privacy notice, see [Profile pictures](profilbilder.md) |
| AI image recognition during import (`IMPORT_VISION_ENDPOINT`) | upper area of unrecognised pages to the configured endpoint | preferably an endpoint of your own, otherwise a data processing agreement with the provider, see [Components](komponenten.md#ai-image-recognition-during-import) |
| Email sending (`SMTP_HOST`) | recipient address and content of the messages to the relay | relay of the club or a provider under contract |
| Sign-in provider (OIDC) | ID, name and email of those who sign in are stored there | with Entra ID or a foreign provider, check the provider's contracts |
| S3 storage | all files are with the provider of the storage | contract, location, encryption at the storage |
| Metrics (`METRICS_ENABLED=true`) | counters without personal data, readable only with `METRICS_TOKEN` | keep the token secret |
| MCP server | content an AI assistant fetches from Tutti goes to its provider | per member through OAuth, the member's permissions apply, check the assistant's provider ([MCP server](mcp.md)) |

## Data processing when operating for others

If someone runs Tutti for another club (hosting for third parties), they process that club's data on its behalf. That calls for a data processing agreement (Art. 28) between the club (controller) and the operator (processor). The agreement regulates, among other things:

- subject matter, duration, nature and purpose of the processing and the kinds of data (see the table above),
- the club's instructions, confidentiality of the people who have access,
- the measures from Art. 32 (the table above is the annex),
- sub-processors, such as the data centre, the provider of the S3 storage or of the backup storage,
- help with disclosure, deletion and notification of data breaches,
- return or deletion of all data, backups included, at the end of the contract.

One installation per club with its own key `DATA_ENCRYPTION_KEY`, its own database and its own backup repository makes it easier to return or delete all the data of a club at the end. If a club runs Tutti itself, no such agreement is needed, except with the providers of the components above.

## Reporting route for data breaches

A data breach is any violation in which data are lost, disclosed or changed, such as a stolen server, a lost backup, a wrongly shared link or a taken-over account. A template for the procedure:

1. **Detect and record.** Whoever notices a breach reports it at once to the body named in the club (board, data protection officer), with the time and the observation. Hints come from the log of the app (`X-Request-Id`, see [Metrics and logs](metriken-und-logs.md)) and from the log of the reverse proxy.
2. **Contain.** Lock the affected access, rotate the affected secrets (order and way back in [Rotate secrets](betrieb.md#rotate-secrets)): `SECRET_KEY` (all sessions end), client secret of the provider, database password, and for a stolen server also `DATA_ENCRYPTION_KEY` with `rekey`. For a taken-over account, withdraw the roles and lock the account at the provider.
3. **Assess.** Which data, how many people, how high is the risk? Were the data encrypted (the IBAN yes, everything else only with disk encryption in case of a stolen disk)?
4. **Notify.** A breach that poses a risk to the data subjects is to be reported to the competent supervisory authority, as a rule within 72 hours of becoming aware of it (Art. 33). For a high risk the data subjects are informed too (Art. 34). When operating for others, the operator informs the club without delay, and the club reports on.
5. **Document.** Every breach is recorded, even if it is not reported: what, when, consequences, measures. Then check what helps in future and adjust the measures above.

The club enters the contact details of the supervisory authority, the data protection officer and the contact people here, the page deliberately contains none.
