#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Service walg-install of compose.backup.yaml (#142): copies WAL-G and the scripts of the
# restore check into the shared volume /opt/walg and exits. The db container mounts that volume
# read-only, its archive_command and restore_command call /opt/walg/wal-g. Runs before db on
# every "up", so a rebuilt image brings its binary along.
set -eu

target="${WALG_INSTALL_DIR:-/opt/walg}"

# Copy under a temporary name first: a running archive_command never sees half a binary
for file in /usr/local/bin/wal-g /usr/local/bin/restore-check-db.sh /usr/local/bin/recovery.sh; do
  name="$(basename "$file")"
  cp "$file" "$target/.$name.new"
  chmod 0755 "$target/.$name.new"
  mv -f "$target/.$name.new" "$target/$name"
done

"$target/wal-g" --version
