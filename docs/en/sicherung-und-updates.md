# Backup and updates

How an installation is backed up, restored, and updated. The names of services and variables come from [compose.yaml](../../compose.yaml) and the [configuration](konfiguration.md); the stack itself is described under [Operation with Docker](betrieb.md).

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

**Secrets.** The original of each secret lives in the password manager (see [Rotate secrets](betrieb.md#rotate-secrets)). If `SECRET_KEY` is lost, no data is lost; everyone signs in again. `POSTGRES_PASSWORD` is not in the dump: after restoring into a new database, you set it anew.

**Sign-in service.** Tutti recognizes users only by their identifier at the provider (`sub`, with Entra `oid`). A self-operated provider (such as PocketID, Authentik, or Authelia) belongs in the same backup together with its database. If it is set up anew, everyone gets new identifiers, and Tutti treats them as new users without groups. With Entra, the accounts are at Microsoft, so client ID and secret are enough.

**Not needed:** Valkey (cache only), the reverse proxy's certificates (they are re-created), and all caches.

The account export (ZIP on the account page) helps with moving groups, but it is not a backup. Besides the data for the import, it contains readable tables (XLSX and CSV), see [Table export](export.md).

## Procedure and retention

The recommendation:

- **Daily at night:** first the dump, then the files. Files created between the two have no row in the database and do no harm. If you want it fully consistent, briefly stop the `tutti` and `worker` services for this; the database keeps running.
- **One copy off site** with a tool that versions, encrypts, and transfers only changes, such as restic or Borg (3-2-1: three copies, two media, one at another location). Encrypted, because names, issues, invoices, and profile pictures are in it.
- **Retention**, for example 7 daily, 4 weekly, and 12 monthly snapshots.

An example with restic. The repository password lives in a file readable only by its owner or comes from the password manager, never in the script:

```sh
#!/bin/sh
# Nightly backup of Tutti: database dump first, then the files.
set -eu
umask 077

cd <compose-directory>
export RESTIC_REPOSITORY=<target>
export RESTIC_PASSWORD_FILE=<password-file>

dump=<working-directory>/tutti.dump
docker compose exec -T db pg_dump -U <POSTGRES_USER> -Fc <POSTGRES_DB> > "$dump"

restic backup "$dump" <TUTTI_DATA_DIR> compose.yaml .env \
  --exclude '<TUTTI_DATA_DIR>/*/cache' \
  --exclude '<TUTTI_DATA_DIR>/.staging' \
  --exclude '<TUTTI_DATA_DIR>/.s3-cache'
restic forget --keep-daily 7 --keep-weekly 4 --keep-monthly 12 --prune
```

With `STORAGE_BACKEND=s3`, `<TUTTI_DATA_DIR>` is dropped, and the bucket is copied to another location with a tool of its own (such as `rclone`), without the keys under `<gruppe>/cache/` (for example `rclone copy --exclude '*/cache/**'`).

Check:

- The tool reports errors by email or notification; otherwise a silent failure only shows up in an emergency.
- At least once a quarter, a trial restore into a separate installation with its own database, its own data directory, and its own address, never over the real data.

## Restore

1. Stop the `tutti` and `worker` services; the database keeps running.
2. Create an empty database or import the dump over the existing state. The Postgres major version must be the same or newer than when backing up:

   ```bash
   docker compose exec -T db pg_restore --clean --if-exists -U <POSTGRES_USER> -d <POSTGRES_DB> < tutti.dump
   ```

3. Copy the files back to `TUTTI_DATA_DIR`, owner `PUID:PGID`.
4. Use the same or a newer image than when backing up. Migrations only run forward on start. An older image does not know the newer migrations in the backup and aborts on start (`MIGRATE_ON_START=true`, default). With `MIGRATE_ON_START=false` it starts and reports ready under `/health/ready`, but relies on the newer migrations not having removed anything it needs. This is only guaranteed within expand/contract, so never put an older image on a newer backup.
5. Restart or flush Valkey (`docker compose exec valkey valkey-cli FLUSHDB`), because the permission version numbers can fall back while permissions are still in the cache.
6. Start the app and check `/health/ready`, sign in, and open a part.

## Updates

### Tutti

Releases are named `YYYY.MM.N` (see [Image and releases](betrieb.md#image-and-releases)), and the image tags are `:YYYY.MM.N` and `:latest`. For operation, the fixed release tag is recommended, raised deliberately. `latest` brings every release unchecked with the next pull.

1. Read the changes ("What's new" in the sidebar or the GitHub release), above all notes on variables and migrations. Tutti is still alpha.
2. Back up right beforehand.
3. Change the tag in the Compose file, then `docker compose pull` and `docker compose up -d`.
4. Check the log and `/health/ready`, sign in.

Releases may be skipped; the migrations run one after another. A downgrade is not supported: the only way back is the backup from right before the update and the old tag. With several instances, the migration runs before the rollout through the `migrate` service, see [Multiple instances](betrieb.md#multiple-instances) (`MIGRATE_ON_START=false`).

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

5. **Start.** Set `POSTGRES_VERSION=19-<variant>` in `.env` (or use the default) and run `docker compose up -d`.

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
