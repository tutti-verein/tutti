#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# Load test of Tutti (#189): seeds a throwaway stack with invented groups and runs Locust against
# one, two, four ... app instances behind a load balancer. Runs on the developer machine (Docker,
# amd64 or arm64), never in CI and never against a real installation. See loadtest/README.md.
#
#   sh loadtest/run.sh [--groups 300] [--instances 1,2,4] [--users 300] [--duration 10m]
#                      [--scenario mixed|login] [--platform linux/arm64] [--image <image>]
#
# Results land in loadtest/out/<run>/: Locust CSV and HTML per instance count, /metrics of every
# instance, docker stats and summary.md. "--clean" removes the volumes of the last stack.
set -eu

cd "$(dirname "$0")/.."

groups=300
members=40
score_sets=100
parts=8
items=150
bookings=800
meetings=24
meeting_interval_days=14
instances="1,2,4"
users=300
spawn_rate=10
duration=10m
workers=2
scenario=mixed
platform=""
image=""
keep=false

##
# Prints the usage and exits.
#
# @param $1 exit code
##
usage() {
  sed -n '3,11p' "$0" | sed 's/^# \{0,1\}//'
  cat <<'EOF'

Options:
  --groups N        groups to seed, each with its own account (300)
  --members N       members per group (40)
  --score-sets N    score sets per group (100)
  --parts N         parts (PDF files) per score set (8)
  --items N         inventory items per group (150)
  --bookings N      entries in the books of each group (800)
  --meetings N      committee meetings per group (24); 200 with --meeting-interval-days 18 are
                    20 meetings a year for ten years, the size to test the search of the committee
  --meeting-interval-days N  days between two committee meetings (14)
  --instances LIST  app instances per round, comma separated (1,2,4)
  --users N         simulated users (300)
  --spawn-rate N    users started per second (10)
  --duration TIME   length of each round, Locust syntax (10m)
  --workers N       Locust worker processes (2)
  --scenario NAME   mixed: members, app, Notenwart, Inventarwart, committee; login: only
                    logins (mixed)
  --platform P      build or pull the image for this platform, e.g. linux/amd64 (native)
  --image IMAGE     test a published image instead of building one
  --keep            leave the stack running after the last round
  --clean           remove the stack and its volumes and exit
EOF
  exit "$1"
}

##
# Runs docker compose with the files and env files of the current run.
#
# @param $@ arguments of docker compose
##
compose() {
  docker compose -p tutti-loadtest -f compose.yaml -f loadtest/compose.yaml \
    --env-file "$run_dir/.env" --env-file "$run_dir/secrets.env" "$@"
}

##
# Removes containers, networks and volumes of the load-test project by their Compose label, so it
# works without the env files of a run and without a .env in the checkout.
##
remove_stack() {
  label="label=com.docker.compose.project=tutti-loadtest"
  ids="$(docker ps -aq --filter "$label")"
  # shellcheck disable=SC2086 # one argument per id
  [ -z "$ids" ] || docker rm -f $ids > /dev/null
  ids="$(docker network ls -q --filter "$label")"
  # shellcheck disable=SC2086
  [ -z "$ids" ] || docker network rm $ids > /dev/null
  ids="$(docker volume ls -q --filter "$label")"
  # shellcheck disable=SC2086
  [ -z "$ids" ] || docker volume rm $ids > /dev/null
}

##
# Prints a random hex secret.
##
secret() {
  od -An -N24 -tx1 /dev/urandom | tr -d ' \n'
}

while [ $# -gt 0 ]; do
  case "$1" in
    --groups) groups="$2"; shift 2 ;;
    --members) members="$2"; shift 2 ;;
    --score-sets) score_sets="$2"; shift 2 ;;
    --parts) parts="$2"; shift 2 ;;
    --items) items="$2"; shift 2 ;;
    --bookings) bookings="$2"; shift 2 ;;
    --meetings) meetings="$2"; shift 2 ;;
    --meeting-interval-days) meeting_interval_days="$2"; shift 2 ;;
    --instances) instances="$2"; shift 2 ;;
    --users) users="$2"; shift 2 ;;
    --spawn-rate) spawn_rate="$2"; shift 2 ;;
    --duration) duration="$2"; shift 2 ;;
    --workers) workers="$2"; shift 2 ;;
    --scenario) scenario="$2"; shift 2 ;;
    --platform) platform="$2"; shift 2 ;;
    --image) image="$2"; shift 2 ;;
    --keep) keep=true; shift ;;
    --clean)
      remove_stack
      exit 0
      ;;
    -h|--help) usage 0 ;;
    *) echo "Unknown option $1" >&2; usage 64 ;;
  esac
done

case "$scenario" in
  mixed) classes="Musician AppClient Editor InventoryKeeper CommitteeMember" ;;
  login) classes="LoginStorm" ;;
  *) echo "Unknown scenario $scenario, expected mixed or login" >&2; exit 64 ;;
esac

run_dir="$(pwd)/loadtest/out/$(date +%Y%m%d-%H%M%S)-$scenario"
mkdir -p "$run_dir"
# Seed (uid 1000 in the image) and Locust write here, whatever the uid on the host is; the
# directory holds only invented data and secrets of this throwaway stack
chmod 0777 "$run_dir"

# Image: a published one, or built from this checkout for the native or the given platform. The
# default platform also makes Docker start that variant, not only build or pull it.
if [ -n "$platform" ]; then
  export DOCKER_DEFAULT_PLATFORM="$platform"
fi
if [ -n "$image" ]; then
  docker pull ${platform:+--platform "$platform"} "$image"
else
  image="tutti:loadtest"
  docker build ${platform:+--platform "$platform"} -t "$image" .
fi

# Values without secrets; compose.yaml needs a few of them although the overlay replaces them
cat > "$run_dir/.env" <<EOF
TUTTI_IMAGE=$image
LOADTEST_RUN_DIR=$run_dir
PUID=1000
PGID=1000
TZ=Europe/Berlin
BASE_URL=http://lb:8080
POSTGRES_DB=tutti
POSTGRES_USER=tutti
TUTTI_DB_DIR=./.data/loadtest-unused
TUTTI_DATA_DIR=./.data/loadtest-unused
OIDC_ISSUER=http://dex:5556/dex
OIDC_CLIENT_ID=tutti
OIDC_ADMIN_GROUPS=tutti-admins
MAX_UPLOAD_MB=20
LOCUST_WORKERS=$workers
LOCUST_USERS=$users
LOCUST_SPAWN_RATE=$spawn_rate
LOCUST_DURATION=$duration
LOCUST_CLASSES=$classes
LOCUST_LABEL=round
EOF

# Fresh secrets for every run. secrets.env is readable only by the user who started it; dex.json
# holds the client secrets as well and must stay readable for the Dex container. Both are only
# valid for this throwaway stack, which no one outside the machine can reach.
umask 077
web_secret="$(secret)"
cat > "$run_dir/secrets.env" <<EOF
POSTGRES_PASSWORD=$(secret)
SECRET_KEY=$(secret)
OIDC_CLIENT_SECRET=$web_secret
LOADTEST_WEB_SECRET=$web_secret
LOADTEST_APP_SECRET=$(secret)
EOF
umask 022

# A stack left by an aborted run or --keep holds a database with the password of that run; the
# new secrets would not fit, so it goes first
remove_stack

echo "== Datenbank, Valkey und Schema"
compose up -d --wait db valkey
compose --profile scale run --rm migrate

echo "== Testbenutzer für Dex und Seed ($groups Gruppen x $members Mitglieder)"
compose --profile tools run --rm --no-deps seed \
  python -m tutti.loadtest.dex /loadtest/out/dex.json --groups "$groups" --members "$members"
compose --profile tools run --rm seed \
  python -m tutti.loadtest.seed --out /loadtest/out --groups "$groups" --members "$members" \
  --score-sets "$score_sets" --parts "$parts" --items "$items" --bookings "$bookings" \
  --meetings "$meetings" --meeting-interval-days "$meeting_interval_days"

for count in $(echo "$instances" | tr ',' ' '); do
  label="n$count"
  echo "== Runde mit $count Instanz(en), $users Benutzer, $duration"
  compose --profile scale up -d --wait --scale tutti="$count" tutti worker dex lb
  sed -i.bak "s/^LOCUST_LABEL=.*/LOCUST_LABEL=$label/" "$run_dir/.env" && rm -f "$run_dir/.env.bak"
  compose --profile locust up -d --force-recreate locust-master
  compose --profile locust up -d --force-recreate --scale locust-worker="$workers" locust-worker
  docker wait "$(compose --profile locust ps -q locust-master)" > /dev/null
  compose --profile locust logs --no-log-prefix locust-master > "$run_dir/$label-locust.log"
  # Locust exits 1 on any failed request, which is normal under load; a round without a single
  # request means the users crashed (see the exceptions CSV) and every later number is worthless
  requests="$(awk -F, '$2 == "Aggregated" { print $3 }' "$run_dir/${label}_stats.csv" 2> /dev/null)"
  if [ "${requests:-0}" -eq 0 ]; then
    echo "Runde $label ohne Anfragen, siehe $run_dir/${label}_exceptions.csv" >&2
    echo "Der Stack läuft weiter, entfernen mit: sh loadtest/run.sh --clean" >&2
    exit 1
  fi
  # shellcheck disable=SC2046 # one argument per container id
  docker stats --no-stream --format '{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}' \
    $(compose ps -q) > "$run_dir/$label-docker-stats.tsv"
  index=1
  while [ "$index" -le "$count" ]; do
    compose exec -T --index "$index" tutti python -c \
      'import urllib.request; print(urllib.request.urlopen("http://localhost:8000/metrics").read().decode())' \
      > "$run_dir/$label-metrics-$index.txt" || true
    index=$((index + 1))
  done
  compose --profile locust stop locust-worker > /dev/null
done

if command -v python3 > /dev/null; then
  python3 loadtest/report.py "$run_dir" > "$run_dir/summary.md"
  cat "$run_dir/summary.md"
fi

if [ "$keep" = false ]; then
  compose --profile scale --profile locust --profile tools down --volumes --remove-orphans
fi
echo "Ergebnisse: $run_dir"
