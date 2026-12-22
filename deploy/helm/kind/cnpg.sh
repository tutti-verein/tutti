#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# Failover and point-in-time restore of the CloudNativePG cluster in the kind test (#142). run.sh
# --cnpg runs it after its own checks; on a cluster kept with --keep it runs on its own:
#
#   sh deploy/helm/kind/cnpg.sh [--keep]
#
# 1. Failover: while a probe pod asks /health/ready every 0.2 s, the primary pod is deleted.
#    CloudNativePG promotes a replica; the app must answer again without a restart of its pods.
#    The script prints how long the app answered 503.
# 2. Restore: a base backup, a marker row, the point in time, a second marker row, then a new
#    cluster restored to that point. It must hold the first row and not the second, and
#    "start.sh check" must accept it. "--keep" leaves the restored cluster running.
set -eu

cd "$(dirname "$0")/../../.."

cluster=tutti
namespace=tutti
db=tutti-db
restored=tutti-db-restored
keep=false

while [ $# -gt 0 ]; do
  case "$1" in
    --keep) keep=true; shift ;;
    -h|--help) sed -n '3,13p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown option $1" >&2; exit 64 ;;
  esac
done

##
# Runs kubectl in the namespace of the test.
#
# @param $@ arguments of kubectl
# @return exit code of kubectl
##
k() {
  kubectl --context "kind-$cluster" -n "$namespace" "$@"
}

##
# Name of the pod that is primary of a cluster.
#
# @param $1 name of the cluster
# @return the pod name on stdout
##
primary() {
  k get pod -l "cnpg.io/cluster=$1,cnpg.io/instanceRole=primary" -o jsonpath='{.items[0].metadata.name}'
}

##
# Runs SQL as postgres on the primary of a cluster and prints the bare result.
#
# @param $1 name of the cluster
# @param $2 SQL
# @return exit code of psql
##
sql() {
  k exec "$(primary "$1")" -c postgres -- psql -U postgres -d tutti -v ON_ERROR_STOP=1 -tAc "$2"
}

##
# Sum of the restarts of all containers of the app's pods.
#
# @return the number on stdout
##
app_restarts() {
  k get pod -l app.kubernetes.io/instance=tutti \
    -o jsonpath='{range .items[*]}{range .status.containerStatuses[*]}{.restartCount}{"\n"}{end}{end}' \
    | awk '{ sum += $1 } END { print sum + 0 }'
}

image="$(k get deployment tutti-web -o jsonpath='{.spec.template.spec.containers[0].image}')"
status=0

echo "== Failover: delete the primary while the app is asked"
k delete pod probe-failover --ignore-not-found > /dev/null
# One line per answer that is not 200, with the time, so the length of the outage shows
k run probe-failover --image="$image" --image-pull-policy=IfNotPresent --restart=Never --command -- \
  python -c '
import time, urllib.request, urllib.error
while True:
    try:
        with urllib.request.urlopen("http://tutti/health/ready", timeout=2) as response:
            print("OK", time.time(), flush=True)
    except (urllib.error.URLError, OSError) as error:
        print("FAIL", time.time(), error, flush=True)
    time.sleep(0.2)
' > /dev/null
k wait --for=condition=Ready pod/probe-failover --timeout=120s > /dev/null
sleep 5
restarts_before="$(app_restarts)"
old_primary="$(primary "$db")"
echo "Primary before: $old_primary"
k delete pod "$old_primary" --wait=false > /dev/null
# The operator reports the new primary in the status of the cluster
for _ in $(seq 1 120); do
  current="$(k get cluster "$db" -o jsonpath='{.status.currentPrimary}')"
  if [ -n "$current" ] && [ "$current" != "$old_primary" ]; then
    break
  fi
  sleep 1
done
echo "Primary after: ${current:-none}"
# Ready can still be set right after the switch; wait until all three instances are back
for _ in $(seq 1 300); do
  [ "$(k get cluster "$db" -o jsonpath='{.status.readyInstances}')" = 3 ] && break
  sleep 1
done
k wait --for=condition=Ready "cluster/$db" --timeout=300s > /dev/null
sleep 10
log="$(mktemp)"
k logs probe-failover > "$log"
k delete pod probe-failover --wait=false > /dev/null
failed="$(grep -c '^FAIL' "$log" || true)"
answered="$(grep -c '^OK' "$log" || true)"
if [ "$failed" -gt 0 ]; then
  first="$(grep '^FAIL' "$log" | head -n 1 | cut -d' ' -f2)"
  last="$(grep '^FAIL' "$log" | tail -n 1 | cut -d' ' -f2)"
  echo "Requests: $answered ok, $failed failed, outage about $(awk "BEGIN { printf \"%.1f\", $last - $first }") s (log: $log)"
else
  echo "Requests: $answered ok, no failure (log: $log)"
fi
if [ "$current" = "$old_primary" ] || [ -z "$current" ]; then
  echo "No new primary within 120 s" >&2
  status=1
fi
if [ "$(tail -n 5 "$log" | grep -c '^OK')" -ne 5 ]; then
  echo "The app does not answer 200 after the failover" >&2
  status=1
fi
if [ "$(app_restarts)" != "$restarts_before" ]; then
  echo "Pods of the app restarted during the failover" >&2
  status=1
fi

echo "== Restore to a point in time"
k delete backup kind-before-marker --ignore-not-found > /dev/null
k apply -f - > /dev/null <<EOF
apiVersion: postgresql.cnpg.io/v1
kind: Backup
metadata:
  name: kind-before-marker
spec:
  cluster:
    name: $db
  method: plugin
  pluginConfiguration:
    name: barman-cloud.cloudnative-pg.io
EOF
k wait --for=jsonpath='{.status.phase}'=completed backup/kind-before-marker --timeout=600s > /dev/null
echo "Base backup done"

sql "$db" "DROP TABLE IF EXISTS kind_restore_marker; CREATE TABLE kind_restore_marker (label text); \
INSERT INTO kind_restore_marker VALUES ('before')" > /dev/null
# Close the segment, so the row is archived, and wait a moment so the target lies between both rows
sql "$db" "SELECT pg_switch_wal()" > /dev/null
sleep 2
target="$(sql "$db" "SELECT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"')")"
sleep 2
sql "$db" "INSERT INTO kind_restore_marker VALUES ('after')" > /dev/null
segment="$(sql "$db" "SELECT pg_walfile_name(pg_switch_wal())")"
echo "Target $target, waiting until $segment is archived"
is_archived=false
for _ in $(seq 1 120); do
  archived="$(sql "$db" "SELECT coalesce(last_archived_wal, '') FROM pg_stat_archiver")"
  # Same timeline, so the names sort like the positions in the WAL
  if [ -n "$archived" ] && [ "$(printf '%s\n%s\n' "$segment" "$archived" | sort | tail -n 1)" = "$archived" ]; then
    is_archived=true
    break
  fi
  sleep 1
done
if [ "$is_archived" = false ]; then
  # Without that segment the restore never reaches the target and would only time out
  echo "$segment was not archived within 120 s (last archived: ${archived:-none}), see the logs of the" \
    "plugin-barman-cloud container in $(primary "$db")" >&2
  sql "$db" "DROP TABLE kind_restore_marker" > /dev/null || true
  exit 1
fi

k delete cluster "$restored" --ignore-not-found --wait=true > /dev/null
k apply -f - > /dev/null <<EOF
apiVersion: postgresql.cnpg.io/v1
kind: Cluster
metadata:
  name: $restored
spec:
  instances: 1
  imageName: $(k get cluster "$db" -o jsonpath='{.spec.imageName}')
  bootstrap:
    recovery:
      source: $db
      database: tutti
      owner: tutti
      recoveryTarget:
        targetTime: "$target"
  externalClusters:
    - name: $db
      plugin:
        name: barman-cloud.cloudnative-pg.io
        parameters:
          barmanObjectName: tutti-db-backup
          serverName: $db
  storage:
    size: 1Gi
EOF
k wait --for=condition=Ready "cluster/$restored" --timeout=900s > /dev/null
rows="$(sql "$restored" "SELECT string_agg(label, ',' ORDER BY label) FROM kind_restore_marker")"
echo "Rows in the restored cluster: $rows"
if [ "$rows" != "before" ]; then
  echo "Expected only the row written before $target" >&2
  status=1
fi

echo "== start.sh check against the restored cluster"
k delete pod restore-check --ignore-not-found > /dev/null
# The URL comes from the Secret the operator created for the restored cluster, never from here
k run restore-check --image="$image" --image-pull-policy=IfNotPresent --restart=Never \
  --overrides="{\"spec\":{\"containers\":[{\"name\":\"restore-check\",\"image\":\"$image\",
\"command\":[\"sh\",\"scripts/start.sh\",\"check\"],
\"env\":[{\"name\":\"DATABASE_URL\",\"valueFrom\":{\"secretKeyRef\":{\"name\":\"$restored-app\",\"key\":\"uri\"}}}]}]}}" \
  > /dev/null
for _ in $(seq 1 120); do
  phase="$(k get pod restore-check -o jsonpath='{.status.phase}')"
  case "$phase" in Succeeded|Failed) break ;; esac
  sleep 1
done
# The container never starts when the Secret of the restored cluster is missing
k logs restore-check || k describe pod restore-check | tail -n 20
if [ "$phase" != Succeeded ]; then
  echo "start.sh check rejected the restored cluster (phase: ${phase:-unknown})" >&2
  status=1
fi
k delete pod restore-check --wait=false > /dev/null

sql "$db" "DROP TABLE kind_restore_marker" > /dev/null
if [ "$keep" = false ]; then
  k delete cluster "$restored" --wait=false > /dev/null
fi
if [ "$status" -ne 0 ]; then
  exit "$status"
fi
echo "Failover and restore passed"
