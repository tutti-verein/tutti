#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Shared by restore.sh and restore-check-db.sh (#142), sourced, not run: prepares a data
# directory that WAL-G just fetched for recovery from the WAL archive.

##
# Writes the recovery settings into postgresql.auto.conf and creates recovery.signal.
#
# A base backup carries the postgresql.auto.conf of its server. After an earlier restore to a
# point in time it still holds restore_command and recovery_target_* lines, which would stop this
# recovery at the old target; they are removed before the new ones are appended.
#
# @param $1 data directory
# @param $2 path of wal-g for restore_command
# @param $3 point in time to stop at, empty replays everything archived
# @return 0, or the exit code of the first failed step
##
prepare_recovery() {
  conf="$1/postgresql.auto.conf"
  touch "$conf"
  # No "sed -i": its suffix argument differs between GNU and BSD sed. Copying back with cat keeps
  # the owner and mode of the file.
  sed -E '/^[[:space:]]*(restore_command|recovery_target[a-z_]*)[[:space:]]*=/d' "$conf" > "$conf.new" || return
  cat "$conf.new" > "$conf" || return
  rm -f "$conf.new"
  {
    echo "# Recovery from the WAL archive (Tutti backup profile); ignored once the database runs"
    echo "restore_command = '$2 wal-fetch \"%f\" \"%p\"'"
    echo "recovery_target_action = 'promote'"
    if [ -n "$3" ]; then
      echo "recovery_target_time = '$3'"
    fi
  } >> "$conf" || return
  touch "$1/recovery.signal"
}
