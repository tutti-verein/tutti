#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Service walg-backup of compose.backup.yaml (#142): takes a full base backup of the database
# every WALG_BACKUP_INTERVAL_HOURS and keeps the newest WALG_RETAIN_FULL of them together with
# the WAL needed to restore any point in time since the oldest one. After a restart it waits for
# the rest of the interval, so restarts do not crowd out older backups.
#
# The data directory of the db service is mounted read-only at the same path as in the db
# container; WAL-G reads the files from there and starts and stops the backup over a normal
# connection (PGHOST, PGUSER, PGPASSWORD, PGDATABASE). The WAL itself goes to S3 from the db
# container (archive_command), so this service may stop without losing anything newer.
set -eu

interval_hours="${WALG_BACKUP_INTERVAL_HOURS:-24}"
retain="${WALG_RETAIN_FULL:-7}"
interval=$((interval_hours * 3600))
# Root of the data directories; only the tests of the script change it
pg_root="${WALG_PG_ROOT:-/var/lib/postgresql}"

##
# Finds the data directory of the newest Postgres major below pg_root.
#
# Postgres 18+ images keep it in /var/lib/postgresql/<major>/docker; after an upgrade by
# pgautoupgrade the old major may still lie next to it.
#
# @return the path on stdout, nothing when there is none
##
data_directory() {
  for candidate in "$pg_root"/*/docker; do
    if [ -f "$candidate/PG_VERSION" ]; then
      printf '%s %s\n' "$(basename "$(dirname "$candidate")")" "$candidate"
    fi
  done | sort -n | tail -n 1 | cut -d' ' -f2-
}

##
# Seconds since the newest base backup in the storage.
#
# @return the age on stdout, nothing when there is no backup or the storage cannot be read
##
newest_backup_age() {
  newest="$(wal-g backup-list --json 2> /dev/null \
    | jq -r '[.[].time | sub("\\.[0-9]+"; "") | fromdateiso8601] | max // empty' 2> /dev/null)" \
    || return 0
  if [ -n "$newest" ]; then
    echo $(($(date +%s) - newest))
  fi
}

##
# Takes one base backup and deletes the backups beyond the retention. Every step must succeed,
# so the caller sees a failed backup (set -e does not apply inside an if condition).
#
# @return 0 on success, the exit code of the failed step otherwise
##
backup_once() {
  pgdata="$(data_directory)"
  if [ -z "$pgdata" ]; then
    echo "No data directory below $pg_root" >&2
    return 1
  fi
  echo "Base backup of $pgdata"
  wal-g backup-push "$pgdata" || return
  wal-g delete retain FULL "$retain" --confirm || return
  wal-g backup-list || return
}

# One backup and exit: right after a restore (docs/sicherung-und-updates.md) and in the tests
if [ "${WALG_BACKUP_ONCE:-false}" = true ]; then
  backup_once
  exit
fi

# After a restart: wait for what is left of the interval since the newest backup
age="$(newest_backup_age)"
if [ -n "$age" ] && [ "$age" -lt "$interval" ]; then
  echo "Newest base backup is $((age / 60)) minutes old, next one in $(((interval - age) / 60)) minutes"
  sleep "$((interval - age))"
fi

while :; do
  if backup_once; then
    sleep "$interval"
  else
    # The database may still be starting or the storage away; try again soon
    echo "Backup failed, next attempt in 5 minutes" >&2
    sleep 300
  fi
done
