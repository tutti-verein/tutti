# Configuration

All values come from the environment, see [.env.example](../../.env.example). The table lists the variables of the example Compose file. The Compose file derives `DATABASE_URL` for the container from them; `DATA_DIR` is `/data` in the image. `DATABASE_URL` may also be a plain URI `postgresql://…` or `postgres://…` (for example from the secret of CloudNativePG); the app then adds the psycopg driver.

| Variable | Meaning |
|---|---|
| `BASE_URL` | Public address of the app. With `https://`, cookies are set as `Secure`. It appears in the QR codes of the labels and must therefore be the address under which the app is permanently reachable |
| `APP_STORE_URL` | Store page of the native app in the App Store, shown on `/app` and the profile page. Empty (default) omits the link |
| `PLAY_STORE_URL` | Store page of the native app on Google Play, like `APP_STORE_URL`. Empty (default) omits the link |
| `SECRET_KEY` | Signs the sessions, generate with `openssl rand -hex 32` |
| `SECRET_KEY_PREVIOUS` | Only during a key change: the previous `SECRET_KEY`. Sessions made with it stay valid and are re-signed with the new key, see [Rotate secrets](betrieb.md#rotate-secrets) |
| `DATA_ENCRYPTION_KEY` | Key for all sensitive data Tutti stores encrypted (today the IBANs of the members, #719, those of the money accounts in the accounting, #692, those in bank statements and bank rules, #696, those for expense claims, #699, and that of the club with the direct debit files of the fee runs, #720; one key for every module), created with `python -m tutti.data_crypto new` or beforehand without a container with `openssl rand -base64 32 \| tr '+/' '-_'` (not `openssl rand -hex 32`, which is no valid key, see [Data protection](datenschutz.md#create-the-key-data_encryption_key-before-the-first-start)). Tutti runs without it, but the encrypted data (such as the bank data) are locked. **Secret; if the key is lost the encrypted data cannot be read.** For a change see [Rotate secrets](betrieb.md#rotate-secrets) |
| `DATA_ENCRYPTION_KEY_PREVIOUS` | Only during a key change: the previous `DATA_ENCRYPTION_KEY`, until `data_crypto rekey` has encrypted all data again |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Database. The password ends up in a URL, so use only URL-safe characters |
| `POSTGRES_VERSION` | Tag of `pgautoupgrade/pgautoupgrade`, default `19-alpine`. A higher major version upgrades the database on start, see [Updating Postgres](sicherung-und-updates.md#postgres) |
| `TUTTI_DB_DIR` | Host path of the database |
| `TUTTI_DATA_DIR` | Host path of the PDFs, logos, imports, and exports |
| `PUID`, `PGID` | User of the app container, must be able to write to `TUTTI_DATA_DIR` |
| `OIDC_PROVIDER` | Sign-in provider: `pocketid` (default), `authentik`, `authelia`, `entra`, or `generic` for any other OIDC provider. Sets the defaults of `OIDC_SCOPES` and `OIDC_GROUPS_CLAIM` and checks issuer and API settings on start; an error aborts the start. See [Setting up sign-in](anmeldung.md) |
| `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` | OIDC client. With Entra, the issuer must be `https://login.microsoftonline.com/<tenant-id>/v2.0`. `common`, `organizations`, `consumers`, `{tenantid}`, without `v2.0`, or with `http` are rejected on start, otherwise accounts of any tenant would get in. With Authentik, it is the application's issuer `https://<host>/application/o/<slug>/` with a trailing slash, otherwise the start aborts. With Authelia, the root of the address, e.g. `https://auth.example.org` |
| `OIDC_SCOPES` | Sign-in scopes, separated by spaces. If empty, the default applies: with `entra` and `authentik` `openid profile email`, otherwise additionally `groups` |
| `OIDC_GROUPS_CLAIM` | Claim with groups or roles. If empty, the default applies: with `entra` `roles` (app roles), otherwise `groups` |
| `OIDC_REQUIRED_GROUPS` | Comma-separated names from the groups claim. Anyone who is in none of them is rejected (`403`, no user is created, `401` in the API). The next sign-in asks again with `prompt=login` so that a different account can be chosen. `OIDC_ADMIN_GROUPS` always count. Empty admits everyone the provider lets through |
| `OIDC_ADMIN_GROUPS` | Comma-separated names of the OIDC groups whose members are app admins. Exact match; without an entry there are no app admins |
| `OIDC_EMAIL_FROM_USERNAME` | `false` (default). `true` takes the email address from `preferred_username`, otherwise from `upn`, when the `email` claim is missing and the value looks like an address (never Entra guest accounts with `#EXT#`). Only right when the sign-in name is the real mail address, so with Entra ID when the UPN equals the address of the mailbox, **and** users cannot change their sign-in name at the provider themselves (with Entra ID the administrator assigns the UPN). The address taken over is also used to find a user by address (for example as new owner of a group) and appears in the API. A sign-in name users can edit would let them impersonate someone else. Otherwise emails and the Gravatar lookup also go to a wrong address. An existing `email` claim always takes precedence. The profile shows each member their address and which claim it came from, see [Microsoft Entra ID](anmeldung.md#microsoft-entra-id) |
| `OIDC_API_AUDIENCE` | Expected `aud` of the access tokens for the API (see [Signing in to the API](api-anmelden.md)). Empty disables the API, and its routes then respond with 404 |
| `OIDC_API_SCOPES` | Scopes the native app requests, published under `/api/v1/server`. Empty takes `OIDC_SCOPES`. With Entra with API required: a scope of your own API, e.g. `api://<client-id>/access_as_user` |
| `OIDC_API_ISSUER` | Issuer of the native app's access tokens, if it differs from `OIDC_ISSUER` (Authentik: a separate provider and therefore a separate issuer `https://<host>/application/o/<slug-of-the-app>/`). Empty takes `OIDC_ISSUER`. `/api/v1/server` publishes this issuer and its discovery URL, and the API checks `iss` against it. With Entra and Authentik, the start checks it like `OIDC_ISSUER` |
| `OIDC_API_CLIENT_ID` | Client ID of the native app at the IdP, published under `/api/v1/server`. Empty takes `OIDC_API_AUDIENCE` (the same with PocketID) |
| `INSTANCE_NAME` | Name of the installation in the app's server list, default `Tutti` |
| `DEFAULT_LANGUAGE` | Language of the interface and the API texts when neither the language choice in the user menu nor the browser (`Accept-Language`) names a supported language: `de` (default) or `en`. Set `en` for an English instance (such as a demo) |
| `OIDC_FETCH_PICTURE` | `true` (default) fetches the profile picture on every login (claim `picture`, only from the host of `OIDC_ISSUER`, at most 1 MB, PNG, JPEG, or WebP) and serves it itself. `false` leaves it at the initials and deletes stored pictures on the next login, provided `GRAVATAR_FALLBACK` is off |
| `OIDC_GRAPH_PHOTO` | `true` (default), only effective with `OIDC_PROVIDER=entra` and `OIDC_FETCH_PICTURE=true`. Additionally requests the scope `User.Read` on the web login and fetches the member's photo from Microsoft Graph with the access token of the login (only `https://graph.microsoft.com/v1.0/me/photo/$value`). Before updating, add `User.Read` to the app registration and grant admin consent: without it the user sees a consent page, and if user consent is blocked the login fails. `false` for tenants that do not want to grant `User.Read`. An `OIDC_SCOPES` you set yourself takes precedence. See [Profile pictures](profilbilder.md#photo-from-microsoft-entra-id) |
| `PROFILE_PICTURE_UPLOAD` | `true` (default). Members can upload their own profile picture on "My profile" and over the API (at most 1 MB, PNG, JPEG or WebP, shrunk to at most 256 px). It takes precedence over the picture of the identity provider and Gravatar. `false` hides the controls and makes uploading answer 404; pictures already uploaded stay visible and can still be removed. See [Profile pictures](profilbilder.md#uploading-your-own-picture) |
| `GRAVATAR_FALLBACK` | `false` (default). `true` fetches the picture from Gravatar when the provider supplies none (such as Microsoft Entra ID) or the `picture` claim points to another host or `OIDC_FETCH_PICTURE=false`, with the same checks, see [Profile pictures from Gravatar](profilbilder.md#profile-pictures-from-gravatar) |
| `CALENDAR_FEEDS_ENABLED` | `true` (default). `false` hides *My profile → Calendar subscription* and its page, the feed route `/calendar/<token>.ics` and the API `/api/v1/me/calendar` answer `404`. Saved links are kept and work again once the variable is switched on. See [Calendar subscription](betrieb.md#calendar-subscription) |
| `IMPORT_WORKER` | `true` (default) processes the import assistant's jobs and the large "My folder" downloads (#408) on one thread each of the app process. The reminders of meetings, the mails about expense claims and donations and the sync of the memberships with the card index run there too. `false` turns **all** of this off and is only right when the `worker` service runs (see [Multiple instances](betrieb.md#multiple-instances)). The log says so at the start. If you do not need the import, switch the "Import" module off in the group and leave the variable at `true` |
| `IMPORT_WORKER_THREADS` | Jobs a process handles simultaneously, default `1` |
| `STORAGE_BACKEND` | `local` (default): files under `DATA_DIR`. `s3`: files in an S3-compatible bucket shared by all instances. `DATA_DIR` then holds only the instance's staging area and caches |
| `S3_BUCKET`, `S3_PREFIX` | Bucket and optional key prefix (e.g. `tutti`), only with `STORAGE_BACKEND=s3` |
| `S3_ENDPOINT_URL`, `S3_REGION` | Address of a self-operated storage (MinIO, Garage) and region. Empty uses AWS or its default |
| `S3_PATH_STYLE` | `true` (default): addresses of the form `<endpoint>/<bucket>`, as most self-hosted stores need them. `false` leaves the form to the S3 client (AWS) |
| `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` | Credentials for the bucket, the key **only** in `.env.local` or as a secret. If both are empty, the usual AWS sources are used (`AWS_*`, role of the machine) |
| `VALKEY_URL` | Valkey as a cache, in the example Compose file without a value its `valkey` service (`valkey://valkey:6379/0`). Shares rate limits and caches (IdP keys, API userinfo, permissions). Without Valkey (empty outside Compose, or as long as Valkey does not respond), everything stays in the process's memory. To turn it off in Compose: remove the `valkey` service and the `VALKEY_URL` line |
| `VALKEY_PASSWORD` | Valkey password, **only** in `.env.local` or as a secret. Empty for a Valkey without a password in the internal network |
| `VALKEY_PREFIX` | Prefix of all keys, default `tutti:`. Separates several installations on one Valkey |
| `RATE_LIMITS_ENABLED` | `true` (default): sign-in (100 per 5 minutes and address, generous because a whole band shares one address behind a router), uploads (300 per hour and user), the input helper (600 per minute and user), resolving short links (120 per minute and user), drawing labels, the inventory export, and loan and issue slips (30 per minute and user each, also in the browser), forScore setlists with PDFs (10 per minute and user, also in the browser), PDFs of the committee's agenda and minutes (30 per minute and user, also in the browser), sending to the committee by email (10 per hour and user, also in the browser), reports of damage and loss under "My equipment" (10 per day and user, also in the browser; plus at most 3 open reports per item and member and 10 photos from reports per item, independent of this switch), checking the locked books (10 per 10 minutes and user, also in the browser), the calendar feed (120 per hour and link, plus failed attempts per address), renewing the sign-in of AI assistants with Entra ID (300 per 5 minutes and address), and the API (1200 per minute and user) are limited; beyond that, the app responds with `429`. Other downloads in the browser are never limited, and downloads through the API count toward the `api` limit. Per-address limits need the client's real address, see `FORWARDED_ALLOW_IPS` |
| `RATE_LIMITS` | Changes individual limits, e.g. `login=10/60,api=600/60` (requests per seconds). Names: `login`, `upload`, `suggest`, `links`, `labels`, `export`, `slips`, `toc`, `timeline`, `shifts`, `forscore`, `reports`, `committee_pdf`, `committee_mail`, `calendar`, `books_check`, `mcp_token`, `api` |
| `MIGRATE_ON_START` | `true` (default) brings the database up to date when the container starts. If several containers start at once, one of them migrates and the others wait. With multiple instances still `false` and the `migrate` service once |
| `IMPORT_POLL_SECONDS` | Wait time of the worker (import and folder export) when the queue is empty, in seconds, default `2` |
| `IMPORT_STOP_TIMEOUT_SECONDS` | The number of seconds a worker that is being stopped (restart, update, scale-down) lets running imports and folder exports finish. It then accepts no new jobs. Default `25`, below the container's deadline (Compose `stop_grace_period` 30 s in the example Compose file, Kubernetes `terminationGracePeriodSeconds` default 30 s). If you expect long imports, raise both together. In the app process (`IMPORT_WORKER=true`), the deadline only starts once open requests have been answered. An import that does not finish in time restarts after 5 minutes without progress and counts as an attempt (at most 3) |
| `IMPORT_MAX_RUNNING_PER_GROUP` | Maximum number of simultaneously running imports of a group across all workers, default `0` (no limit). Independently of this, the queue serves the groups in turn, so a large import of one group holds the others up for at most one job |
| `IMPORT_RETENTION_DAYS` | Days after the end after which the nightly maintenance deletes finished (`done`) or failed import jobs including the uploaded PDF that nobody confirmed, default `30`, `0` means never. Confirmed imports disappear at confirmation, and waiting and running jobs are left untouched. Deletion works as by hand, and the storage quota follows. Runs only with `QUOTA_RECONCILE` |
| `IMPORT_VISION_ENDPOINT`, `IMPORT_VISION_MODEL` | Optional image fallback: base address of an OpenAI-compatible chat endpoint (e.g. `https://host/v1`) and model name. Both empty (default) means off |
| `IMPORT_VISION_API_KEY` | Key for the endpoint, **only** in `.env.local` or as a secret, never in the `.env` |
| `IMPORT_VISION_TIMEOUT_SECONDS` | Wait time per request, default `30`. After that the page stays "uncertain" |
| `ACCENT` | Default accent color: `petrol` (default), `red`, `orange`, `yellow`, `blue`, or `purple` |
| `MAX_UPLOAD_MB` | Size limit for a PDF upload and for every file attached to an inventory item, default `100`. The import of an account by an app admin may have 4 GB |
| `QUOTAS_ENABLED` | `false` (default): the counters run, limits do not apply. `true`: the quota profiles (app admin under `/admin/quotas`) apply. From 80 % the interface warns, and at 100 % the server rejects new uploads, imports, additions of members, and groups. Reading, deleting, and export always work |
| `DEMO_MODE` | `false` (default). `true` turns the installation into a public demo, see [Demo installation](betrieb.md#demo-installation). **Never** with an installation holding real data: the entire database is deleted every night |
| `DEMO_RESET_HOUR` | Hour (0–23, time zone `TZ`) at which the demo is reset, default `3` |
| `DEMO_MAX_UPLOAD_MB` | Largest file in the demo, default `5`. Applies instead of `MAX_UPLOAD_MB` if smaller |
| `DEMO_STORAGE_MB` | Storage of an account in the demo, default `100`, even without `QUOTAS_ENABLED` |
| `QUOTA_RECONCILE` | `true` (default) reconciles the counters against files and tables on start and every night after 4 a.m. (time zone `TZ`) and writes the statistics' daily values. The modules' nightly maintenance (e.g. `IMPORT_RETENTION_DAYS`) runs before it; with `false` it is skipped. Turn off only for testing |
| `METRICS_ENABLED` | `false` (default): `/metrics` responds `404`. `true` serves metrics in Prometheus format |
| `METRICS_TOKEN` | Optional, only in `.env.local` or as a secret: requires `Authorization: Bearer <token>` for `/metrics` |
| `FORWARDED_ALLOW_IPS` | Addresses of the reverse proxies whose `X-Forwarded-For` and `X-Forwarded-Proto` are trusted, default `*` (any). With `*`, make the port reachable only through the proxy. The proxy must replace `X-Forwarded-For` rather than append, otherwise a client can claim a foreign address and bypass the per-address limits |
| `LOG_FORMAT` | `text` (default) or `json` (one JSON object per line with request ID) |
| `ACCESS_LOG_CLIENT_IPS` | `true` (default). `false` writes `-` instead of the caller's address in the access log, for example for a demo without personal data. The rate limits still count per address; the address then exists only for the duration of the time window as a counter in the process's memory or in Valkey (without persistence) and in no log. |
| `TZ` | Time zone of the container, e.g. `Europe/Berlin`. It determines which day is "today" (discarding, issuing, due dates, statistics days, quota month, last day of shared setlists) and in which time the pages show times. Without `TZ`, UTC applies |
| `SMTP_HOST` | Address of the SMTP relay for sending email, see [Email delivery](#email-delivery). Empty (default) turns sending off |
| `SMTP_PORT` | Port of the relay. `0` (default) takes the usual port of the connection: 587 with `starttls`, 465 with `ssl`, 25 with `none` |
| `SMTP_SECURITY` | Type of connection: `starttls` (default), `ssl` (encrypted from the start), or `none` (unencrypted, only in a trusted network). With `none` and `SMTP_USER`, the password also travels over the network unencrypted, and the "General" page then warns |
| `SMTP_USER`, `SMTP_PASSWORD` | Sign-in at the relay, the password **only** in `.env.local` or as a secret. Both empty sends without authentication, only one of the two aborts the start |
| `SMTP_FROM_ADDRESS` | Sender address, required as soon as `SMTP_HOST` is set (otherwise the start aborts) |
| `SMTP_FROM_NAME` | Display name of the sender. Empty takes `INSTANCE_NAME` |
| `SMTP_TIMEOUT` | Wait time for the relay in seconds, default `10` |
| `SMTP_VERIFY_TLS` | `true` (default) verifies the relay's certificate. `false` also accepts self-signed certificates, only in a trusted network: the connection is then encrypted, but the relay is not verified |
| `SOURCE_URL` | Address of the source code (AGPL). It appears in the "What's new" window (version below the user block of the sidebar) and under Administration → General, as do the links to the changelog and the license. The published image sets it at build time; without it these links are missing |

Only with the continuous backup of the database ([compose.backup.yaml](../../compose.backup.yaml), see [Continuous backup with WAL-G](sicherung-und-updates.md#continuous-backup-with-wal-g)); the app itself does not read them:

| Variable | Meaning |
|---|---|
| `WALG_S3_PREFIX` | Bucket and path of this database, for example `s3://backups/tutti-pg19`. A new Postgres major version gets a new path |
| `WALG_S3_ENDPOINT`, `WALG_S3_REGION` | Address of a self-hosted store (MinIO, Garage) and region, default `us-east-1`. Empty uses AWS |
| `WALG_S3_FORCE_PATH_STYLE` | `true` (default): addresses of the form `<endpoint>/<bucket>`, as most self-hosted stores need them |
| `WALG_S3_ACCESS_KEY_ID`, `WALG_S3_SECRET_ACCESS_KEY` | Credential for this bucket only, the key **only** in `.env.local` or as a secret |
| `WALG_COMPRESSION_METHOD` | `zstd` (default) or `lz4` |
| `WALG_BACKUP_INTERVAL_HOURS` | Hours between two full backups, default `24` |
| `WALG_RETAIN_FULL` | Full backups that are kept, default `7`. A restore can go to any point in time since the oldest |
| `WALG_ARCHIVE_TIMEOUT` | Seconds after which a WAL segment is archived even when only half full, default `60`. That is the most that is lost |
| `WALG_PG_USER` | Owner of the data directory under which backup and check run: `70:70` (default) for the `-alpine` images of Postgres, `999:999` for `-debian` |
| `WALG_RESTORE_PG_MAJOR`, `WALG_RESTORE_BACKUP`, `WALG_RESTORE_TARGET_TIME` | Only when restoring: Postgres major version (default `19`, like `POSTGRES_VERSION`), full backup (`LATEST` or a name from `wal-g backup-list`), and the point in time up to which the WAL is replayed (empty: everything) |

## Email delivery

Tutti sends email through a relay that you choose yourself and does not bring a mail server (see [Components](komponenten.md#email-delivery-smtp-relay)). Agendas, minutes and reminders of the committee, the notes about expense claims (#699), donation receipts to donors (#700) and the test email under *Administration → General* or `docker compose exec tutti python -m tutti.mail test <adresse>` go through it. Examples for the `.env`; the password belongs in the `.env.local`:

```bash
# Eigener Mailserver (z. B. Postfix) im internen Netz, ohne Anmeldung
SMTP_HOST=mail.example.org
SMTP_SECURITY=none
SMTP_FROM_ADDRESS=tutti@example.org

# Brevo: port 587 with STARTTLS (default), sign in with the SMTP credentials of the account
SMTP_HOST=smtp-relay.brevo.com
SMTP_USER=<login>
SMTP_FROM_ADDRESS=tutti@example.org

# Mailgun: 587 with STARTTLS (default); for 465 also set SMTP_SECURITY=ssl
SMTP_HOST=smtp.mailgun.org
SMTP_USER=postmaster@mg.example.org
SMTP_FROM_ADDRESS=tutti@mg.example.org

# Generic mail provider with SSL on 465
SMTP_HOST=smtp.example.org
SMTP_SECURITY=ssl
SMTP_USER=tutti@example.org
SMTP_FROM_ADDRESS=tutti@example.org
```

```bash
# .env.local
SMTP_PASSWORD=<passwort>
```

With `none`, port 25 applies, with `ssl` 465, otherwise 587; `SMTP_PORT` changes that. A relay in your own network with a self-signed certificate needs `SMTP_VERIFY_TLS=false`. The relay must allow the sender, otherwise it rejects the email.

## MCP server

The optional [MCP server](mcp.md) verifies members' access tokens like the API, with its own audience. It uses all variables of the app except `OIDC_CLIENT_SECRET`, which may be missing from its container. None of these values is a secret. `MCP_PUBLIC_URL`, `MCP_OIDC_CLIENT_ID`, `MCP_GATEWAY_URL`, and `MCP_ASSISTANTS` are also read by the app, for the "Connect an AI assistant" section of the profile page. `MCP_OIDC_AUDIENCE` tells it that there is an MCP server, and it answers in its place with `503` while that is not running.

| Variable | Meaning |
|---|---|
| `MCP_OIDC_AUDIENCE` | `aud` of the access tokens for the MCP server (its own client at the provider, neither `OIDC_API_AUDIENCE` nor `OIDC_CLIENT_ID`): with PocketID with direct clients the server's address, behind a gateway without a resource indicator the client ID, with Entra the application ID, see [MCP server](mcp.md#providers). Required for the `mcp` service |
| `MCP_OIDC_ISSUER` | Issuer of these tokens, if not `OIDC_ISSUER` (Authentik only) |
| `MCP_OIDC_SCOPES` | Scopes for the clients, empty means `OIDC_SCOPES` applies. With Entra required with the scope of your own API (`https://<host>/mcp/access`, `api://<client-id>/<scope>` only for clients without `resource`), with PocketID with direct clients additionally `access` |
| `MCP_PUBLIC_URL` | Address under which the clients reach `/mcp`, if not `<BASE_URL>/mcp` (behind a gateway in the internal network its internal address). The profile page shows it to the members |
| `MCP_OIDC_CLIENT_ID` | Client ID of the public client "Tutti MCP" at the provider (PocketID) or application ID (Entra ID), not a secret. As soon as it is set, the profile page shows the "Connect an AI assistant" section, and `GET /api/v1/server` returns the field `mcp` (otherwise `null`). Behind a gateway, `MCP_GATEWAY_URL` applies instead |
| `MCP_GATEWAY_URL` | Address of the MCP server in an MCP gateway (such as LiteLLM), with which the members connect their assistant instead of the server. When set, the profile page shows it instead of `MCP_PUBLIC_URL` (then the internal address for the gateway) and no client ID, which the gateway holds. Turns the section on even without `MCP_OIDC_CLIENT_ID` |
| `MCP_ASSISTANTS` | Comma-separated list of the assistants whose redirect address is registered at the provider (behind a gateway: those enabled there): `claude`, `chatgpt`, `gemini`, `copilot`, `mistral`, `perplexity`. They appear under "Set up for:" on the profile page, and the order is kept. An unknown key aborts the start, and the message names the allowed ones |
