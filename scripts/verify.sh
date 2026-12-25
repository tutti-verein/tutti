#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# Verification before a change is handed over (#774).
#
#   sh scripts/verify.sh                full check: start the environment, make lint, whole test suite
#   sh scripts/verify.sh --quick        changed files only: ruff plus the tests that belong to them
#   sh scripts/verify.sh --quick --list print the selection and run nothing (tests/test_verify_script.py)
#
# The quick mode is what the stop hook of the engineering handbook runs after each answer (the marker
# below tells it so); the full suite runs in CI before every merge anyway. The quick mode never runs
# the whole suite (#847, the hook has an interactive time limit). Changes that can affect everything
# (test helpers, models, config, dependencies, see BROAD_PATTERNS) add a small fixed smoke set
# (smoke_tests: the test that compares the models with the migrations) to the tests mapped from the
# changed files. A changed model file also selects all tests of its module (model_module), which can be
# many files (e.g. ausschuss) and is intended. The selection stays small on purpose;
# the full run (no --quick) and CI are the safety net.
#
# Environment:
#   VERIFY_WORKERS      number of pytest-xdist workers; default: up to 8 CPUs, at most 2 when
#                       TEST_DATABASE_URL is set (session container with 2 CPUs)
#   TEST_DATABASE_URL   if set, the services are not started (database and Docker come from outside)
#
# stop-verify: quick
set -eu

# Test files that guard cross-cutting behaviour; selected for the matching kind of change
TENANT_ISOLATION_TESTS="tests/test_tenant_isolation.py tests/test_api_isolation.py"
# Source file names too generic to say anything about the tests that cover them
GENERIC_STEMS="routes service models schemas pages utils helpers"
# Changes to these paths (case patterns) can affect any test, so the quick mode adds the smoke set
BROAD_PATTERNS="tests/conftest.py tests/factories.py tests/helpers.py tests/api_helpers.py tests/isolation_samples.py pyproject.toml uv.lock src/tutti/models/* src/tutti/main.py src/tutti/config.py src/tutti/permissions* src/tutti/errors*"


# Prints the number of pytest-xdist workers: VERIFY_WORKERS if set, otherwise the CPU count,
# at most 8 (at most 2 when TEST_DATABASE_URL is set, i.e. in the session container).
# Output: one integer
# Returns: 2 if VERIFY_WORKERS is not a positive integer
worker_count() {
  if [ -n "${VERIFY_WORKERS:-}" ]; then
    case "$VERIFY_WORKERS" in
      *[!0-9]* | 0*)
        echo "VERIFY_WORKERS must be a positive integer, got: $VERIFY_WORKERS" >&2
        return 2
        ;;
    esac
    echo "$VERIFY_WORKERS"
    return 0
  fi
  limit=8
  if [ -n "${TEST_DATABASE_URL:-}" ]; then
    limit=2
  fi
  count="$(getconf _NPROCESSORS_ONLN 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo 2)"
  if [ "$count" -gt "$limit" ]; then
    count="$limit"
  fi
  echo "$count"
  return 0
}

# Starts the Postgres of this worktree's environment (scripts/dev-env.sh), unless it comes from
# outside (TEST_DATABASE_URL set) or Docker is missing; in both cases a note on stderr says why nothing was started.
start_services() {
  if [ -n "${TEST_DATABASE_URL:-}" ]; then
    echo "verify: TEST_DATABASE_URL is set, not starting services" >&2
    return 0
  fi
  if ! command -v docker >/dev/null 2>&1; then
    echo "verify: docker not found, not starting services" >&2
    return 0
  fi
  make services
  # The environment of this worktree: its Postgres port and test database name (#768)
  if [ -f scripts/dev-env.sh ]; then
    eval "$(cat ".data/$(sh scripts/dev-env.sh name)/env")"
  fi
  return 0
}

# Prints the files changed against origin/develop, in the work tree and untracked, one per line,
# sorted and without duplicates. Deleted files are included (their tests still belong to the change).
# Paths with a line break are not supported.
changed_files() {
  {
    if git rev-parse --verify -q origin/develop >/dev/null; then
      git -c core.quotePath=false diff --name-only origin/develop...HEAD
    else
      echo "verify: origin/develop is missing, only work tree changes are considered (git fetch origin develop)" >&2
    fi
    git -c core.quotePath=false diff --name-only HEAD
    git -c core.quotePath=false ls-files --others --exclude-standard
  } | sort -u
  return 0
}

# Prints the first path that adds the smoke set to the quick selection (see BROAD_PATTERNS), nothing if there is none.
# Arguments: $1 file with the changed paths, one per line
broad_change() {
  # Globbing off: the unquoted pattern list must not expand against existing files in the work tree
  # (a deleted model file would otherwise not match src/tutti/models/* if a sibling exists).
  set -f
  while IFS= read -r path; do
    # shellcheck disable=SC2086
    for pattern in $BROAD_PATTERNS; do
      # shellcheck disable=SC2254
      case "$path" in
        $pattern)
          set +f
          echo "$path"
          return 0
          ;;
      esac
    done
  done <"$1"
  set +f
  return 0
}

# Prints the module (directory name under src/tutti/modules/) a model file belongs to, nothing if unknown.
# Arguments: $1 file name of the model without .py
model_module() {
  case "$1" in
    committee) echo ausschuss ;;
    import_job) echo importer ;;
    inventory | loan | loan_terms) echo inventar ;;
    catalog | setlist | folder_export) echo noten ;;
    planning) echo organisation ;;
  esac
  return 0
}

# Prints the test file patterns of a module under src/tutti/modules/, space separated.
# Arguments: $1 module directory name
module_patterns() {
  case "$1" in
    ausschuss) echo "tests/test_ausschuss*.py tests/test_committee*.py" ;;
    importer) echo "tests/test_import_*.py" ;;
    inventar) echo "tests/test_inventar_*.py tests/test_stock_import*.py" ;;
    noten) echo "tests/test_score_*.py tests/test_setlist*.py tests/test_folder_*.py tests/test_piece_*.py tests/test_repertoire*.py tests/test_my_folder*.py tests/test_api_noten*.py" ;;
    organisation) echo "tests/test_organisation_*.py" ;;
  esac
  return 0
}

# Prints the smoke tests added after a broad change: the test file that compares models and migrations.
# Found by its test name, like in tests_for_path, so a rename of the file does not hide it.
smoke_tests() {
  grep -l "def test_models_match_the_migrations" tests/*.py 2>/dev/null || true
  return 0
}

# Prints every path the glob patterns expand to; a pattern without match is printed as it is
# (the caller filters by existence).
# Arguments: one or more glob patterns without spaces
expand_patterns() {
  for pattern in "$@"; do
    # shellcheck disable=SC2086
    for match in $pattern; do
      echo "$match"
    done
  done
  return 0
}

# Prints the candidate tests for one changed path, one per line, existing or not.
# Arguments: $1 changed path
tests_for_path() {
  path="$1"
  case "$path" in
    tests/test_*.py)
      echo "$path"
      ;;
    scripts/verify.sh)
      echo tests/test_verify_script.py
      ;;
    src/tutti/modules/*/*)
      module="${path#src/tutti/modules/}"
      module="${module%%/*}"
      # shellcheck disable=SC2046
      expand_patterns $(module_patterns "$module")
      ;;
    src/tutti/models/*.py)
      module="$(model_module "$(basename "$path" .py)")"
      if [ -n "$module" ]; then
        # shellcheck disable=SC2046
        expand_patterns $(module_patterns "$module")
      fi
      ;;
    src/tutti/templates/* | src/tutti/static/*)
      expand_patterns "tests/test_templating*.py" "tests/test_plain_pages*.py" \
        "tests/test_stylesheets*.py" "tests/test_layout_css*.py"
      ;;
    src/tutti/locale/*)
      expand_patterns "tests/test_i18n*.py"
      ;;
    compose*.yaml | */compose*.yaml | .env.example | */.env.example)
      echo tests/test_compose_env.py
      ;;
    alembic/versions/*)
      expand_patterns "tests/test_migration_*.py"
      grep -l "def test_models_match_the_migrations" tests/*.py 2>/dev/null || true
      echo "$TENANT_ISOLATION_TESTS" | tr ' ' '\n'
      ;;
    docs/api/* | docs/en/api/*)
      printf "%s\n" tests/test_api_docs.py tests/test_api_contract.py
      ;;
  esac
  case "$path" in
    src/tutti/*.py)
      # test_<stem>* for the file name, test_<package>* for files in a package
      stem="$(basename "$path" .py)"
      if [ "$stem" != "__init__" ] && ! echo " $GENERIC_STEMS " | grep -q " $stem "; then
        expand_patterns "tests/test_${stem}*.py"
      fi
      package="${path#src/tutti/}"
      if [ "$package" != "${package#*/}" ] && [ "${package%%/*}" != "modules" ]; then
        expand_patterns "tests/test_${package%%/*}*.py"
      fi
      ;;
  esac
  case "$path" in
    src/tutti/api/* | docs/api/* | docs/en/api/*)
      printf "%s\n" tests/test_api_docs.py tests/test_api_contract.py
      ;;
    src/tutti/access.py)
      grep -l "def test_models_match_the_migrations" tests/*.py 2>/dev/null || true
      echo "$TENANT_ISOLATION_TESTS" | tr ' ' '\n'
      ;;
    docs/*)
      echo tests/test_docs_english.py
      echo tests/test_public_tree.py
      ;;
  esac
  return 0
}

# Prints the existing tests that belong to the changed files, one per line, sorted and without
# duplicates. Files below src/tutti/ without any test get a note on stderr.
# Arguments: $1 file with the changed paths, one per line
select_tests() {
  candidates_file="$(mktemp)"
  while IFS= read -r path; do
    tests_for_path "$path" | sort -u >"$candidates_file"
    found=""
    while IFS= read -r candidate; do
      if [ -f "$candidate" ]; then
        found="yes"
        echo "$candidate"
      fi
    done <"$candidates_file"
    case "$path" in
      src/tutti/*)
        if [ -z "$found" ]; then
          echo "verify: no matching tests for $path, run the full suite before the PR" >&2
        fi
        ;;
    esac
  done <"$1" | sort -u
  rm -f "$candidates_file"
  return 0
}

# Prints the existing Python files among the changed paths, one per line.
# Arguments: $1 file with the changed paths, one per line
existing_python_files() {
  while IFS= read -r path; do
    case "$path" in
      *.py)
        if [ -f "$path" ]; then
          echo "$path"
        fi
        ;;
    esac
  done <"$1"
  return 0
}

# Runs a command with the lines of a file appended as arguments, so paths with spaces stay intact.
# Arguments: $1 file with one argument per line, then the command and its leading arguments
run_on_lines() {
  list_file="$1"
  shift
  while IFS= read -r line; do
    set -- "$@" "$line"
  done <"$list_file"
  "$@"
  return 0
}

# Quick mode: ruff on the changed Python files and pytest on the selected tests. After a broad change
# the smoke set (smoke_tests) is added to the selection; the whole suite is never run here.
# Arguments: $1 "list" to only print the selection
run_quick() {
  list_only="$1"
  work_dir="$(mktemp -d)"
  trap 'rm -rf "$work_dir"' EXIT
  changed_files >"$work_dir/changed"
  broad="$(broad_change "$work_dir/changed")"
  existing_python_files "$work_dir/changed" >"$work_dir/python"
  if [ -n "$broad" ] && [ -z "$(smoke_tests)" ]; then
    echo "verify: broad change ($broad) but no smoke test found (test_models_match_the_migrations), run the full suite before the PR" >&2
  fi
  {
    select_tests "$work_dir/changed"
    if [ -n "$broad" ]; then
      smoke_tests
    fi
  } | sort -u >"$work_dir/tests"
  test_count="$(wc -l <"$work_dir/tests" | tr -d ' ')"

  echo "verify --quick: $(wc -l <"$work_dir/changed" | tr -d ' ') changed files"
  if [ "$test_count" -eq 0 ]; then
    echo "Tests: none selected, lint only"
  else
    if [ -n "$broad" ]; then
      echo "Tests ($test_count, broad change: $broad, smoke set added):"
    else
      echo "Tests ($test_count):"
    fi
    sed 's/^/  /' "$work_dir/tests"
  fi
  workers="$(worker_count)"
  if [ "$test_count" -gt 0 ]; then
    echo "Workers: $workers"
  fi
  if [ "$list_only" = "list" ]; then
    return 0
  fi

  if [ "$test_count" -gt 0 ]; then
    start_services
  else
    echo "verify: no tests selected, not starting services" >&2
  fi
  if [ -s "$work_dir/python" ]; then
    # Same checks as scripts/lint.sh, without the license scan of all dependencies (too slow here)
    run_on_lines "$work_dir/python" uv run ruff check
    run_on_lines "$work_dir/python" uv run ruff format --check
  fi
  if [ "$test_count" -eq 0 ]; then
    return 0
  fi
  if [ "$test_count" -gt 3 ]; then
    run_on_lines "$work_dir/tests" uv run pytest -q -n "$workers"
  else
    run_on_lines "$work_dir/tests" uv run pytest -q
  fi
  return 0
}

# Full mode: services, complete lint and the whole suite, as CI does.
run_full() {
  workers="$(worker_count)"
  start_services
  make lint
  uv run pytest -q -n "$workers"
  return 0
}

# Entry point: parses the arguments and runs the quick or the full check.
# Arguments: [--quick [--list]]
# Returns: 2 on a usage error (unknown argument, --list without --quick), otherwise the exit code of
# the first failing check (the script stops at it, set -e)
main() {
  quick=0
  list_only=run
  for argument in "$@"; do
    case "$argument" in
      --quick) quick=1 ;;
      --list) list_only=list ;;
      *)
        echo "usage: sh scripts/verify.sh [--quick [--list]]" >&2
        return 2
        ;;
    esac
  done
  if [ "$quick" -eq 0 ] && [ "$list_only" = "list" ]; then
    echo "usage: --list needs --quick" >&2
    return 2
  fi
  cd "$(git rev-parse --show-toplevel)"
  if [ "$quick" -eq 1 ]; then
    run_quick "$list_only"
    return 0
  fi
  run_full
  return 0
}

main "$@"
