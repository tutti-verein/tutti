#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Service walg-restore of compose.backup.yaml (#142): writes a base backup into the empty data
# directory of the stopped database and prepares the recovery. The next start of the db service
# replays the WAL from S3 (restore_command) up to WALG_RESTORE_TARGET_TIME, or up to the newest
# archived WAL without one, and then accepts writes again.
#
# Never overwrites anything: the data directory /var/lib/postgresql/<PG_MAJOR>/docker must be
# missing or empty, the old one is moved aside by hand before (see docs/sicherung-und-updates.md).
# Runs as root, because the entrypoint of Postgres created /var/lib/postgresql/<major> as root;
# everything it writes goes to the database user (WALG_PG_OWNER) at the end.
set -eu

# shellcheck source=deploy/walg/recovery.sh
. "${WALG_SCRIPTS:-/usr/local/bin}/recovery.sh"

major="${PG_MAJOR:-19}"
backup="${WALG_RESTORE_BACKUP:-LATEST}"
target_time="${WALG_RESTORE_TARGET_TIME:-}"
owner="${WALG_PG_OWNER:-70:70}"
pgdata="${WALG_RESTORE_PGDATA:-/var/lib/postgresql/$major/docker}"

if [ -d "$pgdata" ] && [ -n "$(ls -A "$pgdata")" ]; then
  echo "$pgdata is not empty. Stop the stack and move the old data directory aside first." >&2
  exit 1
fi

mkdir -p "$pgdata"
echo "Fetching backup $backup into $pgdata"
wal-g backup-fetch "$pgdata" "$backup"

# The db container runs wal-g from the volume of walg-install
prepare_recovery "$pgdata" /opt/walg/wal-g "$target_time"
chown -R "$owner" "$pgdata"
chmod 0700 "$pgdata"

if [ -n "$target_time" ]; then
  echo "Restore prepared. Start the db service; it replays the WAL up to $target_time."
else
  echo "Restore prepared. Start the db service; it replays all archived WAL."
fi
