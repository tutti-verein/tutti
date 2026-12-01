#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Writes src/tutti/build_info.json, the version and changelog the app shows in the sidebar,
# under "Was ist neu" and in the app administration (tutti.build_info). Every release
# workflow calls it before it builds the image, with the commits since the previous release;
# .github/workflows/release.yaml passes the changes listed in the public release commit. The file is not in Git, COPY src takes it into the image.
#
# Usage: scripts/build_info.sh <version> <revision> <previous-tag> <changes-file>
#   version       YYYY.MM.N for a release, develop-<sha> for the test image
#   revision      full commit hash the image is built from
#   previous-tag  release the changes are counted from, empty for the first one
#   changes-file  one change per line: short hash, the unit separator (0x1f), the subject;
#                 the hash may be empty when the commit is not public
#
# BUILD_INFO_FILE overrides the target, the tests write elsewhere than into src/.
# Needs jq. Exits non-zero when an argument is missing or the file cannot be written.

set -eu

# Prints the usage to stderr and stops.
#
# @return never, exits with status 2
usage() {
  echo "Usage: $0 <version> <revision> <previous-tag> <changes-file>" >&2
  exit 2
}

[ "$#" -eq 4 ] || usage
version=$1
revision=$2
previous_tag=$3
changes_file=$4
[ -n "${version}" ] && [ -n "${revision}" ] && [ -r "${changes_file}" ] || usage

target="${BUILD_INFO_FILE:-$(dirname "$0")/../src/tutti/build_info.json}"
changes_json=$(mktemp)
trap 'rm -f "${changes_json}"' EXIT

# One object per line: {commit, subject}; empty lines (an empty range) are dropped. Everything
# after the first separator is the subject, so a separator inside a subject stays in it.
jq -R -s '[split("\n")[] | select(length > 0) | split("\u001f")
  | {commit: .[0], subject: (.[1:] | join("\u001f"))}]' "${changes_file}" > "${changes_json}"

jq -n \
  --arg version "${version}" \
  --arg revision "${revision}" \
  --arg created "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  --arg previous_tag "${previous_tag}" \
  --slurpfile changes "${changes_json}" \
  '{version: $version, revision: $revision, created: $created, previous_tag: $previous_tag, changes: $changes[0]}' \
  > "${target}"
cat "${target}"
