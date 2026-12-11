#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Writes src/tutti/build_info.json, the version and changelog the app shows in the sidebar,
# under "Was ist neu" and in the app administration (tutti.build_info). Every release
# workflow calls it before it builds the image, with the commits since the previous release;
# .github/workflows/release.yaml passes the changes listed in the public release commit. The file is not in Git, COPY src takes it into the image.
#
# Usage: scripts/build_info.sh <version> <revision> <previous-tag> <changes-file> [<categories-file>]
#   version       YYYY.MM.N for a release, develop-<sha> for the test image
#   revision      full commit hash the image is built from
#   previous-tag  release the changes are counted from, empty for the first one
#   changes-file  one change per line: short hash, the unit separator (0x1f), the subject;
#                 the hash may be empty when the commit is not public
#   categories-file optional, written by scripts/release_notes.sh (#682): "<key>", the unit
#                 separator, hash, the unit separator, subject. A change found there (same hash
#                 and subject) gets the stable key as "category" in build_info.json, so the app
#                 can group the changelog like the release notes; a change not found, or no
#                 file, leaves the field out and the app shows the flat list.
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

[ "$#" -eq 4 ] || [ "$#" -eq 5 ] || usage
version=$1
revision=$2
previous_tag=$3
changes_file=$4
categories_file=${5:-}
[ -n "${version}" ] && [ -n "${revision}" ] && [ -r "${changes_file}" ] || usage
if [ -n "${categories_file}" ] && [ ! -r "${categories_file}" ]; then
  # The notes script writes no file in its flat fallback: no categories, not an error
  categories_file=""
fi

target="${BUILD_INFO_FILE:-$(dirname "$0")/../src/tutti/build_info.json}"
changes_json=$(mktemp)
categories_json=$(mktemp)
trap 'rm -f "${changes_json}" "${categories_json}"' EXIT

# Category key by "<hash>\u001f<subject>" from the categories file; empty without the file
if [ -n "${categories_file}" ]; then
  jq -R -s '[split("\n")[] | select(length > 0) | split("\u001f")
    | select(length >= 3 and (.[0] | length) > 0)
    | {key: (.[1] + "\u001f" + (.[2:] | join("\u001f"))), value: .[0]}] | from_entries' \
    "${categories_file}" > "${categories_json}"
else
  echo '{}' > "${categories_json}"
fi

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
  --slurpfile categories "${categories_json}" \
  '{version: $version, revision: $revision, created: $created, previous_tag: $previous_tag,
    changes: [$changes[0][] | . as $c | ($categories[0][$c.commit + "\u001f" + $c.subject]) as $k
      | if $k then $c + {category: $k} else $c end]}' \
  > "${target}"
cat "${target}"
