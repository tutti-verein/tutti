# Operation with Docker

The [quick start](schnellstart.md) describes the shortest path to a running installation (app and PostgreSQL, proxy and provider already in place). [compose.yaml](../../compose.yaml) is an example with the app, PostgreSQL in the [pgautoupgrade](https://hub.docker.com/r/pgautoupgrade/pgautoupgrade) image (version via `POSTGRES_VERSION`), and Valkey as a cache (without persistence, only in the Compose network). If Valkey fails, the app keeps working with its own memory. What is required and which optional components exist is described in [Architecture and optional components](komponenten.md). The image listens on port `8000` and stores files under `/data`; the database needs its own volume. The Compose file does not publish a port: either add one (`ports: ["8000:8000"]`) or put a reverse proxy in front. If the proxy additionally protects the app with a login, `/s/…` must stay open, otherwise the public setlist links are no longer reachable.

Before the first start:

1. Create `.env` from [.env.example](../../.env.example) and adapt it for operation: addresses and paths. Put secrets (`SECRET_KEY`, `POSTGRES_PASSWORD`, `OIDC_CLIENT_SECRET`, optionally `METRICS_TOKEN`, `IMPORT_VISION_API_KEY`, `SMTP_PASSWORD`, `DATA_ENCRYPTION_KEY`) in a `.env.local` next to it that does not end up in Git.
2. In `compose.yaml`, enter the published image under `image`, that is `<registry>/<owner>/tutti:latest`.
3. Create the `TUTTI_DATA_DIR` directory and make `PUID:PGID` its owner.

```bash
docker compose --env-file .env --env-file .env.local up -d
```

The second file wins for identical names.

Migrations run when the container starts (`MIGRATE_ON_START`). Then sign in as a member of a group from `OIDC_ADMIN_GROUPS` and create the groups (nothing needs to be created at the provider for this). Whoever creates a group becomes the Music librarian of that group and, as app admin, has all permissions anyway; the operator creates further people at the provider, and after their first login the Board or an app admin adds them under *Administration → Members*. The Board sets the logo, colors, font, modules, and an optional decorative font for printing (WOFF2, WOFF, TTF, or OTF up to 2 MB, without an embedding restriction, stored as WOFF2) under *Administration → Group → General*.

## Rotate secrets

The original of each secret lives in the password manager; new values are created there first.

| Secret | New value | Procedure | Check and way back |
|---|---|---|---|
| `SECRET_KEY` | `openssl rand -hex 32` | Move the current value to `SECRET_KEY_PREVIOUS`, the new one to `SECRET_KEY`, restart all instances. Signed-in sessions stay valid and get a cookie with the new key on their next request. After 24 hours (the lifetime of a sign-in), remove `SECRET_KEY_PREVIOUS` again and restart. If native apps use the API, wait 7 days: until then the old key still reads stored answers, afterwards the app reloads the state when it repeats a request | Sign in and load a page. Way back: swap the values back. If the old key has become known, leave `SECRET_KEY_PREVIOUS` empty; then everyone has to sign in again |
| `DATA_ENCRYPTION_KEY` | `python -m tutti.data_crypto new` (in the app container), store the value in the password manager | **Not replaceable without re-encrypting**, or all encrypted data become unreadable: move the current value to `DATA_ENCRYPTION_KEY_PREVIOUS`, the new one to `DATA_ENCRYPTION_KEY`, restart the app, then run `python -m tutti.data_crypto rekey` (encrypts every value with the new key and reports the number; the app may go on running, and a run that was cut off is simply started again). At the end the command checks whether anything still needs the former key. When it reports an error, keep `DATA_ENCRYPTION_KEY_PREVIOUS`, restart every process of the app and run the command again. If the error names tables with values that fit neither key, it has changed nothing: set the key they were made with, or enter these IBANs again or remove them (the file of a fee run in `register_fee_runs` cannot be made again, empty `file_token` there in the database), then run it again. Only after a run without an error remove `DATA_ENCRYPTION_KEY_PREVIOUS` and restart. Never lose the key: database backups are worthless for this data without it. Keep the old one in the password manager for as long as there are backups from before the change | Open an IBAN (master sheet, bank data: "IBAN stored"). Way back: swap the values before re-encrypting; after re-encrypting the old key only counts as `DATA_ENCRYPTION_KEY_PREVIOUS` |
| `POSTGRES_PASSWORD` | Password manager, URL-safe characters only | In the database, run `ALTER USER <POSTGRES_USER> PASSWORD '…'`, then change the value in `.env.local` and restart the app | `/health` responds `ok`. Way back: restore the old password with `ALTER USER` |
| `OIDC_CLIENT_SECRET` | Generate a new one for the client in the IdP. Entra secrets expire: create a new secret before the expiry date | Enter the new value, restart the app, and with Entra delete the old secret afterward | Sign in again. At the IdP the old value usually stops working immediately, so the way back is only through another new secret. With Entra it stays valid until deleted and can be put back |
| `METRICS_TOKEN` | `openssl rand -hex 32` | Change it in the app and in Prometheus at the same time | Prometheus reports the target as `up` |
| `IMPORT_VISION_API_KEY` | At the endpoint's provider | Enter the new key, restart the app, revoke the old one at the provider | An import with an uncertain page gets suggestions again |
| `S3_SECRET_ACCESS_KEY` | At the storage provider, create a second key for the same user | Enter the new `S3_ACCESS_KEY_ID`/`S3_SECRET_ACCESS_KEY` pair, restart all instances and workers, then delete the old key at the provider | Upload and download a part. Way back: as long as the old key is not deleted, enter the old pair again |
| `WALG_S3_SECRET_ACCESS_KEY` | At the storage provider, create a second key for the backup's credential | Enter the new pair `WALG_S3_ACCESS_KEY_ID`/`WALG_S3_SECRET_ACCESS_KEY`, restart `db` and `walg-backup` (`up -d` with [compose.backup.yaml](../../compose.backup.yaml)), then delete the old key | No `archive_command` errors in the log of `db`, `walg-backup` takes a full backup on start. Way back: as long as the old key is not deleted, enter the old pair again |
| `SMTP_PASSWORD` | At the relay's provider, create a new password or a new credential for the same sender | Enter the new value in `.env.local`, restart the app, then revoke the old credential at the provider | Send a test email under *Administration → General* or with `docker compose exec tutti python -m tutti.mail test <adresse>`. Way back: as long as the old credential is not revoked, enter the old value again |

## MCP server

For AI assistants there is an optional separate container in the same image (`docker compose --profile mcp up -d`, role `sh scripts/start.sh mcp`). It listens on port `8000` (`/mcp`, `/.well-known/oauth-protected-resource/mcp`, and `/health`), belongs behind a reverse proxy with TLS, and runs neither migrations nor the import worker. Members sign in at the provider, and the server verifies their access tokens (`MCP_OIDC_AUDIENCE`). It has no secret of its own. Setup, permissions, and limits are described in [MCP server](mcp.md). `/health` checks the database and is suitable for monitoring.

## Multiple instances

For operation on your own server, one instance as above is enough; nothing in this section is needed for that. Behind a load balancer, several instances of the same image run if nothing is tied to a single one:

- **Files:** `STORAGE_BACKEND=s3` with bucket and credentials. The keys in the bucket are the same paths as under `DATA_DIR` (`<gruppe>/<notensatz>/<datei>.pdf`, `<gruppe>/imports/…`, `users/…`, `accounts/…`), so a migration is a copy of the directory tree, for example with `rclone copy <TUTTI_DATA_DIR> <ziel>:<bucket>/<präfix>` without the folders `.staging`, `.s3-cache`, and `cache`. Delivery still goes through the app's checked routes; the bucket stays private. Each instance keeps its own `DATA_DIR` for the staging area, read cache, assembled folders, and parts with metadata. The nightly reconciliation cleans up the staging area and read cache and also deletes folders and parts under `<gruppe>/cache/` that nobody has loaded for three days, as well as the copies of deleted groups and of groups without a new build (deleting a prefix in the bucket does not reach the local disks).
- **Migrations:** `MIGRATE_ON_START=false` for the app, and before every rollout run `docker compose --profile scale run --rm migrate` once. An instance whose code brings newer migrations than the database has reports `503` under `/health/ready` and receives no traffic. If the database is newer than the code instead (old instances during the rollout), they stay ready and keep serving until the new ones take over. This requires every migration to be backward compatible (expand/contract). Two migrations never run at the same time, the second one waits for the first. If a migration waits longer than 15 seconds for a table that a running query holds (such as a `pg_dump`), it stops with `lock timeout` without changing anything, so that not everybody else waits behind it. Simply start it again.
- **Import:** `IMPORT_WORKER=false` for the app and the `worker` service (`docker compose --profile scale up -d --scale tutti=3 --scale worker=2`). The queue lives in Postgres and distributes jobs to any number of workers without two taking the same one. The worker needs the same storage as the app (bucket or the same `DATA_DIR`).
- **Folder export (#408):** Large "My folder" downloads (parts together over 30 MB, not yet in the cache) are built by the same worker: a thread of the app process with `IMPORT_WORKER=true`, in the `worker` service another thread next to the `IMPORT_WORKER_THREADS` import threads. The jobs live in `folder_exports` (Postgres, `SKIP LOCKED`), and the worker reports in every minute, even while it saves or uploads a large file. A job without a sign of life for 5 minutes goes back into the queue, at most 3 attempts. Up to 500 MB per export, at most three open jobs per member. The file ends up in the cache `<gruppe>/cache/folders|forscore/`; with `STORAGE_BACKEND=s3` the worker additionally stores it under the same key in the bucket so that every instance can serve it. The nightly reconciliation deletes finished and failed jobs after three days and, with S3, also the copy in the bucket as soon as no job points to it anymore. If a setlist or a user is deleted, their jobs stay until then so that their copies in the bucket are cleaned up as well. Without a worker (`IMPORT_WORKER=false` and no `worker` service), large downloads stay in the queue.
- **Sessions:** They are stored signed in the cookie, every instance can answer every request, and sticky sessions are not needed. All instances need the same `SECRET_KEY`.
- **Valkey:** `VALKEY_URL`, in the Compose file the `valkey` service (`valkey://valkey:6379/0`, default). Then rate limits apply across all instances together, and discovery and keys of the IdP (with timestamp, kept for 24 hours), userinfo responses of the API, and members' permissions are fetched only once. Without Valkey, each instance counts and stores for itself. If Valkey fails, the app keeps working with its own memory and tries again after 10 seconds; nothing important lives in Valkey, and it runs without persistence. The import queue stays in Postgres. Valkey is one of the trusted services: only in the internal network, without a published port, preferably with a password. Cached values additionally carry a signature derived from `SECRET_KEY`, and an entry without a matching signature counts as missing; the rate-limit counters are not signed.
- **Caches** only speed things up. An instance without a cache asks the IdP or the database and arrives at the same result. Cached permissions depend on a version number of the group, which the database increments itself on every change to roles and assignments; a revoked permission therefore takes effect immediately on all instances.

In Kubernetes, the Helm chart under `deploy/helm/tutti` implements these points: migration as a job before every upgrade, the worker as a deployment of its own (optionally with KEDA, by the length of the queue), the MCP server if wanted, readiness through `/health/ready`, and rolling updates. Setup and a test in a local cluster with kind are described in [deploy/helm/README.md](../../deploy/helm/README.md). For a club, Compose stays the simpler way.

## Outage of the sign-in service

What keeps working without the IdP:

- Existing browser sessions do not need the IdP and run until they expire (24 hours).
- API tokens with known signing keys stay valid until they expire; the last known keys remain in use.

What does not work:

- New sign-ins: `/auth/login` and `/auth/callback` show "Der Anmeldedienst ist gerade nicht erreichbar" with status `503` and `Retry-After: 60`.
- An API token that needs the IdP right now (no keys known yet, groups only via userinfo) gets `503` with `Retry-After: 30` instead of `401`. The user's admin flag stays unchanged.

Every call to the IdP has a timeout of 5 seconds. After a failure (unreachable, timeout, 5xx, 408, 429, or an unusable response), the API does not ask it for 10 seconds. Discovery is re-read once a day, the keys hourly (for an unknown `kid` at most once per minute). With Valkey, all instances share both, including the timestamp, and keep them for 24 hours: the load on the IdP does not grow with the number of instances, and an instance that starts during an outage finds the last keys. With several instances, Valkey is therefore recommended. During an outage, the last keys remain valid for up to 24 hours after they were fetched, after which the API answers with 503. This also applies to a key that the IdP has meanwhile withdrawn; the expiry (`exp`), issuer, and audience of each token are still checked. Whoever withdraws a key because of a leak then restarts Tutti and clears the `tutti:oidc:*` entries in Valkey. `tutti_idp_calls_total` counts the calls ([Metrics](metriken-und-logs.md)).

The load balancer checks `/health/ready` (database reachable, schema matches) and restarts containers whose `/health/live` does not respond. `/health` remains for existing checks and queries only the database.

## Outage of the database

Without a database, Tutti does not work, but a short outage (restart, switching to a replica) should be as unnoticeable as
possible:

- Every connection has a timeout of 5 seconds when connecting, TCP keepalive for idle connections (after 30
  seconds of idleness, then every 10 seconds, and after 3 missing responses it counts as dead), and on Linux a timeout
  of 30 seconds for unacknowledged data (`tcp_user_timeout`). A query to a server that has
  disappeared without logging off thus hangs for about half a minute instead of up to a quarter of an hour. Before every use, the
  pool checks the connection and replaces a dead one. Your own values in `DATABASE_URL` (for example `?connect_timeout=10`) take
  precedence.
- When starting, Tutti waits up to a minute for the database and logs the reason every few seconds. After that
  the start ends with the error of the connection, also with a wrong password.
- If a request fails because the connection is gone, the server is shutting down, or the database is read-only
  (a former primary that comes back as a replica), Tutti responds with `503` and `Retry-After: 5` instead of
  `500`: in the browser the error page "Die Datenbank ist gerade nicht erreichbar", in the API the same message as
  `detail` (see [API errors](api/README.md#errors)).
- Read requests (`GET`, `HEAD`) are retried once by Tutti in this case after about one second with a new
  connection. A switchover that completes faster goes unnoticed by the user. Tutti never retries write requests itself:
  only the client knows whether the change was still saved before the failure. Also not
  retried are the return from the sign-in service (`/auth/callback`, its code is valid only once) and the
  health checks.
- Until the database is back, `/health/ready` reports `503`, and the load balancer then sends no more requests.
  `/health` also responds with `503` and JSON. `/health/live` stays green; the outage does not restart any instance.

## Calendar subscription

Members subscribe to their tasks, shifts, event days and committee meetings in their calendar through a secret link `<BASE_URL>/calendar/<token>.ics` (see [Features](funktionen.md)). For operation:

- **Token in the reverse proxy's access log.** The app never writes the token to logs or metrics, uvicorn's access log shows the path as `/calendar/***.ics`. The reverse proxy's access log (Caddy, Traefik, nginx), however, holds the full path with the token. Whoever can read that log can fetch the feed. Limit how long the log is kept and mask or exclude the path `/calendar/` in the proxy log.
- **Reachable from the internet.** Google Calendar fetches the link from its servers. The instance must therefore be reachable from the internet, and no login in front of the proxy (forward auth or similar) may block the path `/calendar/`. The path needs no sign-in, the token is the credential.
- **Fetch limit.** The feed is limited to 120 fetches per hour per link (`RATE_LIMITS`, name `calendar`), failed attempts per address count as well.
- **Only permissions from roles.** The subscription counts only the roles the member has in the group. App admins may therefore see less there than on the pages: the link goes on working without a new login, so it would not notice an admin right withdrawn at the provider (#1046).
- **Revocation.** A member replaces or deletes their link under *For me → Calendar subscription*. A token that ended up in a log becomes invalid that way.
- **Switch off.** `CALENDAR_FEEDS_ENABLED=false` hides the menu entry and the page, feed and API answer `404`. The saved links stay and work again once the variable is switched on.

## Link preview

Every page carries Open Graph and Twitter tags and `<meta name="description">` in its `<head>` (#589). They are the same on all pages and never contain page content: the title and `og:site_name` come from `INSTANCE_NAME`, the description is a fixed, translated text, the image is the app icon (`icon-512.png`) in the color of `ACCENT`, and `og:url` is the address of the page without a query string. All addresses are built from `BASE_URL`, which must therefore be the public `https://` address.

- The preview crawlers (WhatsApp, Telegram, Signal, Slack) fetch links without signing in. The image under `/static/icons/` must be reachable for them: no bot protection, no firewall rule and no login of the proxy in front.
- Anonymous calls of protected pages get an interim page (status `200`, `Cache-Control: no-store`) with the same generic tags. It forwards browsers to the sign-in at the provider at once by a script (`login-redirect.js`; with the previous `next` target, a "Sign in" link as fallback without JavaScript). There is deliberately no `<meta http-equiv="refresh">` a crawler could follow to the page of the provider (Telegram showed no preview that way, #589), and no crawler runs the script. This applies to every call, there is no browser detection, and the page shows nothing of the target except its path in `og:url`. htmx calls, forms and the API behave as before.
- Messengers cache previews. After changing the name, color or image, use a new link (for example with `?v=2`) or, on Telegram, the bot `@WebpageBot`, which reloads the preview.
- If Telegram still shows no preview: look in the access log of the proxy for the user agent `TelegramBot (like TwitterBot)`. If the request is missing, bot protection or a sign-in of the proxy (Cloudflare, forward auth) blocks the crawler, or Telegram keeps a stored, even empty, preview for exactly this address (new link or `@WebpageBot`). If it arrives, check with `curl -A "TelegramBot (like TwitterBot)" <address>` that the answer has status `200` and contains the `og:` tags.

## Caching and deploys

After an update browsers pick up new stylesheets and scripts at once (#679). Every file under `/static` appears in the pages with the hash of its content (`/static/css/layout.css?v=3f9a…`); it is computed automatically and changes with the file. Requests with the matching hash get `Cache-Control: public, max-age=31536000, immutable`, requests without a hash or with an old one get `no-cache` (the browser asks with the `ETag`, a `304` costs next to nothing). HTML pages, htmx fragments included, and the generated answers `/theme/*.css` and `/manifest/*.webmanifest` answer `no-cache`, unless a route sets something stricter (`no-store`, `private`) itself.

- **Reverse proxy and CDN.** They must not overwrite the `Cache-Control` of the app and must not cache HTML beyond `no-cache`, otherwise they serve old HTML with old addresses after a deploy. Static files with `?v=` may be kept for a year, the query must be part of the cache key (Traefik and the usual CDNs do this by default).
- **Files inside files.** Fonts in `fonts.css` and Bootstrap Icons are not rewritten: their addresses have no `?v=`, so the browser checks them with a `304` on every use. An old file is never shown, and vendor files need no upkeep.
- The native apps only use the API and are not affected.

## Demo installation

A demo is used for the review of the native app by Apple and Google and for trying things out, also during development. With `DEMO_MODE=true`:

- **Sign-in without an IdP:** `/auth/login` leads to `/demo`. There you choose one of five demo users (Board, Music librarian, Inventory manager, Member, and a new member without an instrument that shows the onboarding), who are members of all demo groups. None of them is an app admin. The native app reads the users via `GET /api/v1/demo/users` and obtains a token with `POST /api/v1/demo/token` (see [API](api/README.md)). `/api/v1/server` then names the feature `demo`. Signing out leads back to `/demo`.
- **Groups and language:** The demo data contains the German groups Stadtkapelle Beispielstadt and Brassband Musterhausen and the English group Exampleton Community Band (#576), whose content (pieces, inventory, projects, loan terms) is in English. The interface language is chosen as usual by the user menu and the browser; the demo does not need `DEFAULT_LANGUAGE`.
- **Daily reset:** In the hour `DEMO_RESET_HOUR`, the app deletes the `public` schema with all tables, the stored files of all groups, users, and accounts, rebuilds the database with the migrations, and re-creates the demo data (`make seed`) and the demo users. On the first start of an empty database it creates the demo data immediately. Multiple instances reset only once (advisory lock in Postgres, day of the last reset as a comment on the schema). The database user must own the `public` schema, as for the migrations.
- **Limits:** Uploads at most `DEMO_MAX_UPLOAD_MB`, per account `DEMO_STORAGE_MB` of storage, 200 import pages per month, no image fallback, and no further groups, even without `QUOTAS_ENABLED`. The rate limits apply as usual; signing in as a demo user counts toward the `login` limit.
- **What stays the same:** `OIDC_ISSUER`, `OIDC_CLIENT_ID`, and `OIDC_CLIENT_SECRET` must be set, but the app does not query the IdP in the demo. For the native app, `OIDC_API_AUDIENCE` is needed as usual; without it, the API answers with 404. The API still accepts tokens from the IdP.

The demo tokens are signed with a key derived from `SECRET_KEY` (HS256, issuer `<BASE_URL>/demo`, valid for 12 hours). Without `DEMO_MODE`, the API always rejects them. A demo runs with its own database, its own `DATA_DIR`, and its own `SECRET_KEY`, never next to real data.

## Image and releases

Each release appears on GitHub as one commit with the tag `YYYY.MM.N`. From it, [.github/workflows/release.yaml](../../.github/workflows/release.yaml) builds the image for `linux/amd64` and `linux/arm64` and publishes it as `ghcr.io/tutti-verein/tutti:YYYY.MM.N` and `:latest`, plus a GitHub release with the changes. [.github/workflows/close-prs.yaml](../../.github/workflows/close-prs.yaml) closes pull requests on GitHub with a note on how contributions get into the project.

Before the build, the workflow writes the file `src/tutti/build_info.json` (version, commit, timestamp, changes since the last release, not in Git). The image contains it, and the sidebar shows the version from it and "What's new" shows the changes, without network access. Without the file (local start), it says "Development build". "What's new" and Administration → General group the changes by category like the release notes (Breaking changes, Security, Features, Enhancements, Bug fixes, Documentation, Tests, Other; empty ones are left out, #682). Each category carries an icon in the release notes and in the app (🚨, 🔒, 🚀, 🌟, 🐛, 📚, 🧪, 🔧; #747); headings with and without the icon are recognised. `scripts/release_notes.sh` assigns them from the PR labels and stores a `category` key per change in the file; the public image derives it from the headings of the GitHub release. Without it (older builds, label lookup failed) a flat list is shown.

Next to the version, the sidebar shows the development stage from `RELEASE_STAGE` in `src/tutti/build_info.py` (currently "Beta"). The same value is set by `release.yaml` as a note above the changes of each GitHub release. If it is empty, both notes are omitted.

## Data protection of the member records

Measures, templates for the data protection officer, requirements on the host and the reporting route for data breaches are in [Data protection for operators](datenschutz.md).

The card index holds personal data that must not stay forever. Under "Datenschutz" in the administration of the member records the club sets the retention period (default 24 months after leaving; after death adjustable or empty so the deceased stay for the chronicle). When it is over, the start page of the module says so and the data are erased with one click: contacts, bank data, dates of birth, address, notes, photo and custom fields are gone, also from the history of the person. Name, number, honours and periods stay as a chronicle if the setting says so. Erasing is final; the content of a backup stays untouched until that backup expires. Fee bookings stay in the accounting (its own periods apply there).

## Backup and updates

What is backed up, how to restore, and how Tutti, Postgres, and the other services are updated is described under [Backup and updates](sicherung-und-updates.md).

Permanently deleting an account (app admin, `/admin/accounts/<id>`, only in the "pending deletion" state) is irreversible: it removes all groups of the account with their data, the account's catalog pieces, and the files in the file storage. Users remain, since they are global. With S3, the instance only cleans up its own local cache of the folders. The read caches of other instances expire on their own; their folder caches remain for now and can be safely deleted there (`DATA_DIR/<Gruppen-ID>/cache`). The log only says `Account <id> deleted with N group(s)`, without names. Backups keep the data until their retention expires (see [Procedure and retention](sicherung-und-updates.md#procedure-and-retention)). There is no automatic deletion after a deadline yet.

Personal data of third parties in the Organization module: Contacts (#449) and the Helper directory (#542) store name, phone, email, note, circle, and assignment of people without an account, plus per project the request with response, who asked and when, confirmed shifts, wishes, and a note. Only someone with `organisation.helfer` may read and change this. The history of a request contains only the response, requesters, date, and shifts, no names and notes. If someone deletes a person, Tutti removes them from all requests including note and wishes; response and shifts remain anonymous for the figures of old projects. People who have neither been asked nor been in a shift plan or a bring list for longer than the group's period (directory settings, default three years, at most 20) are suggested for deletion by the directory; Tutti never deletes them itself. If a project is deleted, its requests go with it. Database backups contain the data, and so does the account export (Organization module, see [Table export](export.md)).

Resetting the entire installation (#531, app admin, `/admin/reset`) is likewise irreversible. It only works on the website with a sign-in in the browser, never through the API, the apps, or the MCP server: there is no route for it under `/api/v1` and no MCP tool, and a request with a bearer token gets 404 (basic auth of an upstream proxy does not interfere). Beforehand, the page offers the export of every account, which can be imported again under `/admin/accounts/import`. It does not replace a database backup as described under [Backup and updates](sicherung-und-updates.md). "Content only" deletes rows in foreign-key order, including tables of later versions, and leaves users, instruments, reference catalog, and quota profiles in place. "Everything" deletes the `public` schema and rebuilds it with the migrations like the nightly reset of the demo, both in one transaction. If a migration fails, the old database stays in place with all its data, the files are deleted only afterward, and the log reports `Factory reset failed (everything)` with the error. Way back: fix the error (usually missing permissions on the `public` schema or an extension) and run `scripts/start.sh migrate` (or `alembic upgrade head`) to verify that the schema is complete; then repeat the reset. For this, as for the migrations, the database user needs the `public` schema (which the database owner has). With multiple instances, the deletion waits until open transactions of the others have ended. Browser sessions are signed cookies: "Content only" sets `sessions_valid_from` for all users, and older sign-ins then count as signed out (a sign-in in the same second as the reset stays valid, since the sign-in time has whole seconds), while "Everything" removes the users themselves. Bearer tokens of the provider, with which apps and the MCP server sign in, stay valid until they expire. Afterward they only give access to what is still there after the reset; with "Everything", the first request creates the user anew like a first sign-in. The application log records start and end with variant, user ID, and subject (`Factory reset started (content) by user <id>, subject <sub>`), without names and email. With S3, the same applies to the folder caches of other instances as when deleting an account.

## Retention of the accounting

Bookings and receipts have to be kept for ten years, counted from the end of the calendar year in which the fiscal year ends (#695). While an account has such books, Tutti refuses to delete the account and both variants of the reset. The app admin lifts the lock against deletion on the page of the account (`/admin/accounts/<id>`, section "Retention") by typing the account name, for example because the club has exported its books and keeps them elsewhere. This is recorded in the audit log of the books and can be taken back as long as nothing is deleted.

Triggers in the database protect locked bookings, their receipts and the audit log, also against SQL by hand (`The books are locked: …`). Deleting an account, the reset and deleting an expired fiscal year set `tutti.retention_lifted` in their transaction for this; it is never set otherwise. A superuser of the database can get around triggers. Tutti does not prevent that, but on locked bookings it shows: every night the maintenance run checks the chain of checksums and the locked bookings. A difference appears as `ERROR` with the ID of the account in the log and in red on the start page of the accounting. Then compare the state with a backup from before. After restoring a backup the check is fine again, because bookings and audit log are backed up together. The files of the receipts are in the file store and belong to the same backup.
