# Backup and updates

How an installation is backed up, restored, and updated. The names of services and variables come from [compose.yaml](../../compose.yaml) and the [configuration](konfiguration.md); the stack itself is described under [Operation with Docker](betrieb.md).

All commands on this page run in the folder of `compose.yaml` and need both env files; otherwise Compose aborts because the secrets are missing. So in every new shell and in every script, first:

```bash
export COMPOSE_ENV_FILES=.env,.env.local
```

## What is backed up

| Component | Where | How |
|---|---|---|
| Database | `db` service, `TUTTI_DB_DIR` volume | `pg_dump -Fc` while the database is running, never copy the directory |
| Files | `TUTTI_DATA_DIR`, with `STORAGE_BACKEND=s3` the bucket | Copy files, without caches |
| Configuration | `compose.yaml`, `.env` | preferably in Git |
| Secrets | Password manager | Originals there, not in the file backup |
| Sign-in service | At the IdP's operator | With your own IdP, back up its database |

**Database.** A dump taken while the database is running is consistent; a copy of `TUTTI_DB_DIR` during operation is not. The dump contains personal data, so the file gets permissions for its owner only:

```bash
umask 077
docker compose exec -T db pg_dump -U <POSTGRES_USER> -Fc <POSTGRES_DB> > tutti.dump
```

**Files.** `TUTTI_DATA_DIR` contains parts, logos, fonts, photos, and documents of the inventory (under `<gruppe>/inventory/`, not in the database), profile pictures, and account exports. The folders `cache/` (assembled folders and parts with metadata, which the nightly reconciliation deletes after three days without use), `.staging/`, and `.s3-cache/` are re-created as needed and stay out. With `STORAGE_BACKEND=s3`, the files are in the bucket under `S3_PREFIX`, including copies of large folder exports under `<gruppe>/cache/` (#408), which a copy of the bucket may leave out. The provider's versioning does not replace your own copy; it does not protect against a deleted bucket or account.

**Secrets.** The original of each secret lives in the password manager (see [Rotate secrets](betrieb.md#rotate-secrets)). If `SECRET_KEY` is lost, no data is lost; everyone signs in again. `POSTGRES_PASSWORD` is not in the dump: after restoring into a new database, you set it anew. `DATA_ENCRYPTION_KEY` is different: it encrypts the bank details in the member register and in accounting. **Without it they are unreadable in every backup as well**; the rest of the data is not affected. It therefore belongs in the password manager, separate from the backup and within reach even when the server is gone. After changing the key, keep the old one for as long as there are backups from before the change.

**Sign-in service.** Tutti recognizes users only by their identifier at the provider (`sub`, with Entra `oid`). A self-operated provider (such as PocketID, Authentik, or Authelia) belongs in the same backup together with its database. If it is set up anew, everyone gets new identifiers, and Tutti treats them as new users without groups. With Entra, the accounts are at Microsoft, so client ID and secret are enough.

**Not needed:** Valkey (cache only), the reverse proxy's certificates (they are re-created), and all caches.

The account export (ZIP on the account page) helps with moving groups, but it is not a backup. On import the archive may be up to 4 GB in size, regardless of `MAX_UPLOAD_MB`, but only for an app admin. A reverse proxy with a limit of its own (nginx: `client_max_body_size`) must allow that for `/admin/accounts/import` and `/api/v1/admin/accounts/import` as well. Besides the data for the import, the export contains readable tables (XLSX and CSV), see [Table export](export.md). The books move along: numbers, locks and the audit log stay what they were (#706). An installation takes the same books only once, as long as the old ones are still there. The member records move along too (#1042), only the logins of the members have to be connected again there. For the bank details to arrive, `DATA_ENCRYPTION_KEY` has to be set on the new installation before the import.

## Procedure and retention

The recommendation:

- **Daily at night:** first the dump, then the files. Files created between the two have no row in the database and do no harm. If you want it fully consistent, briefly stop the `tutti`, `worker`, and `mcp` services (as far as they run) for this; the database keeps running.
- **One copy off site** with a tool that versions, encrypts, and transfers only changes, such as restic or Borg (3-2-1: three copies, two media, one at another location). Encrypted, because names, issues, invoices, and profile pictures are in it.
- **Retention**, for example 7 daily, 4 weekly, and 12 monthly snapshots.

An example with restic. The repository password lives in a file readable only by its owner or comes from the password manager, never in the script:

```sh
#!/bin/sh
# Nightly backup of Tutti: database dump first, then the files.
set -eu
umask 077

cd <compose-directory>
# Cron does not know the variable of your shell; without it Compose finds no secrets and stops
export COMPOSE_ENV_FILES=.env,.env.local
export RESTIC_REPOSITORY=<target>
export RESTIC_PASSWORD_FILE=<password-file>

dump=<working-directory>/tutti.dump
docker compose exec -T db pg_dump -U <POSTGRES_USER> -Fc <POSTGRES_DB> > "$dump.new"
# Only a complete dump replaces the last one
mv "$dump.new" "$dump"

restic backup "$dump" <TUTTI_DATA_DIR> compose.yaml .env \
  --exclude '<TUTTI_DATA_DIR>/*/cache' \
  --exclude '<TUTTI_DATA_DIR>/.staging' \
  --exclude '<TUTTI_DATA_DIR>/.s3-cache'
restic forget --keep-daily 7 --keep-weekly 4 --keep-monthly 12 --prune
```

With `STORAGE_BACKEND=s3`, `<TUTTI_DATA_DIR>` is dropped, and the bucket is copied to another location with a tool of its own (such as `rclone`), without the keys under `<gruppe>/cache/` (for example `rclone copy --exclude '*/cache/**'`).

Check:

- Start the script once the way it runs at night, from cron and not from your own shell, and then look at `restic snapshots`.
- The tool reports errors by email or notification; otherwise a silent failure only shows up in an emergency.
- At least once a quarter, a trial restore into a separate installation with its own database, its own data directory, and its own address, never over the real data.

## Continuous backup with WAL-G

The nightly dump loses up to a day in an emergency. Anyone who wants to lose less adds a continuous backup of the database with [WAL-G](https://github.com/wal-g/wal-g) through [compose.backup.yaml](../../compose.backup.yaml). It writes to an S3-compatible store (such as MinIO, Garage, or a provider), preferably on another device than the database:

- The database puts every finished WAL segment into the store at once, after `WALG_ARCHIVE_TIMEOUT` seconds at the latest (default 60). That is the most that is lost if the server fails.
- The `walg-backup` service takes a full backup every `WALG_BACKUP_INTERVAL_HOURS` hours and keeps the last `WALG_RETAIN_FULL` (default 7) together with the WAL in between. A restore can then go to any point in time since the oldest full backup. After a restart it waits for the rest of the interval; with no backup in the store it backs up at once.

WAL-G does not back up the files under `TUTTI_DATA_DIR`; the nightly procedure above stays for that. The dump is best kept running as well: it is independent of WAL-G and can be imported into any newer Postgres.

All commands need both compose files and both env files, otherwise Compose aborts because of missing required values. Below, `dc` stands for that:

```bash
alias dc='docker compose -f compose.yaml -f compose.backup.yaml --env-file .env --env-file .env.local'
```

Set up:

1. Create a bucket in the store and a credential for this bucket only. WAL-G does not create a bucket.
2. Set the `WALG_*` variables from [.env.example](../../.env.example) in `.env` and put the secret key into `.env.local` as `WALG_S3_SECRET_ACCESS_KEY` (original in the password manager). `WALG_S3_PREFIX` names the bucket and path, for example `s3://backups/tutti-pg19`.
3. Start. `--build` builds the small image with WAL-G from `deploy/walg/`; nothing is downloaded:

   ```bash
   dc up -d --build
   ```

4. Check: `dc logs walg-backup` shows the first full backup and the list from `wal-g backup-list`. The database log shows no errors from `archive_command`.

WAL-G does not encrypt here. The store should therefore be in your own hands or encrypt on the server side, and the credential is for this bucket only. If archiving fails (store gone, wrong credential), Postgres keeps the WAL and keeps trying. The space under `TUTTI_DB_DIR` then grows, so the logs of `db` and `walg-backup` belong in monitoring.

A new Postgres major version gets a new `WALG_S3_PREFIX` (for example `…/tutti-pg20`), because the old full backups do not fit the new major. After the upgrade, `walg-backup` takes the first full backup in the new path on restart. Delete the old path only once the new backup has been verified.

### Verify the restore

A backup that has never been restored is not a backup. The check restores the latest full backup with all WAL into a database of its own next to the real one (volume `restore-check-data`) and counts accounts, groups, users, score sets, items, people in the member register, and accounting entries there, among others. It also decrypts every stored bank detail with `DATA_ENCRYPTION_KEY`, without printing it:

```bash
dc --profile restore-check run --rm restore-check
dc --profile restore-check rm -sf restore-check-db
```

The exit code is 0 if everything is there, 1 if tables are missing, there is no group, or the key does not fit the bank details, and 2 if the database was not reachable. The output names the numbers and the latest event in the log, which shows how current the backup is. The database of its own writes nothing to the store. Afterwards the volume `restore-check-data` holds a complete copy of the database; the next check empties it first. Anyone who does not want to leave it there deletes it with `docker volume rm <project>_restore-check-data`. Run it once a month, for example with cron, and send the message for an exit code other than 0 to the same place as the messages of the rest of the backup.

## Restore

The dump always goes into an **empty** database, never over the existing state. Even `pg_restore --clean` only deletes what is in the dump. Tables created by a newer release stay, and the result is a mixture of both states on which the next update fails.

1. Stop all services that write to the database. The database keeps running:

   ```bash
   docker compose --profile scale --profile mcp stop tutti worker mcp
   ```

2. Rename the current database and create an empty one. That way the old state stays until everything is checked. On a new server, start only the database first (`docker compose up -d db`). It creates an empty database, and this step is not needed. If the app already ran there, it has created its tables, and the step applies as well:

   ```bash
   docker compose exec -T db psql -U <POSTGRES_USER> -d postgres -c 'ALTER DATABASE "<POSTGRES_DB>" RENAME TO "<POSTGRES_DB>_old"'
   docker compose exec -T db createdb -U <POSTGRES_USER> <POSTGRES_DB>
   ```

   If the first command reports that the database is being accessed by others, a service or a tool is still using it.

3. Import the dump. With `--single-transaction` it arrives completely or not at all; after an error the database stays empty. The Postgres major version must be the same or newer than when backing up:

   ```bash
   docker compose exec -T db pg_restore --single-transaction -U <POSTGRES_USER> -d <POSTGRES_DB> < tutti.dump
   ```

4. `.env.local` must hold the same `DATA_ENCRYPTION_KEY` as when backing up. If it has been changed since, the former one goes into `DATA_ENCRYPTION_KEY_PREVIOUS`. After the start, `docker compose exec tutti python -m tutti.data_crypto rekey` encrypts the values with the new one (see [Rotate secrets](betrieb.md#rotate-secrets)).
5. Copy the files back to `TUTTI_DATA_DIR`, owner `PUID:PGID`.
6. Use the same or a newer image than when backing up. Migrations only run forward on start. An older image does not know the newer migrations in the backup and aborts on start (`MIGRATE_ON_START=true`, default). With `MIGRATE_ON_START=false` it starts and reports ready under `/health/ready`, but relies on the newer migrations not having removed anything it needs. This is only guaranteed within expand/contract, so never put an older image on a newer backup.
7. Restart or flush Valkey (`docker compose exec valkey valkey-cli FLUSHDB`), because the permission version numbers can fall back while permissions are still in the cache.
8. With `MIGRATE_ON_START=false` and a newer image than when backing up, migrate once now: `docker compose --profile scale run --rm migrate`. Otherwise `/health/ready` stays at `503`.
9. Start the app and check `/health/ready`, sign in, and open a part. `docker compose exec tutti sh scripts/start.sh check` counts the main tables and checks the key.
10. When everything is there, delete the old database: `docker compose exec -T db dropdb -U <POSTGRES_USER> <POSTGRES_DB>_old`.

### To a point in time with WAL-G

With the continuous backup, the database can be restored to a point in time, for example to just before an accidental deletion. The files stay as they are: parts uploaded after that point no longer have a row and do not matter, and deleted files come from the backup of the files.

1. Stop the stack (`dc down`).
2. Move the data directory aside, do not delete it. It belongs to the database user, so on Linux use `sudo`: `sudo mv <TUTTI_DB_DIR>/<major>/docker <TUTTI_DB_DIR>/<major>/docker.old`. `<major>` is the major version of `POSTGRES_VERSION` (default 19) and must match `WALG_RESTORE_PG_MAJOR`. With Docker Desktop on a Mac the files belong to your own user, so `mv` works without `sudo` (checked with Docker Desktop on Apple Silicon). The script only writes into an empty directory, creates it again, and hands it to `WALG_PG_USER`.
3. Set the point in time in `.env`, for example `WALG_RESTORE_TARGET_TIME=2026-11-30 14:05:00+01`. Empty restores everything archived. `WALG_RESTORE_BACKUP` stays `LATEST` unless the point in time is before the latest full backup: then enter the name of the matching full backup from `wal-g backup-list` (in the log of `walg-backup`).
4. Fetch the full backup:

   ```bash
   dc --profile restore run --rm walg-restore
   ```

5. Start only the database (`dc up -d db`). It replays the WAL up to the point in time and then accepts writes again. The log names `recovery stopping before …` and `database system is ready to accept connections`. If the point in time is after the last archived WAL, Postgres aborts with `recovery ended before configured recovery target was reached` and restarts over and over: then run `dc stop db`, set the point in time earlier or empty, change `recovery_target_time` in `<TUTTI_DB_DIR>/<major>/docker/postgresql.auto.conf` accordingly (on Linux with `sudo`), and start `db` again.
6. Empty `WALG_RESTORE_TARGET_TIME` in `.env` again and take a new full backup at once, because the database now runs on a new timeline: `dc run --rm -e WALG_BACKUP_ONCE=true walg-backup`. Then continue as above from step 7 (flush Valkey, `dc up -d`, check). If the point in time is before a change of `DATA_ENCRYPTION_KEY`, step 4 applies as well.
7. Delete `docker.old` only when everything has been checked.

## Updates

### Tutti

Releases are named `YYYY.MM.N` (see [Image and releases](betrieb.md#image-and-releases)), and the image tags are `:YYYY.MM.N`, `:v1` and `:latest`:

| Tag | What a pull brings | For whom |
|---|---|---|
| `YYYY.MM.N` | always this one release | if you start every update yourself, recommended for operation |
| `v1` | every new release until one with a breaking change arrives | if you update automatically |
| `latest` | every new release, breaking changes included | for trying things out |

`v1` is the release line. A breaking change is one that needs somebody to do something before or after the update: a setting that was removed or renamed, a function that behaves differently, or an API that no longer fits existing programs. A release with a breaking change starts a new line (`v2`), and `v1` stays at the last release before it. The number of the line says nothing about the size of a release.

- **Only the newest line gets updates**, security updates included. If you are on `v1`, switch soon after `v2` is out. The releases on GitHub show when that is the case: each one names the line it belongs to.
- **Switching the line is a deliberate update:** read the notes of the release, back up, then change the tag. As with every update, the only way back to the old line is the backup.
- **`v1` changes the database too.** The migrations run on start, so every automatic update needs a backup before it.

1. Read the changes ("What's new" in the sidebar or the GitHub release), above all notes on variables and migrations. Tutti is a beta: updates carry the data over, but settings may still change.
2. Back up right beforehand.
3. Change the tag in the Compose file, then `docker compose pull` and `docker compose up -d`.
4. Check the log and `/health/ready`, sign in.

Releases may be skipped; the migrations run one after another. A downgrade is not supported: the only way back is the backup from right before the update and the old tag, into an empty database as described under [Restore](#restore). With several instances, the migration runs before the rollout through the `migrate` service, see [Multiple instances](betrieb.md#multiple-instances) (`MIGRATE_ON_START=false`).

### Postgres

Patches arrive with the next pull of the major tag (`POSTGRES_VERSION=19-alpine`). The default is Postgres 19, and the variant stays the one with which the database was created.

#### Major update, for example from 18 to 19

For a new major version, a higher value in `POSTGRES_VERSION` is enough. On start, pgautoupgrade runs `pg_upgrade` and then reindexes all databases. The volume is under `/var/lib/postgresql`, and the data itself in `<TUTTI_DB_DIR>/<major>/docker`. Because pgautoupgrade works with `--link` and deletes the old state, there is no way back without a copy. The update therefore never runs unnoticed during a deploy, but once by hand and one instance at a time.

1. **Prepare.** Read the release notes of the new version (all of them if you skip majors) and check whether anything affects the installation, such as removed settings or changed behavior. **Before deploying the Tutti release that raises the default to 19,** pin `POSTGRES_VERSION` in `.env` to the current version (`18-alpine` or `18-debian`, depending on the variant). Otherwise the new compose default starts the upgrade unnoticed on the next `docker compose up`. This mainly affects installations set up with the quick start that never put `POSTGRES_VERSION` in `.env`. Only then deploy the release; the old major keeps running. Count what has to stay the same after the update, such as groups, scores and members (note the numbers).

2. **Dump.** `pg_dumpall` while the database is running; the file gets permissions for the owner only, because it contains password hashes:

   ```bash
   umask 077
   docker compose exec -T db pg_dumpall -U <POSTGRES_USER> > tutti-all.sql
   ```

   Check the dump right away so that it works as a way back: restore it into a throwaway instance with the new version (`<variant>` is `alpine` or `debian`, see below):

   ```bash
   docker run --rm -d --name pg-restore-test -e POSTGRES_PASSWORD=test pgautoupgrade/pgautoupgrade:19-<variant>
   until docker exec pg-restore-test pg_isready -h 127.0.0.1 -U postgres; do sleep 1; done
   docker exec -i pg-restore-test psql -U postgres < tutti-all.sql
   docker exec pg-restore-test psql -U postgres -d <POSTGRES_DB> -c "SELECT count(*) FROM alembic_version"
   docker rm -fv pg-restore-test
   ```

   Errors about roles the dump wants to create that already exist (`postgres`) are expected. `rm -fv` also removes the anonymous volume that holds the password hashes.

3. **Copy.** Stop the stack (`docker compose down`) and copy `TUTTI_DB_DIR` with `cp -a`, for example to `<TUTTI_DB_DIR>.bak-18`. The copy stays untouched.

4. **Upgrade by hand.** Start once with the new tag and `PGAUTO_ONESHOT=yes`. The container runs `pg_upgrade` and the reindex and exits afterwards. `<POSTGRES_USER>` is the same value as in the stack, `<variant>` the variant of the database (see below). The volume needs an absolute path: if `.env` holds a relative value, resolve it from the folder of the compose file with `realpath`. The run needs no password; the entrypoint does not read it when a cluster already exists.

   ```bash
   docker run --rm \
     -e PGAUTO_ONESHOT=yes \
     -e POSTGRES_USER=<POSTGRES_USER> \
     -v "$(realpath <TUTTI_DB_DIR>):/var/lib/postgresql" \
     pgautoupgrade/pgautoupgrade:19-<variant>
   ```

   The stack is stopped while the run lasts; the duration depends on the size of the database.

5. **Start.** Set `POSTGRES_VERSION=19-<variant>` in `.env` (or use the default) and run `docker compose up -d`. With the continuous backup, first set `WALG_S3_PREFIX` to a new path as well (see [Continuous backup with WAL-G](#continuous-backup-with-wal-g)).

6. **Check.**
   - All services are running, `/health/ready` answers, sign-in works, the log of the `db` and `tutti` services has no errors.
   - `docker compose exec tutti alembic current` shows `(head)`.
   - The numbers from step 1 match.
   - The collation version of every database matches the library:

     ```bash
     docker compose exec -T db psql -U <POSTGRES_USER> -d postgres -c \
       "SELECT datname, datcollversion, pg_database_collation_actual_version(oid) AS actual FROM pg_database"
     ```

     If `datcollversion` and `actual` differ, run `ALTER DATABASE <db> REFRESH COLLATION VERSION;` for the affected database after the reindex (it has already run with the upgrade).

7. **Clean up.** Delete the copy of the old data directory only after a few days, and the dump after the next regular backup.

**Rollback.** Stop the stack, replace `TUTTI_DB_DIR` with the copy from step 3 (set the new directory aside first, do not delete it), set `POSTGRES_VERSION` back to the old version (`18-<variant>`) and start the stack. Data written after the upgrade is then missing and can only be recovered from a backup taken after the upgrade.

The variant (`-debian` or `-alpine`) stays the one with which the database was created. Alpine uses musl instead of glibc and sorts text differently; after a switch, the text indexes no longer match.

**Tools.** Dump and restore run with the programs in the `db` service and therefore always match the server version. If you run `pg_dump` on another machine or in a backup container, it needs the same or a newer version than the server: a `pg_dump` 18 cannot back up a server 19.

### Valkey

Patches arrive with the pull of the tag (`VALKEY_VERSION=9-alpine`). There is nothing to migrate and nothing to back up.

### Sign-in service

Update according to the provider's instructions, and back up its database beforehand. Afterward, check sign-in in the browser and in the app.

### Reverse proxy, host, and Docker

Update regularly. After a Docker update, check that all services are running again.

## Schedule

| When | What |
|---|---|
| daily | Backup (automatic) |
| weekly | Look at the backup's reports |
| monthly | Look for updates, security updates immediately |
| before every update | fresh backup |
| quarterly | Trial restore |
