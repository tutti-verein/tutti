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
# A subject without the number (somebody edited it when merging by hand) is looked up by its commit,
# the server knows the pull request (#1335).
# Empty sections are left out. Commits without a pull request go to "Other" without a warning.
# Issues are only fetched when the PR has no category label, or when it is a breaking change
# without a description paragraph (forgejo list).
#
# Highlights: a pull request whose description has a section "## Release-Notes" (German, text up
# to the next "## " or "# " heading, a "---" line or the footer "🤖 Generated with") gets its own
# section "### ✨ Neu: <PR title>" before all categories in the Forgejo list. The GitHub list (public,
# English, also shown on the website) takes the section "## Release notes (English)" instead and
# writes "### ✨ New: <PR title>"; without it the PR has no GitHub highlight and a "::warning::"
# names it (#882). Pull requests that target a "module/<name>" branch give no highlight, only the
# module pull request itself does. A new module or a bigger change is visible at the top. This covers
# the squash commits of the changes file and the merge commits of RELEASE_NOTES_MERGES (below):
# a module is merged with a merge commit, which "git log --no-merges" does not list. The merge
# commit subject is "Merge pull request '<title>' (#<nr>) from <head> into <base>", other subjects
# are looked up by their commit; merges without a pull request and merges from "develop" or "main"
# (release merges) are ignored. A
# highlight is no change of its own: the PRs of a module still appear in their categories, and
# the highlight is not in the categories file (build_info.json lists commits only; the
# --categorize-body and --changes-body forms skip both "Neu" and "New" sections). The github
# text drops "#<nr>" references and links to the Forgejo server, it is public. HTML comments are removed from the text,
# headings inside it become bold lines.
#
# Each section heading starts with an icon ("### 🐛 Bug fixes", #747); the app shows the same
# icon per key. Headings without icon (earlier releases, bodies of public release commits)
# are still recognised by --categorize-body.
#
# Each category also has a stable key (breaking, security, feature, enhancement, bug,
# documentation, testing, other) for the machine-readable output below; the app stores the key
# in build_info.json (#682), never the heading. The table "categories" is the only place that
# knows labels, keys, headings and icons; tutti.build_info keeps the order of the keys and the
# icon per key, and tests/test_build_info.py compares both with this table.
#
# Usage: scripts/release_notes.sh <changes-file> <server> <repo> <token-env> <forgejo-out> <github-out> [<categories-out>]
#   changes-file  one change per line: short hash, the unit separator (0x1f), the subject
#   server        base URL of Forgejo, e.g. https://forgejo.example.org
#   repo          <owner>/<repo>
#   token-env     NAME of the environment variable holding the API token (never the token
#                 itself); empty or unset means anonymous requests
#   forgejo-out   file for the forgejo list: "* subject (hash)"
#   github-out    file for the github list: "* subject" without the PR number and hash, as the
#                 public repository has neither
#   categories-out optional, for scripts/build_info.sh: one change per line, "<key>", the
#                 unit separator, "<hash>", the unit separator, "<subject>" (subject as in the
#                 changes file). Written only when the grouping worked; in the flat fallback the
#                 file is not created, so the app then shows a flat list.
#
# Second form, for the public GitHub release (.github/workflows/release.yaml), which has no
# Forgejo labels but the release commit body written from the github list:
#   scripts/release_notes.sh --categorize-body <body-file> <categories-out>
#   body-file     text with "### <heading>" lines (with or without the icon) and "* <subject>"
#                 lines below them
#   categories-out as above, with an empty hash; a heading that is not in the table gives "other",
#                 lines before the first heading give no category (key empty)
# Third form, same workflow: the changes file for scripts/build_info.sh from the same body.
#   scripts/release_notes.sh --changes-body <body-file> <changes-out>
#   changes-out   one change per "* <subject>" line: an empty hash, the unit separator, the
#                 subject. Bullet points inside a highlight section ("### ✨ Neu/New") are
#                 text, not changes, and are skipped. build_info.sh matches the changes file
#                 and the categories file by subject, not by line.
#
# RELEASE_NOTES_MERGES optionally names a file in the format of the changes file with the merge
# commits of the range ("git log --merges --pretty=format:'%h%x1f%s'"); only their pull requests
# are looked at, for the highlights above.
#
# RELEASE_NOTES_CACHE names a directory with pr-<nr>.json, issue-<nr>.json and commit-<hash>.json
# (the API answers, the last one with the pull request of a commit); when set, nothing is fetched
# and every lookup of a pull request or an issue is logged to fetched.log in it.
# The tests use it. If the first 3 lookups all fail (API unreachable) or no pull request can be
# fetched at all, both outputs are the flat lists with a warning, the release never fails.
# Needs jq and curl. Exits 2 on a wrong call.

set -eu

# Category table: label, key, section heading, icon, one per line in output order. The last row
# has no label: it is the fallback for changes without a category label and is never matched.
categories='Compat/Breaking|breaking|Breaking changes|🚨
Kind/Security|security|Security|🔒
Kind/Feature|feature|Features|🚀
Kind/Enhancement|enhancement|Enhancements|🌟
Kind/Bug|bug|Bug fixes|🐛
Kind/Documentation|documentation|Documentation|📚
Kind/Testing|testing|Tests|🧪
|other|Other|🔧'

# Prints the usage to stderr and stops.
#
# @return never, exits with status 2
usage() {
  echo "Usage: $0 <changes-file> <server> <repo> <token-env> <forgejo-out> <github-out> [<categories-out>]" >&2
  echo "       $0 --categorize-body <body-file> <categories-out>" >&2
  echo "       $0 --changes-body <body-file> <changes-out>" >&2
  exit 2
}

# Prints the key of a section heading, "other" for a heading that is not in the table. The
# heading may carry its icon ("🐛 Bug fixes") or not (releases before #747).
#
# @param $1 heading, e.g. "Bug fixes" or "🐛 Bug fixes"
# @return the key, e.g. "bug"
key_of_heading() {
  key=$(echo "${categories}" | while IFS='|' read -r _ key_name heading icon; do
    if [ "${heading}" = "$1" ] || [ "${icon} ${heading}" = "$1" ]; then
      echo "${key_name}"
      break
    fi
  done)
  echo "${key:-other}"
}

# Reads the body of a public release commit and writes the categories file from its headings.
#
# @param $1 body file with "### <heading>" and "* <subject>" lines
# @param $2 categories file to write
# @return nothing
categorize_body() {
  [ -r "$1" ] || usage
  : > "$2"
  key=""
  while IFS= read -r line || [ -n "${line}" ]; do
    case "${line}" in
      "### ✨ Neu: "* | "### ✨ New: "*) key="" ;;
      "### "*) key=$(key_of_heading "${line#\#\#\# }") ;;
      "* "*) [ -z "${key}" ] || printf '%s\037\037%s\n' "${key}" "${line#\* }" >> "$2" ;;
    esac
  done < "$1"
}

# Reads the body of a public release commit and writes the changes file from its "* " lines,
# except those inside a highlight section, whose bullet points are free text (#882).
#
# @param $1 body file
# @param $2 changes file to write
# @return nothing
changes_of_body() {
  [ -r "$1" ] || usage
  : > "$2"
  in_highlight=0
  while IFS= read -r line || [ -n "${line}" ]; do
    case "${line}" in
      "### ✨ Neu: "* | "### ✨ New: "*) in_highlight=1 ;;
      "### "*) in_highlight=0 ;;
      "* "*) [ "${in_highlight}" -eq 1 ] || printf '\037%s\n' "${line#\* }" >> "$2" ;;
    esac
  done < "$1"
}

if [ "${1:-}" = "--changes-body" ]; then
  [ "$#" -eq 3 ] || usage
  changes_of_body "$2" "$3"
  exit 0
fi

if [ "${1:-}" = "--categorize-body" ]; then
  [ "$#" -eq 3 ] || usage
  categorize_body "$2" "$3"
  exit 0
fi

[ "$#" -eq 6 ] || [ "$#" -eq 7 ] || usage
changes_file=$1
server=${2%/}
repo=$3
token_env=$4
out_forgejo=$5
out_github=$6
out_categories=${7:-}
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

# Prints the number of the pull request a commit came with, for a subject that does not name it.
# The API wants the full hash, so this needs the checkout of the release build. After
# ${give_up_after} attempts without any answer it stops asking, each would wait for its timeout.
#
# @param $1 short commit hash
# @return the number, or nothing if the server knows none or cannot be asked; always 0
pr_of_commit() {
  [ -n "$1" ] || return 0
  if [ -n "${RELEASE_NOTES_CACHE:-}" ]; then
    [ ! -r "${RELEASE_NOTES_CACHE}/commit-$1.json" ] || jq -r '.number // empty' "${RELEASE_NOTES_CACHE}/commit-$1.json"
    return 0
  fi
  # One line per attempt without an answer; a file, as the caller runs this in a subshell
  unanswered="${work}/commits-unanswered"
  if [ -r "${unanswered}" ] && [ "$(wc -l < "${unanswered}")" -ge "${give_up_after}" ]; then
    return 0
  fi
  full=$(git rev-parse --verify --quiet "$1^{commit}" 2> /dev/null) || return 0
  status=0
  { [ -z "${token}" ] || printf 'header = "Authorization: token %s"\n' "${token}"; } \
    | curl --fail --silent --connect-timeout 5 --max-time 10 --config - \
      "${server}/api/v1/repos/${repo}/commits/${full}/pull" > "${work}/commit.json" 2> /dev/null || status=$?
  case "${status}" in
    0) jq -r '.number // empty' "${work}/commit.json" 2> /dev/null || true ;;
    # An HTTP error, usually the 404 of a commit without a pull request
    22) ;;
    *) echo "$1" >> "${unanswered}" ;;
  esac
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
  echo "${categories}" | while IFS='|' read -r label _ heading _; do
    if [ -n "${label}" ] && echo "${labels}" | grep -qxF "${label}"; then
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

# Prints the icon of a section heading.
#
# @param $1 heading, e.g. "Bug fixes"
# @return the icon, e.g. "🐛"
icon_of_heading() {
  echo "${categories}" | while IFS='|' read -r _ _ heading icon; do
    if [ "${heading}" = "$1" ]; then
      echo "${icon}"
      break
    fi
  done
}

# Prints the text of a release notes section of a pull request: "## Release-Notes" (German,
# for the Forgejo list) or "## Release notes (English)" (for the GitHub list and the website).
# The text ends at the next "## " or "# " heading, at a "---" line or at the footer line
# "🤖 Generated with ..."; those lines are not part of it. HTML comments are removed, blank lines
# at both ends too, headings become bold lines. The two heading patterns exclude each other
# (hyphen versus blank and "(English)").
#
# @param $1 JSON file with a "body" field
# @param $2 language, "de" or "en"
# @return the text, or nothing
release_notes_text() {
  [ -s "$1" ] || return 0
  if [ "$2" = "en" ]; then
    start='^##[ \t]+[Rr]elease[ \t]+[Nn]otes[ \t]*\\([Ee]nglish\\)[ \t]*$'
  else
    start='^##[ \t]+[Rr]elease-[Nn]otes[ \t]*$'
  fi
  jq -r '(.body // "") | gsub("\r"; "") | gsub("<!--[\\s\\S]*?-->"; "")' "$1" | awk -v start="${start}" '
    $0 ~ start { on = 1; next }
    on && (/^## / || /^# / || /^---[ \t]*$/ || /^🤖 Generated with/) { exit }
    on {
      if ($0 ~ /^#+ /) { sub(/^#+ +/, ""); $0 = "**" $0 "**" }
      a[++n] = $0
    }
    END {
      s = 1; e = n
      while (s <= e && a[s] ~ /^[ \t]*$/) s++
      while (e >= s && a[e] ~ /^[ \t]*$/) e--
      for (i = s; i <= e; i++) print a[i]
    }'
}

# Removes what only makes sense on Forgejo from a text: links to the server, "#<nr>" references
# and "Fixes #<nr>" lines. Reads stdin, writes stdout.
#
# @return the cleaned text
public_text() {
  sed -E \
    -e "s|\[([^]]*)\]\(${server}[^)]*\)|\1|g" \
    -e "s|${server}[^[:space:])>]*||g" \
    -e '/^[[:space:]]*([Ff][Ii][Xx][Ee][Ss]|[Rr][Ee][Ff][Ss]|[Cc][Ll][Oo][Ss][Ee][Ss]|[Rr][Ee][Ss][Oo][Ll][Vv][Ee][Ss])[[:space:]]+#[0-9]+[[:space:]]*$/d' \
    -e 's/ ?\(#[0-9]+\)//g' \
    -e 's/ ?#[0-9]+//g' \
    -e 's/[[:space:]]+$//'
}

highlight_count=0
# Pull requests with a German section but without the English one (warning at the end)
missing_english=""

# Stores the highlights of a pull request. The Forgejo list takes the German section
# "## Release-Notes" ("### ✨ Neu: <title>"), the GitHub list the English section
# "## Release notes (English)" ("### ✨ New: <title>"). A pull request that targets a module
# branch ("module/<name>") gives none: only the module pull request itself counts. A German
# section without the English one gives no GitHub highlight and a warning.
#
# @param $1 pull request title (a conventional "type: " prefix is dropped)
# @param $2 JSON file of the pull request
# @param $3 pull request number, for the warning
# @return nothing
add_highlight() {
  case "$(jq -r '.base.ref // ""' "$2" 2> /dev/null || true)" in module/*) return 0 ;; esac
  text_de=$(release_notes_text "$2" de)
  text_en=$(release_notes_text "$2" en)
  if [ -n "${text_de}" ] && [ -z "${text_en}" ]; then
    missing_english="${missing_english}
  #$3 $1"
  fi
  [ -n "${text_de}${text_en}" ] || return 0
  title=$(printf '%s' "$1" | sed -E 's/^[a-z]+(\([^)]*\))?: //')
  highlight_count=$((highlight_count + 1))
  n=$(printf '%03d' "${highlight_count}")
  if [ -n "${text_de}" ]; then
    printf '### ✨ Neu: %s\n\n%s\n' "${title}" "${text_de}" > "${work}/hl-f-${n}"
  fi
  if [ -n "${text_en}" ]; then
    printf '### ✨ New: %s\n\n%s\n' "${title}" "$(printf '%s\n' "${text_en}" | public_text)" > "${work}/hl-g-${n}"
  fi
}

# Writes the highlights of one list, each followed by a blank line.
#
# @param $1 list, "f" or "g"
# @return nothing
write_highlights() {
  for file in "${work}"/hl-"$1"-*; do
    [ -f "${file}" ] || continue
    cat "${file}"
    echo
  done
}

# Writes the sections of one list in the fixed order.
#
# @param $1 list, "f" or "g"
# @return nothing
write_sections() {
  first=1
  for heading in $(echo "${categories}" | cut -d'|' -f3 | tr ' ' '_'); do
    name=$(echo "${heading}" | tr '_' ' ')
    file="${work}/section-$1-$(echo "${name}" | tr -c 'A-Za-z\n' '_')"
    [ -s "${file}" ] || continue
    [ "${first}" -eq 1 ] || echo
    first=0
    printf '### %s %s\n\n' "$(icon_of_heading "${name}")" "${name}"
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
: > "${work}/categories"
unlabeled=""
failed=""

while IFS="${sep}" read -r hash subject || [ -n "${hash}${subject}" ]; do
  [ -n "${subject}" ] || continue
  pr=$(printf '%s' "${subject}" | sed -n 's/.* (#\([0-9][0-9]*\))$/\1/p')
  if [ -z "${pr}" ] && [ "${give_up}" -eq 0 ]; then
    pr=$(pr_of_commit "${hash}")
  fi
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
      add_highlight "$(printf '%s' "${subject}" | sed -E 's/ \(#[0-9]+\)$//')" "${work}/pr-${pr}.json" "${pr}"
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
  printf '%s\037%s\037%s\n' "$(key_of_heading "${heading:-Other}")" "${hash}" "${subject}" >> "${work}/categories"
  add_entry f "${heading:-Other}" "${line_f}" "${paragraph}"
  add_entry g "${heading:-Other}" "${line_g}" ""
done < "${changes_file}"

# Merge commits (modules): only their descriptions matter, for the highlights. A failed lookup
# is skipped without a warning, the pull request is not a change of the list anyway.
if [ -n "${RELEASE_NOTES_MERGES:-}" ] && [ -r "${RELEASE_NOTES_MERGES}" ] && [ "${give_up}" -eq 0 ]; then
  while IFS="${sep}" read -r hash subject || [ -n "${subject}" ]; do
    merged=$(printf '%s' "${subject}" | sed -n "s/^Merge pull request '.*' (#\([0-9][0-9]*\)) from \([^ ]*\) into .*/\1 \2/p")
    if [ -n "${merged}" ]; then
      pr=${merged% *}
      head_branch=${merged#* }
      case "${head_branch}" in develop | main) continue ;; esac
    else
      pr=$(pr_of_commit "${hash}")
      [ -n "${pr}" ] || continue
    fi
    if fetch pr "${pr}"; then
      case "$(jq -r '.head.ref // ""' "${work}/pr-${pr}.json")" in develop | main) continue ;; esac
      add_highlight "$(jq -r '.title // ""' "${work}/pr-${pr}.json")" "${work}/pr-${pr}.json" "${pr}"
    fi
  done < "${RELEASE_NOTES_MERGES}"
fi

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
if [ -n "${missing_english}" ]; then
  echo "::warning::release notes: no English section \"## Release notes (English)\", no GitHub highlight for:" >&2
  printf '%s\n' "${missing_english}" | sed '/^$/d' >&2
fi
if [ -n "${unlabeled}" ]; then
  # BSD wc pads the number with blanks, tr keeps the warning the same on macOS and Linux
  count=$(printf '%s\n' "${unlabeled}" | sed '/^$/d' | wc -l | tr -d ' ')
  echo "::warning::release notes: ${count} changes without category label, see log" >&2
  printf '%s\n' "${unlabeled}" | sed '/^$/d' >&2
fi

{ write_highlights f; write_sections f; } > "${out_forgejo}"
{ write_highlights g; write_sections g; } > "${out_github}"
if [ -n "${out_categories}" ]; then
  cp "${work}/categories" "${out_categories}"
fi
