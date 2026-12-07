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

The account export (ZIP on the account page) helps with moving groups, but it is not a backup.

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

cd <compose-verzeichnis>
export RESTIC_REPOSITORY=<ziel>
export RESTIC_PASSWORD_FILE=<passwortdatei>

dump=<arbeitsverzeichnis>/tutti.dump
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

Patches arrive with the next pull of the major tag (`POSTGRES_VERSION=18-alpine`).

For a new major version, a higher value in `POSTGRES_VERSION` is enough, such as `19-alpine`. On the next start, pgautoupgrade runs `pg_upgrade` and then reindexes all databases. The volume is under `/var/lib/postgresql`, and the data itself in `<TUTTI_DB_DIR>/<major>/docker`. Because pgautoupgrade works with `--link` and deletes the old state, there is no way back without a copy:

1. `pg_dumpall` while the database is running (`umask 077`, the file contains password hashes):

   ```bash
   umask 077
   docker compose exec -T db pg_dumpall -U <POSTGRES_USER> > tutti-all.sql
   ```

2. Stop the stack and copy `TUTTI_DB_DIR` with `cp -a`.
3. Raise `POSTGRES_VERSION` and start. The upgrade runs during this.
4. Check: services are running, `/health/ready`, sign in.
5. Delete the copy only after a few days.

The variant (`-debian` or `-alpine`) stays the one with which the database was created. Alpine uses musl instead of glibc and sorts text differently; after a switch, the text indexes no longer match.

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
