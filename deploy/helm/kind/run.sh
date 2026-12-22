#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# Installs the Helm chart in a local kind cluster and checks it (#188): migration job, two web
# instances, two import workers, Postgres, Valkey and moto as S3. Runs on the developer machine
# (Docker, kind, kubectl, helm; amd64 or arm64), never in CI and never against a real cluster.
#
#   sh deploy/helm/kind/run.sh [--image <image:tag>] [--keda | --cnpg] [--keep]
#
# Steps: cluster, image (built from the checkout or pulled), dependencies, Secret with fresh
# values, helm install, demo seed and smoke test (an import job a worker pod must finish), then
# a helm upgrade with a rolling restart while a probe pod asks /health/ready every 0.2 s: every
# answer other than 200 counts as an outage. "--keda" installs KEDA and lets it scale the worker
# by the queue in the database. "--cnpg" runs Postgres as a CloudNativePG cluster with three
# instances and backups into moto instead of a single pod, and afterwards cnpg.sh (failover and
# point-in-time restore, #142). "--clean" deletes the cluster and exits.
set -eu

cd "$(dirname "$0")/../../.."

cluster=tutti
namespace=tutti
release=tutti
image=""
keep=false
keda=false
cnpg=false
# Chart of KEDA for --keda, a full version: the chart repository has no minor tags
keda_version=2.21.1
# For --cnpg: cert-manager (needed by the Barman Cloud Plugin), the chart of the CloudNativePG
# operator (1.30.2) and the plugin, all full versions
cert_manager_version=v1.21.3
cnpg_chart_version=0.29.2
barman_plugin_version=v0.16.0

##
# Prints the usage and exits.
#
# @param $1 exit code
##
usage() {
  sed -n '3,15p' "$0" | sed 's/^# \{0,1\}//'
  cat <<'EOF'

Options:
  --image IMAGE   test a published image instead of building one from this checkout, always
                  with a tag (e.g. ghcr.io/tutti-verein/tutti:2026.12.1), no digest
  --keda          install KEDA and scale the worker by the import queue
  --cnpg          Postgres as a CloudNativePG cluster, then failover and restore (cnpg.sh)
  --keep          leave the cluster running; reach the app with
                  kubectl -n tutti port-forward svc/tutti 8000:80
  --clean         delete the cluster and exit
EOF
  exit "$1"
}

##
# Prints a random hex secret.
#
# @return 48 hex characters on stdout
##
secret() {
  od -An -N24 -tx1 /dev/urandom | tr -d ' \n'
}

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
# Stops with a message when a command is missing.
#
# @param $1 name of the command
# @return 0 when it exists, otherwise exits the script with 69
##
need() {
  command -v "$1" > /dev/null || { echo "$1 is missing, see deploy/helm/README.md" >&2; exit 69; }
}

while [ $# -gt 0 ]; do
  case "$1" in
    --image) image="$2"; shift 2 ;;
    --keep) keep=true; shift ;;
    --keda) keda=true; shift ;;
    --cnpg) cnpg=true; shift ;;
    --clean)
      need kind
      kind delete cluster --name "$cluster"
      exit 0
      ;;
    -h|--help) usage 0 ;;
    *) echo "Unknown option $1" >&2; usage 64 ;;
  esac
done

if [ "$keda" = true ] && [ "$cnpg" = true ]; then
  # The KEDA connection of this script points at the single Postgres pod
  echo "--keda and --cnpg cannot be combined" >&2
  exit 64
fi

for tool in docker kind kubectl helm; do
  need "$tool"
done

echo "== Cluster $cluster"
if ! kind get clusters 2> /dev/null | grep -qx "$cluster"; then
  kind create cluster --name "$cluster" --wait 120s
fi
k create namespace "$namespace" --dry-run=client -o yaml | kubectl --context "kind-$cluster" apply -f -

echo "== Image"
if [ -z "$image" ]; then
  # Built for the architecture of this machine, so a Mac tests arm64 and a PC amd64
  image="tutti:kind"
  docker build -t "$image" .
  kind load docker-image "$image" --name "$cluster"
else
  # Docker pulls the variant of this machine, which is also the architecture of the kind node
  docker pull "$image"
  if ! kind load docker-image "$image" --name "$cluster"; then
    # Docker Desktop with the containerd image store keeps the index of a multi-arch image, and
    # kind then misses the other variants; an archive of the native variant alone works
    arch="$(docker version --format '{{.Server.Arch}}')"
    archive="$(mktemp)"
    docker save --platform "linux/$arch" -o "$archive" "$image"
    kind load image-archive "$archive" --name "$cluster"
    rm -f "$archive"
  fi
fi
repository="${image%:*}"
tag="${image##*:}"

echo "== Postgres, Valkey and S3"
db_password="$(secret)"
# Secrets go to kubectl as files readable only by this user, never as arguments (process list)
secrets_dir="$(mktemp -d)"
trap 'rm -rf "$secrets_dir"' EXIT
umask 077
# The database lives in an emptyDir; a cluster kept from an earlier run must not keep its
# password, so the dependencies start fresh with the new one
k delete secret tutti-kind-db tutti-secrets --ignore-not-found > /dev/null
k delete deployment db --ignore-not-found > /dev/null
if [ "$cnpg" = false ]; then
  printf 'POSTGRES_PASSWORD=%s\n' "$db_password" > "$secrets_dir/db.env"
  k create secret generic tutti-kind-db --from-env-file="$secrets_dir/db.env" > /dev/null
  k apply -f deploy/helm/kind/dependencies.yaml > /dev/null
  k rollout status deployment/db deployment/valkey deployment/moto --timeout=180s
else
  # Everything but the single Postgres, which the CloudNativePG cluster replaces
  k apply -f deploy/helm/kind/dependencies.yaml -l 'app.kubernetes.io/name!=db' > /dev/null
  k delete cluster tutti-db --ignore-not-found --wait=true > /dev/null 2>&1 || true
  k rollout status deployment/valkey deployment/moto --timeout=180s
fi
# moto keeps its data while the pod lives. The backup bucket is emptied: the Barman Cloud Plugin
# refuses to archive into a path that holds the archive of an earlier tutti-db
k exec deploy/moto -- python -c "
import boto3
s3 = boto3.client('s3', endpoint_url='http://localhost:5000', aws_access_key_id='kind',
                  aws_secret_access_key='kind', region_name='us-east-1')
for name in ('tutti', 'tutti-backup'):
    s3.create_bucket(Bucket=name)
for page in s3.get_paginator('list_objects_v2').paginate(Bucket='tutti-backup'):
    for item in page.get('Contents', []):
        s3.delete_object(Bucket='tutti-backup', Key=item['Key'])
"

if [ "$cnpg" = true ]; then
  echo "== cert-manager $cert_manager_version, CloudNativePG (chart $cnpg_chart_version), Barman Cloud Plugin $barman_plugin_version"
  kubectl --context "kind-$cluster" apply --server-side -f \
    "https://github.com/cert-manager/cert-manager/releases/download/$cert_manager_version/cert-manager.yaml" > /dev/null
  kubectl --context "kind-$cluster" -n cert-manager rollout status deployment/cert-manager-webhook --timeout=180s
  helm --kube-context "kind-$cluster" upgrade --install cnpg cloudnative-pg \
    --repo https://cloudnative-pg.github.io/charts --version "$cnpg_chart_version" \
    -n cnpg-system --create-namespace --wait --timeout 5m
  kubectl --context "kind-$cluster" apply -f \
    "https://github.com/cloudnative-pg/plugin-barman-cloud/releases/download/$barman_plugin_version/manifest.yaml" > /dev/null
  kubectl --context "kind-$cluster" -n cnpg-system rollout status deployment/barman-cloud --timeout=180s
  # Keys for moto, which takes any; a real installation creates this Secret by hand
  k delete secret tutti-db-backup-s3 --ignore-not-found > /dev/null
  k create secret generic tutti-db-backup-s3 --from-literal=ACCESS_KEY_ID=kind \
    --from-literal=ACCESS_SECRET_KEY=kind > /dev/null
  k apply -f deploy/helm/kind/cnpg.yaml > /dev/null
  # Three instances: the primary first, then two replicas cloned from it
  k wait --for=condition=Ready cluster/tutti-db --timeout=600s
fi

# Secret of the installation, as an operator creates it before the install. moto takes any key.
# The KEDA operator connects from its own namespace (keda), where the short name "db" does not
# resolve, so its connection names the Service in full; the pods of the app stay with "db".
cat > "$secrets_dir/tutti.env" <<ENV
SECRET_KEY=$(secret)
OIDC_CLIENT_SECRET=$(secret)
S3_ACCESS_KEY_ID=kind
S3_SECRET_ACCESS_KEY=kind
ENV
if [ "$cnpg" = false ]; then
  # With --cnpg the chart reads DATABASE_URL from the Secret tutti-db-app of the operator
  cat >> "$secrets_dir/tutti.env" <<ENV
DATABASE_URL=postgresql+psycopg://tutti:$db_password@db:5432/tutti
KEDA_POSTGRES_CONNECTION=postgresql://tutti:$db_password@db.$namespace.svc.cluster.local:5432/tutti?sslmode=disable
ENV
fi
umask 022
k create secret generic tutti-secrets --from-env-file="$secrets_dir/tutti.env" > /dev/null

keda_values=""
if [ "$cnpg" = true ]; then
  keda_values="--set database.existingSecret=tutti-db-app --set database.key=uri"
fi
if [ "$keda" = true ]; then
  echo "== KEDA $keda_version"
  helm --kube-context "kind-$cluster" upgrade --install keda keda --repo https://kedacore.github.io/charts \
    --version "$keda_version" -n keda --create-namespace --wait --timeout 5m
  # Short intervals, so the test sees KEDA act within a minute
  keda_values="--set worker.keda.enabled=true --set worker.keda.maxReplicas=3 \
--set worker.keda.threshold=1 --set worker.keda.pollingInterval=5 --set worker.keda.cooldownPeriod=30"
fi

echo "== helm install"
# A release kept from an earlier run still has pods with the old Secret; start it fresh
if helm --kube-context "kind-$cluster" status "$release" -n "$namespace" > /dev/null 2>&1; then
  helm --kube-context "kind-$cluster" uninstall "$release" -n "$namespace" --wait
fi
# shellcheck disable=SC2086 # keda_values holds several arguments on purpose (KEDA or CNPG)
helm --kube-context "kind-$cluster" upgrade --install "$release" deploy/helm/tutti \
  -n "$namespace" -f deploy/helm/kind/values.yaml \
  --set image.repository="$repository" --set image.tag="$tag" $keda_values \
  --wait --wait-for-jobs --timeout 10m
k get pods -o wide
if [ "$keda" = true ]; then
  # Ready means KEDA reached the database with the connection from the Secret
  k wait --for=condition=Ready scaledobject/tutti-worker --timeout=120s
  k get scaledobject,hpa
fi

echo "== Demo data and smoke test (an import through a worker pod)"
k exec deploy/tutti-web -- python -m tutti.seed
k exec -i deploy/tutti-web -- python - < deploy/helm/kind/smoke.py

echo "== helm upgrade with a rolling restart, asking /health/ready"
k delete pod probe --ignore-not-found > /dev/null
# Asks the Service until stopped, one line per answer that is not 200, a summary every 50
k run probe --image="$image" --image-pull-policy=IfNotPresent --restart=Never --command -- \
  python -c '
import time, urllib.request, urllib.error
ok = failed = 0
while True:
    try:
        with urllib.request.urlopen("http://tutti/health/ready", timeout=2) as response:
            ok += response.status == 200
    except (urllib.error.URLError, OSError) as error:
        failed += 1
        print("FAIL", error, flush=True)
    if (ok + failed) % 50 == 0:
        print(f"ok={ok} failed={failed}", flush=True)
    time.sleep(0.2)
' > /dev/null
k wait --for=condition=Ready pod/probe --timeout=120s > /dev/null
sleep 5
# A new annotation changes the pod template, Kubernetes replaces the pods one after the other;
# the migration hook runs again before
helm --kube-context "kind-$cluster" upgrade "$release" deploy/helm/tutti -n "$namespace" \
  --reuse-values --set-string web.podAnnotations.restartedAt="$(date +%s)" \
  --set-string worker.podAnnotations.restartedAt="$(date +%s)" \
  --wait --wait-for-jobs --timeout 10m
sleep 5
log="$(mktemp)"
k logs probe > "$log"
k delete pod probe --wait=false > /dev/null
failures="$(grep -c '^FAIL' "$log" || true)"
answers="$(grep '^ok=' "$log" | tail -n 1)"
echo "Requests during the upgrade: $answers, failures: $failures (log: $log)"

cnpg_status=0
if [ "$cnpg" = true ]; then
  if [ "$keep" = true ]; then
    sh deploy/helm/kind/cnpg.sh --keep || cnpg_status=$?
  else
    sh deploy/helm/kind/cnpg.sh || cnpg_status=$?
  fi
fi

if [ "$keep" = false ]; then
  kind delete cluster --name "$cluster"
fi
if [ "$failures" -gt 0 ]; then
  echo "The upgrade was not free of interruptions" >&2
  exit 1
fi
if [ "$cnpg_status" -ne 0 ]; then
  echo "Failover or restore of the CloudNativePG cluster failed" >&2
  exit 1
fi
echo "Smoke test passed"
