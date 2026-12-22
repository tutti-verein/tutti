#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# One isolated development environment per worktree (#768): its own Postgres in its own Compose
# project (own network, own data under .data/<env>/), a free host port for Postgres, a free port
# for the app, and a database name for the tests that carries the environment name. Only the
# identity provider (Dex) is shared: one stack "tutti-dex" on port 5556 that every environment
# logs in through.
#
# Usage: sh scripts/dev-env.sh <command> [args]
#   name         print the name of the environment (TUTTI_ENV, else the folder name of the worktree)
#   up           start Dex (if needed) and this environment's Postgres, write .data/<env>/env
#   env          like "up", then print the settings as "export NAME=value" lines (for eval)
#   run CMD...   like "up", then run CMD with DATABASE_URL, TEST_DATABASE_URL, BASE_URL, APP_PORT, ...
#   down         stop this environment's Postgres (data stays)
#   clean        stop it and delete its data under .data/<env>/
#   dex          start only the shared Dex
#   dex-down     stop the shared Dex (affects every environment)
#
# Environment: TUTTI_ENV overrides the name. Values for the database (POSTGRES_DB/USER/PASSWORD)
# come from .env and .env.local like for Compose. The app ports are 8000-8019, the redirect URIs
# of the test client in dev/dex.yaml list the same range; tests/test_dev_env.py keeps both in step.
#
# Exit status: 0 on success, 1 on a missing prerequisite or failed Docker call.

set -eu

cd "$(dirname "$0")/.."

# First and last port the app of an environment may use; keep in step with dev/dex.yaml
APP_PORT_FIRST=8000
APP_PORT_LAST=8019

# Prints the environment name: lower case letters, digits and dashes only.
# Arguments: none (reads TUTTI_ENV and the current folder)
env_name() {
  raw="${TUTTI_ENV:-$(basename "$PWD")}"
  name="$(printf '%s' "$raw" | tr 'A-Z' 'a-z' | sed 's/[^a-z0-9-]/-/g; s/^-*//; s/-*$//')"
  if [ -z "$name" ]; then
    echo "dev-env: cannot derive an environment name from '$raw', set TUTTI_ENV" >&2
    return 1
  fi
  echo "$name"
  return 0
}

NAME="$(env_name)"
PROJECT="tutti-$NAME"
STATE=".data/$NAME"
# Postgres names have no dashes in the habit of this project
DB_SUFFIX="$(printf '%s' "$NAME" | tr '-' '_')"

# Runs Docker Compose for this environment: own project name, own data folders.
# Arguments: the Compose arguments
compose() {
  TUTTI_DB_DIR="./$STATE/pgdata" TUTTI_DATA_DIR="./$STATE/pdfs" \
    docker compose -p "$PROJECT" -f compose.yaml -f compose.dev.yaml "$@"
  return $?
}

# Prints a value of .env / .env.local (the latter wins), nothing if the key is missing.
# Arguments: $1 key
dotenv() {
  sed -n "s/^$1=//p" .env .env.local 2>/dev/null | tail -n 1
  return 0
}

# Succeeds when something listens on the port of localhost.
# Arguments: $1 port
port_busy() {
  nc -z 127.0.0.1 "$1" >/dev/null 2>&1
  return $?
}

# Prints a free app port of the range, the one used last if it is still free.
# Arguments: none
pick_app_port() {
  if [ -f "$STATE/app-port" ]; then
    last="$(cat "$STATE/app-port")"
    if ! port_busy "$last"; then
      echo "$last"
      return 0
    fi
  fi
  port="$APP_PORT_FIRST"
  while [ "$port" -le "$APP_PORT_LAST" ]; do
    if ! port_busy "$port"; then
      echo "$port"
      return 0
    fi
    port=$((port + 1))
  done
  echo "dev-env: no free app port between $APP_PORT_FIRST and $APP_PORT_LAST" >&2
  return 1
}

# Starts the shared Dex stack; a running one is left alone (no recreate: Dex keeps its sessions and
# keys in memory, and a recreate from another worktree would drop them). A changed dev/dex.yaml
# takes effect after "dex-down".
# Arguments: none
start_dex() {
  if [ -n "$(docker compose -f compose.dex.yaml ps -q --status running dex)" ]; then
    return 0
  fi
  # Environments starting at the same time would all run "up" and collide on the fixed container
  # name. mkdir is atomic and available everywhere (flock is not on macOS), so it serves as lock.
  lock_dir="${TMPDIR:-/tmp}/tutti-dex-start.lock"
  waited=0
  until mkdir "$lock_dir" 2>/dev/null; do
    # a lock older than two minutes is left over from an aborted run
    if [ -n "$(find "$lock_dir" -maxdepth 0 -mmin +2 2>/dev/null)" ]; then
      rmdir "$lock_dir" 2>/dev/null
    fi
    waited=$((waited + 1))
    if [ "$waited" -gt 120 ]; then
      echo "dev-env: waiting for another environment to start Dex timed out" >&2
      return 1
    fi
    sleep 1
  done
  start_status=0
  # another environment may have finished while this one waited for the lock
  if [ -z "$(docker compose -f compose.dex.yaml ps -q --status running dex)" ]; then
    docker compose -f compose.dex.yaml up -d --wait --no-recreate
    start_status=$?
  fi
  rmdir "$lock_dir"
  return "$start_status"
}

# Starts Postgres of this environment and writes .data/<env>/env with the settings.
# Arguments: none
start_environment() {
  if ! command -v docker >/dev/null 2>&1; then
    echo "dev-env: docker not found" >&2
    return 1
  fi
  if ! command -v nc >/dev/null 2>&1; then
    echo "dev-env: nc not found, it is needed to find a free port" >&2
    return 1
  fi
  if [ ! -f .env ]; then
    echo "dev-env: .env is missing, copy .env.example to .env first" >&2
    return 1
  fi
  mkdir -p "$STATE/pgdata" "$STATE/pdfs"
  start_dex
  compose up -d --wait db
  # "127.0.0.1:49153" (or "[::]:49153"): the port is what follows the last colon
  published="$(compose port db 5432)"
  db_port="${published##*:}"
  case "$db_port" in
    '' | *[!0-9]*)
      echo "dev-env: could not read the Postgres port from '$published'" >&2
      return 1
      ;;
  esac
  app_port="$(pick_app_port)"
  echo "$app_port" >"$STATE/app-port"
  user="$(dotenv POSTGRES_USER)"
  password="$(dotenv POSTGRES_PASSWORD)"
  database="$(dotenv POSTGRES_DB)"
  # The values go into a URL and a sourced file unquoted: plain characters only
  case "$user$password$database" in
    *[!A-Za-z0-9._~-]*)
      echo "dev-env: POSTGRES_USER, POSTGRES_PASSWORD and POSTGRES_DB may only use letters, digits and . _ ~ - here" >&2
      return 1
      ;;
  esac
  base="postgresql+psycopg://${user}:${password}@127.0.0.1:${db_port}"
  {
    echo "export TUTTI_ENV='$NAME'"
    echo "export DATABASE_URL='$base/$database'"
    echo "export TEST_DATABASE_URL='$base/${database}_test_$DB_SUFFIX'"
    echo "export APP_PORT='$app_port'"
    echo "export BASE_URL='http://localhost:$app_port'"
    echo "export DATA_DIR='./$STATE/pdfs'"
  } >"$STATE/env"
  chmod 600 "$STATE/env"
  echo "dev-env: $NAME: Postgres on 127.0.0.1:$db_port, app on http://localhost:$app_port" >&2
  return 0
}

command="${1:-}"
case "$command" in
  name)
    echo "$NAME"
    ;;
  up)
    start_environment
    ;;
  env)
    start_environment
    cat "$STATE/env"
    ;;
  run)
    shift
    if [ "${1:-}" = "--" ]; then
      shift
    fi
    if [ "$#" -eq 0 ]; then
      echo "dev-env: run needs a command" >&2
      exit 1
    fi
    start_environment
    # shellcheck disable=SC1090
    . "$STATE/env"
    exec "$@"
    ;;
  down)
    compose down
    ;;
  clean)
    compose down --volumes
    rm -rf "$STATE"
    ;;
  dex)
    start_dex
    ;;
  dex-down)
    docker compose -f compose.dex.yaml down
    ;;
  *)
    echo "usage: sh scripts/dev-env.sh name|up|env|run CMD...|down|clean|dex|dex-down" >&2
    exit 1
    ;;
esac
