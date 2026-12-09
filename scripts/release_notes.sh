#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Groups the changes of a release by category for the release notes (#659). The release
# build workflow of the private repository calls it once per release; it writes the list for the
# Forgejo release and the list for the commit message of the GitHub export in one run, so the
# API is queried once and both lists match.
#
# The category of a change comes from the labels of its pull request (the squash subject ends
# in "(#<nr>)"); a pull request without a category label falls back to the labels of the issues
# named in its description ("Fixes #<nr>", "Refs #<nr>"). The first match in this order wins,
# so each change appears in exactly one section:
#   Compat/Breaking   Breaking changes   (plus the first paragraph of the description,
#                                      forgejo list only: the public GitHub list has titles only)
#   Kind/Security     Security
#   Kind/Feature      Features
#   Kind/Enhancement  Enhancements
#   Kind/Bug          Bug fixes
#   Kind/Documentation Documentation
#   Kind/Testing      Tests
#   none              Other            (a "::warning::" line on stderr names these changes)
# Empty sections are left out. Commits without a PR number go to "Other" without a warning.
# Issues are only fetched when the PR has no category label, or when it is a breaking change
# without a description paragraph (forgejo list).
#
# Usage: scripts/release_notes.sh <changes-file> <server> <repo> <token-env> <forgejo-out> <github-out>
#   changes-file  one change per line: short hash, the unit separator (0x1f), the subject
#   server        base URL of Forgejo, e.g. https://forgejo.example.org
#   repo          <owner>/<repo>
#   token-env     NAME of the environment variable holding the API token (never the token
#                 itself); empty or unset means anonymous requests
#   forgejo-out   file for the forgejo list: "* subject (hash)"
#   github-out    file for the github list: "* subject" without the PR number and hash, as the
#                 public repository has neither
#
# RELEASE_NOTES_CACHE names a directory with pr-<nr>.json and issue-<nr>.json (the API
# answers); when set, nothing is fetched and every lookup is logged to fetched.log in it.
# The tests use it. If the first 3 lookups all fail (API unreachable) or no pull request can be
# fetched at all, both outputs are the flat lists with a warning, the release never fails.
# Needs jq and curl. Exits 2 on a wrong call.

set -eu

# Prints the usage to stderr and stops.
#
# @return never, exits with status 2
usage() {
  echo "Usage: $0 <changes-file> <server> <repo> <token-env> <forgejo-out> <github-out>" >&2
  exit 2
}

[ "$#" -eq 6 ] || usage
changes_file=$1
server=${2%/}
repo=$3
token_env=$4
out_forgejo=$5
out_github=$6
[ -r "${changes_file}" ] || usage

token=""
if [ -n "${token_env}" ]; then
  token=$(printenv "${token_env}" || true)
fi

work=$(mktemp -d)
trap 'rm -rf "${work}"' EXIT
sep=$(printf '\037')

# Number of leading lookups that may all fail before the API counts as unreachable
give_up_after=3

# Category table: label, section heading, one per line in output order.
categories='Compat/Breaking|Breaking changes
Kind/Security|Security
Kind/Feature|Features
Kind/Enhancement|Enhancements
Kind/Bug|Bug fixes
Kind/Documentation|Documentation
Kind/Testing|Tests'

# Fetches one API object into a file; an empty file means "not available".
#
# @param $1 kind, "pr" or "issue"
# @param $2 number
# @return 0 if the object was stored, 1 otherwise
fetch() {
  out="${work}/$1-$2.json"
  if [ -n "${RELEASE_NOTES_CACHE:-}" ]; then
    echo "$1-$2" >> "${RELEASE_NOTES_CACHE}/fetched.log"
    [ -r "${RELEASE_NOTES_CACHE}/$1-$2.json" ] && cp "${RELEASE_NOTES_CACHE}/$1-$2.json" "${out}" && return 0
    : > "${out}"
    return 1
  fi
  case "$1" in pr) path=pulls ;; *) path=issues ;; esac
  # The token goes in through a config on stdin, never into the argument list; without a
  # token no header is sent
  if { [ -z "${token}" ] || printf 'header = "Authorization: token %s"\n' "${token}"; } \
    | curl --fail --silent --show-error --connect-timeout 5 --max-time 10 --config - \
      "${server}/api/v1/repos/${repo}/${path}/$2" > "${out}" 2> /dev/null; then
    return 0
  fi
  : > "${out}"
  return 1
}

# Prints the label names of the stored objects, one per line.
#
# @param $@ JSON files
# @return nothing, always 0
labels_of() {
  for f in "$@"; do
    [ -s "${f}" ] && jq -r '.labels[]?.name' "${f}"
  done
  return 0
}

# Prints the heading of the first category whose label is in the given list on stdin.
#
# @return the heading, or nothing if none matches
category_of() {
  labels=$(cat)
  echo "${categories}" | while IFS='|' read -r label heading; do
    if echo "${labels}" | grep -qxF "${label}"; then
      echo "${heading}"
      break
    fi
  done
}

# Prints the description paragraph for a breaking change: the one right below a "Warum"/"Why"
# heading if there is one, else the first real prose paragraph (no "Fixes #N" lines, no
# headings, no HTML comments). Joined to one line and capped at 400 characters.
#
# @param $1 JSON file with a "body" field
# @return the paragraph, or nothing
first_paragraph() {
  [ -s "$1" ] || return 0
  jq -r '
    def clean: split("\n")
      | map(select(test("^\\s*#+ ") | not)
            | select(test("^\\s*(Fixes|Refs|Closes|Resolves)\\s+#[0-9]+\\s*$"; "i") | not)
            | select(test("^\\s*<!--.*-->\\s*$") | not)
            | select(test("^\\s*$") | not))
      | join(" ");
    (.body // "") | gsub("\r"; "") | split("\n\n") as $p
    | ([range(0; $p | length) | select($p[.] | test("^\\s*#+ (Warum|Why)\\s*$"; "i"))] | first) as $why
    | (if $why != null then [$p[$why + 1:][] | clean] else [$p[] | clean] end)
    | map(select(length > 0)) | first // ""
    | if length > 400 then .[0:399] + "…" else . end' "$1"
}

# Appends one entry to the section file of its list and heading.
#
# @param $1 list, "f" (forgejo) or "g" (github)
# @param $2 heading
# @param $3 entry line
# @param $4 description paragraph, indented below the line when not empty
# @return nothing
add_entry() {
  file="${work}/section-$1-$(echo "$2" | tr -c 'A-Za-z\n' '_')"
  printf '%s\n' "$3" >> "${file}"
  if [ -n "$4" ]; then
    printf '  %s\n' "$4" >> "${file}"
  fi
}

# Writes the sections of one list in the fixed order.
#
# @param $1 list, "f" or "g"
# @return nothing
write_sections() {
  first=1
  for heading in $(echo "${categories}" | cut -d'|' -f2 | tr ' ' '_') Other; do
    name=$(echo "${heading}" | tr '_' ' ')
    file="${work}/section-$1-$(echo "${name}" | tr -c 'A-Za-z\n' '_')"
    [ -s "${file}" ] || continue
    [ "${first}" -eq 1 ] || echo
    first=0
    printf '### %s\n\n' "${name}"
    cat "${file}"
  done
}

attempted=0
fetched=0
give_up=0
flat_f="${work}/flat-f"
flat_g="${work}/flat-g"
: > "${flat_f}"
: > "${flat_g}"
unlabeled=""
failed=""

while IFS="${sep}" read -r hash subject || [ -n "${hash}${subject}" ]; do
  [ -n "${subject}" ] || continue
  pr=$(printf '%s' "${subject}" | sed -n 's/.* (#\([0-9][0-9]*\))$/\1/p')
  line_g="* $(printf '%s' "${subject}" | sed -E 's/ \(#[0-9]+\)$//')"
  if [ -n "${hash}" ]; then
    line_f="* ${subject} (${hash})"
  else
    line_f="* ${subject}"
  fi
  printf '%s\n' "${line_f}" >> "${flat_f}"
  printf '%s\n' "${line_g}" >> "${flat_g}"

  heading=""
  paragraph=""
  if [ -n "${pr}" ] && [ "${give_up}" -eq 0 ]; then
    attempted=$((attempted + 1))
    if fetch pr "${pr}"; then
      fetched=$((fetched + 1))
      heading=$(labels_of "${work}/pr-${pr}.json" | category_of)
      issues=$(jq -r '(.body // "") | scan("(?i)(?:fixes|refs|closes|resolves)\\s+#([0-9]+)") | .[0]' "${work}/pr-${pr}.json" | sort -un)
      issue_files=""
      need_paragraph=0
      [ "${heading}" = "Breaking changes" ] && [ -z "$(first_paragraph "${work}/pr-${pr}.json")" ] && need_paragraph=1
      # Issues are read only when they decide the category or supply a missing paragraph
      if [ -z "${heading}" ] || [ "${need_paragraph}" -eq 1 ]; then
        for n in ${issues}; do
          if ! fetch issue "${n}"; then
            failed="${failed}
  #${pr} ${subject} (issue #${n})"
          fi
          issue_files="${issue_files} ${work}/issue-${n}.json"
        done
        if [ -z "${heading}" ]; then
          # shellcheck disable=SC2086 # the file names contain no blanks
          heading=$(labels_of ${issue_files} | category_of)
        fi
      fi
      # Only the internal release gets the paragraph: the description is written for the team,
      # in German and may name internal things, the public GitHub release lists titles only (#659)
      if [ "${heading}" = "Breaking changes" ]; then
        paragraph=$(first_paragraph "${work}/pr-${pr}.json")
        if [ -z "${paragraph}" ]; then
          for f in ${issue_files}; do
            paragraph=$(first_paragraph "${f}")
            [ -z "${paragraph}" ] || break
          done
        fi
      fi
      # A failed issue lookup is reported as failed, not as a missing label
      if [ -z "${heading}" ] && ! printf '%s' "${failed}" | grep -qF "#${pr} ${subject} (issue"; then
        unlabeled="${unlabeled}
  #${pr} ${subject}"
      fi
    else
      failed="${failed}
  #${pr} ${subject}"
      # The API looks unreachable: stop asking, every further call would only wait for its timeout
      if [ "${fetched}" -eq 0 ] && [ "${attempted}" -ge "${give_up_after}" ]; then
        give_up=1
      fi
    fi
  elif [ -n "${pr}" ]; then
    failed="${failed}
  #${pr} ${subject}"
  fi
  add_entry f "${heading:-Other}" "${line_f}" "${paragraph}"
  add_entry g "${heading:-Other}" "${line_g}" ""
done < "${changes_file}"

# API unreachable: no lookup worked, so the grouping would put everything under "Other"
if [ "${attempted}" -gt 0 ] && [ "${fetched}" -eq 0 ]; then
  echo "::warning::release notes: no pull request could be fetched, using the flat list" >&2
  cp "${flat_f}" "${out_forgejo}"
  cp "${flat_g}" "${out_github}"
  exit 0
fi

if [ -n "${failed}" ]; then
  echo "::warning::release notes: lookups failed, affected changes are listed under Other (see log)" >&2
  printf '%s\n' "${failed}" | sed '/^$/d' >&2
fi
if [ -n "${unlabeled}" ]; then
  count=$(printf '%s\n' "${unlabeled}" | sed '/^$/d' | wc -l)
  echo "::warning::release notes: ${count} changes without category label, see log" >&2
  printf '%s\n' "${unlabeled}" | sed '/^$/d' >&2
fi

write_sections f > "${out_forgejo}"
write_sections g > "${out_github}"
