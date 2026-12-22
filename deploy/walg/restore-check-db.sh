#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Entrypoint of the service restore-check-db of compose.backup.yaml (#142). Runs in the Postgres
# image as the database user with WAL-G from the volume of walg-install: restores the newest
# backup into a scratch data directory (volume restore-check-data, never the real one), replays
# all archived WAL and starts Postgres. The service restore-check then runs "start.sh check"
# against it. Nothing is written to S3: the scratch database does not archive.
set -eu

# Copied there by walg-install; both variables only for the tests of the script
walg_dir="${WALG_SCRIPTS:-/opt/walg}"
walg="${WALG_BIN:-$walg_dir/wal-g}"
# shellcheck source=deploy/walg/recovery.sh
. "$walg_dir/recovery.sh"

pgdata="${RESTORE_CHECK_PGDATA:-/var/lib/postgresql/restore-check}"

# A former check may have left its data directory behind
rm -rf "$pgdata"
mkdir -p "$pgdata"
chmod 0700 "$pgdata"

echo "Fetching backup ${WALG_RESTORE_BACKUP:-LATEST} into $pgdata"
"$walg" backup-fetch "$pgdata" "${WALG_RESTORE_BACKUP:-LATEST}"
prepare_recovery "$pgdata" "$walg" ""

# archive_mode off: the scratch database must not push its own WAL into the real archive
exec postgres -D "$pgdata" -c archive_mode=off -c listen_addresses='*'
