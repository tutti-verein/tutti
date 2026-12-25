#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# Starts a built image and checks that it works (#1106): the tests run from the source tree, so a
# file missing in the image, a wrong user, a broken scripts/start.sh or a missing system library
# only shows in a container. Runs in CI after the image build and locally with Docker.
#
#   sh scripts/check_image.sh <image>          start it with a throwaway Postgres and check it
#   sh scripts/check_image.sh --clean <image>  only remove what a cancelled run left behind
#
# Local example: docker build -t tutti:check . && sh scripts/check_image.sh tutti:check
#
# Checks: migration of an empty database, /health, /health/ready, the page that leads to the login,
# a stylesheet, Tesseract with German data, the demo data (python -m tutti.seed) and the
# HEALTHCHECK of the image. Everything is asked from inside the container, so no port is
# published and the script also works against a remote Docker daemon (DOCKER_HOST).
# Containers and network carry a label with the image name and are removed at the end, also after a
# failure; the image itself stays. After a hard abort nothing is removed, so every start first
# removes containers, networks and images with this label that are older than an hour. Images only
# have the label when the build sets it, as the job "image" in CI does.
set -eu

cd "$(dirname "$0")/.."

# Seconds until Postgres answers, the migrated app is ready and the HEALTHCHECK reports healthy
START_TIMEOUT=180
# Seconds after which leftovers of another run are removed, longer than any run takes
MAX_AGE=3600
# The image name as value; "$label.started" holds the start in seconds since 1970, which is easier
# to compare than the creation date of Docker (BusyBox cannot parse it)
label=tutti.check-image

##
# Prints the usage and exits.
#
# @param $1 exit code
##
usage() {
  sed -n '3,11p' "$0" | sed 's/^# \{0,1\}//' >&2
  exit "$1"
}

##
# Prints a random value for the secrets of the throwaway installation.
#
# @return 32 random bytes as url-safe base64, the format DATA_ENCRYPTION_KEY needs
##
secret() {
  head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '\n'
}

##
# Removes containers and networks.
#
# @param $1 filter of "docker ps" and "docker network ls" that selects them
# @return 0, also when there is nothing to remove
##
clean() {
  for id in $(docker ps --all --quiet --filter "$1"); do
    docker rm --force --volumes "$id" > /dev/null || true
  done
  for id in $(docker network ls --quiet --filter "$1"); do
    docker network rm "$id" > /dev/null || true
  done
}

##
# Tells whether something with the label was started more than MAX_AGE seconds ago.
#
# @param $1 kind: container, network or image
# @param $2 id
# @return 0 when it is old, 1 when it is not, has no start time or is gone already
##
is_old() {
  labels=.Config.Labels
  [ "$1" != network ] || labels=.Labels
  started=$(docker "$1" inspect --format "{{index $labels \"$label.started\"}}" "$2" 2> /dev/null) \
    || return 1
  case $started in
    '' | *[!0-9]*) return 1 ;;
  esac
  [ $(($(date +%s) - started)) -gt "$MAX_AGE" ]
}

##
# Removes what aborted runs left behind. Touches only objects with the label of this script; another
# run may remove the same ones at this moment, so a failure does not matter.
#
# @return 0
##
prune() {
  # Containers first, they hold on to networks and images
  for id in $(docker ps --all --quiet --filter "label=$label"); do
    ! is_old container "$id" || docker rm --force --volumes "$id" > /dev/null || true
  done
  for id in $(docker network ls --quiet --filter "label=$label"); do
    ! is_old network "$id" || docker network rm "$id" > /dev/null || true
  done
  # Not the image to be checked, which may have been built a while ago
  checked=$(docker image inspect --format '{{.Id}}' "$image" 2> /dev/null) || checked=
  for id in $(docker image ls --quiet --no-trunc --filter "label=$label" | sort -u); do
    [ "$id" != "$checked" ] || continue
    ! is_old image "$id" || docker image rm "$id" > /dev/null || true
  done
}

##
# Trap at the end of the script: shows the logs after a failure and cleans up.
#
# @return exits with the code the script ended with
##
finish() {
  code=$?
  trap - EXIT
  if [ "$code" -ne 0 ]; then
    for container in "$db" "$app"; do
      echo "== Check failed, last lines of $container" >&2
      docker logs --tail 80 "$container" >&2 || true
    done
  fi
  # Only this run, another one may be checking the same image
  clean "name=$name"
  rm -rf "$work_dir"
  exit "$code"
}

##
# Requests a path of the app from inside its container.
#
# @param $1 path, e.g. /health
# @return the body on stdout; fails on every status from 400 on
##
fetch() {
  docker exec "$app" python -c 'import sys, urllib.request
sys.stdout.write(urllib.request.urlopen("http://127.0.0.1:8000" + sys.argv[1], timeout=10).read().decode())' "$1"
}

##
# Repeats a command until it succeeds, for START_TIMEOUT seconds at most.
#
# @param $1 what is awaited, for the message
# @param $2 container that must keep running meanwhile
# @param $@ the command
# @return 0 on success, 1 when the time is up or the container has stopped
##
wait_for() {
  what=$1
  container=$2
  shift 2
  deadline=$(($(date +%s) + START_TIMEOUT))
  until "$@" > /dev/null 2>&1; do
    if [ "$(docker inspect --format '{{.State.Running}}' "$container")" != true ]; then
      echo "$what: the container has stopped" >&2
      return 1
    fi
    if [ "$(date +%s)" -ge "$deadline" ]; then
      echo "$what: no success within $START_TIMEOUT s" >&2
      return 1
    fi
    sleep 2
  done
  echo "$what: ok"
}

##
# Tells whether the HEALTHCHECK of the image reports the app as healthy.
#
# @return 0 when healthy
##
healthy() {
  [ "$(docker inspect --format '{{.State.Health.Status}}' "$app")" = healthy ]
}

only_clean=false
if [ "${1:-}" = --clean ]; then
  only_clean=true
  shift
fi
image=${1:-}
if [ $# -ne 1 ] || [ -z "$image" ]; then
  usage 64
fi

if [ "$only_clean" = true ]; then
  clean "label=$label=$image"
  exit 0
fi

prune

work_dir=$(mktemp -d)
# The PID keeps the names of two runs on one Docker host apart
started_at=$(date +%s)
name="tutti-check-$$-$started_at"
app="$name-app"
db="$name-db"
trap finish EXIT
trap 'exit 130' INT TERM

# Same Postgres as the example deployment, the tag stands only in .env.example
postgres="pgautoupgrade/pgautoupgrade:$(sed -n 's/^POSTGRES_VERSION=//p' .env.example)"
db_password=$(secret)
# Env files readable only by this user, so no value shows up in the process list
umask 077
cat > "$work_dir/db.env" <<END
POSTGRES_DB=tutti
POSTGRES_USER=tutti
POSTGRES_PASSWORD=$db_password
END
# The identity provider does not exist: nothing here signs in, and the app asks it only at a login
cat > "$work_dir/app.env" <<END
BASE_URL=http://localhost:8000
DATABASE_URL=postgresql+psycopg://tutti:$db_password@db:5432/tutti
SECRET_KEY=$(secret)
DATA_ENCRYPTION_KEY=$(secret)
OIDC_PROVIDER=generic
OIDC_ISSUER=https://idp.invalid
OIDC_CLIENT_ID=tutti
OIDC_CLIENT_SECRET=$(secret)
END

echo "== Postgres"
docker network create --label "$label=$image" --label "$label.started=$started_at" "$name" > /dev/null
docker run --detach --name "$db" --network "$name" --network-alias db \
  --label "$label=$image" --label "$label.started=$started_at" \
  --env-file "$work_dir/db.env" "$postgres" > /dev/null
# Over TCP: while it sets up the cluster, Postgres already answers on its socket and then restarts
wait_for "Postgres" "$db" docker exec "$db" pg_isready --host 127.0.0.1 --username tutti

echo "== App: start and migration"
# The limits of compose.yaml, so an image that needs more shows up here
docker run --detach --name "$app" --network "$name" \
  --label "$label=$image" --label "$label.started=$started_at" \
  --cpus 2 --memory 1g --security-opt no-new-privileges=true \
  --env-file "$work_dir/app.env" "$image" > /dev/null
wait_for "/health" "$app" fetch /health
# 200 only when the schema is at the newest revision of the code
wait_for "/health/ready" "$app" fetch /health/ready

echo "== Pages and programs"
fetch / > "$work_dir/login.html"
grep -q 'data-login-redirect' "$work_dir/login.html" || {
  echo "/ does not lead an anonymous visitor to the login" >&2
  exit 1
}
echo "Login page: ok"
fetch /static/css/layout.css > /dev/null
echo "Stylesheet: ok"
docker exec "$app" tesseract --list-langs > "$work_dir/languages"
grep -qx deu "$work_dir/languages" || { echo "Tesseract has no German data" >&2; exit 1; }
echo "Tesseract: ok"

echo "== Demo data"
# Into a file, not a pipe, so a failing seed ends the script
docker exec "$app" python -m tutti.seed > "$work_dir/seed"
cat "$work_dir/seed"
grep -q '^Demo-Gruppen angelegt: [1-9]' "$work_dir/seed" || {
  echo "The seed created no demo groups" >&2
  exit 1
}
wait_for "/health after the seed" "$app" fetch /health
wait_for "HEALTHCHECK of the image" "$app" healthy
echo "Image $image works"
