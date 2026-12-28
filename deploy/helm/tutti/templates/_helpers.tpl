{{/*
SPDX-License-Identifier: AGPL-3.0-or-later
Shared names, labels, checks and the environment of every Tutti container. The environment is
rendered into each pod instead of a ConfigMap: the migration hook runs before Helm creates the
regular objects of a release, so a ConfigMap would not exist yet on the first install.
*/}}

{{/*
Name of the chart, shortened to the 63 characters Kubernetes allows for labels.
*/}}
{{- define "tutti.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Full name of the release objects: fullnameOverride, or release name plus chart name unless the
release name already contains it.
*/}}
{{- define "tutti.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{/*
Labels every object carries.
*/}}
{{- define "tutti.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
app.kubernetes.io/name: {{ include "tutti.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Values.image.tag | toString | trunc 63 | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/*
Selector labels of one component (web, worker, mcp, migrate).
@param .root    the chart context
@param .component name of the component
*/}}
{{- define "tutti.selectorLabels" -}}
app.kubernetes.io/name: {{ include "tutti.name" .root }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/component: {{ .component }}
{{- end }}

{{/*
Name of the ServiceAccount the pods use.
*/}}
{{- define "tutti.serviceAccountName" -}}
{{- if .Values.serviceAccount.create }}
{{- default (include "tutti.fullname" .) .Values.serviceAccount.name }}
{{- else }}
{{- default "default" .Values.serviceAccount.name }}
{{- end }}
{{- end }}

{{/*
Name of the Service of the MCP server, short enough for the 63 characters of a Service name.
*/}}
{{- define "tutti.mcpServiceName" -}}
{{- printf "%s-mcp" (include "tutti.fullname" . | trunc 59 | trimSuffix "-") }}
{{- end }}

{{/*
Public address of the MCP server (MCP_PUBLIC_URL) when it is not baseUrl + /mcp: mcp.publicUrl, or
the host of its own with the scheme of baseUrl. Empty leaves the default of the app.
*/}}
{{- define "tutti.mcpPublicUrl" -}}
{{- if .Values.mcp.publicUrl }}
{{- .Values.mcp.publicUrl }}
{{- else if and .Values.mcp.enabled .Values.mcp.ingress.enabled .Values.mcp.ingress.host }}
{{- printf "%s://%s/mcp" (urlParse .Values.baseUrl).scheme .Values.mcp.ingress.host }}
{{- end }}
{{- end }}

{{/*
Ingress paths of the MCP server: the endpoint and the metadata for the sign-in (RFC 9728, and
RFC 8414 with Entra), which clients look up at the root of the host. A refused request names their
address, so all paths have to reach the server. /health stays inside the cluster, only the probes need it.
*/}}
{{- define "tutti.mcpIngressPaths" -}}
{{- range $path := list "/mcp" "/.well-known/oauth-protected-resource" "/.well-known/oauth-authorization-server" }}
- path: {{ $path }}
  pathType: Prefix
  backend:
    service:
      name: {{ include "tutti.mcpServiceName" $ }}
      port:
        name: http
{{- end }}
{{- end }}

{{/*
Update strategy of the web instances: RollingUpdate, or Recreate when the files lie on a volume
that is not ReadWriteMany (persistence.accessMode), because the new pod could not mount it while
the old one still runs. web.updateStrategy overrides the choice.
*/}}
{{- define "tutti.webStrategy" -}}
{{- if .Values.web.updateStrategy }}
{{- .Values.web.updateStrategy }}
{{- else if and .Values.persistence.existingClaim (ne .Values.persistence.accessMode "ReadWriteMany") }}
{{- print "Recreate" }}
{{- else }}
{{- print "RollingUpdate" }}
{{- end }}
{{- end }}

{{/*
Image reference.
*/}}
{{- define "tutti.image" -}}
{{- printf "%s:%s" .Values.image.repository (.Values.image.tag | toString) }}
{{- end }}

{{/*
Refuses values that would install a broken or data-losing setup. Rendered by every template
that renders a pod, so "helm template" fails as early as "helm install".
*/}}
{{- define "tutti.validate" -}}
{{- $_ := required "baseUrl is required, e.g. https://tutti.example.org" .Values.baseUrl }}
{{- $_ := required "oidc.issuer is required" .Values.oidc.issuer }}
{{- $_ := required "oidc.clientId is required" .Values.oidc.clientId }}
{{- $_ := required "secrets.existingSecret is required: a Secret with SECRET_KEY, OIDC_CLIENT_SECRET and DATABASE_URL (or database.existingSecret)" .Values.secrets.existingSecret }}
{{- if not (has .Values.storage.backend (list "s3" "local")) }}
{{- fail (printf "storage.backend must be s3 or local, not %q" .Values.storage.backend) }}
{{- end }}
{{- if eq .Values.storage.backend "s3" }}
{{- $_ := required "storage.s3.bucket is required with storage.backend=s3" .Values.storage.s3.bucket }}
{{- end }}
{{- if and (eq .Values.storage.backend "local") (not .Values.persistence.existingClaim) }}
{{- fail "storage.backend=local keeps the files in DATA_DIR; set persistence.existingClaim or files are lost with the pod" }}
{{- end }}
{{- if .Values.worker.enabled }}
{{- $pods := dict "worker.replicas" .Values.worker.replicas "worker.autoscaling.minReplicas" .Values.worker.autoscaling.minReplicas "worker.keda.minReplicas" .Values.worker.keda.minReplicas }}
{{- range $name, $number := $pods }}
{{- if lt (int $number) 1 }}
{{- fail (printf "%s must be at least 1: the worker also sends reminders and mails, without a pod they stop silently (worker.enabled=false lets the web instances do its work)" $name) }}
{{- end }}
{{- end }}
{{- end }}
{{- if and .Values.worker.keda.enabled .Values.worker.autoscaling.enabled }}
{{- fail "worker.keda and worker.autoscaling both create an autoscaler for the worker, enable only one" }}
{{- end }}
{{- if and .Values.worker.keda.enabled (not .Values.worker.enabled) }}
{{- fail "worker.keda needs worker.enabled" }}
{{- end }}
{{- if .Values.worker.keda.enabled }}
{{- if eq .Values.worker.keda.source "prometheus" }}
{{- $_ := required "worker.keda.prometheus.serverAddress is required with worker.keda.source=prometheus" .Values.worker.keda.prometheus.serverAddress }}
{{- if not .Values.metrics.enabled }}
{{- fail "worker.keda.source=prometheus reads the queue from /metrics, enable metrics as well" }}
{{- end }}
{{- else if eq .Values.worker.keda.source "postgresql" }}
{{- $_ := required "worker.keda.postgresql.connectionKey is required with worker.keda.source=postgresql" .Values.worker.keda.postgresql.connectionKey }}
{{- else }}
{{- fail (printf "worker.keda.source must be postgresql or prometheus, not %q" .Values.worker.keda.source) }}
{{- end }}
{{- end }}
{{- if not (has (include "tutti.webStrategy" .) (list "RollingUpdate" "Recreate")) }}
{{- fail "web.updateStrategy must be RollingUpdate, Recreate or empty" }}
{{- end }}
{{- if and .Values.persistence.existingClaim (ne .Values.persistence.accessMode "ReadWriteMany") .Values.worker.enabled }}
{{- fail "the worker and the web instances share DATA_DIR; with a ReadWriteOnce claim set worker.enabled=false or use a ReadWriteMany claim (persistence.accessMode)" }}
{{- end }}
{{- if and .Values.persistence.existingClaim (ne .Values.persistence.accessMode "ReadWriteMany") (or (gt (int .Values.web.replicas) 1) .Values.web.autoscaling.enabled) }}
{{- fail "several web instances need a ReadWriteMany claim (persistence.accessMode) or S3" }}
{{- end }}
{{- if and (not .Values.migration.enabled) (or (gt (int .Values.web.replicas) 1) .Values.web.autoscaling.enabled) }}
{{- fail "migration.enabled=false lets every web instance migrate on start; that is only safe with one instance" }}
{{- end }}
{{- if .Values.mcp.enabled }}
{{- $audience := required "mcp.audience is required with mcp.enabled: the aud of the access tokens for the MCP server (docs/mcp.md)" .Values.mcp.audience }}
{{- if or (eq $audience .Values.oidc.clientId) (eq $audience (get .Values.config "OIDC_API_AUDIENCE" | toString)) }}
{{- fail "mcp.audience must differ from oidc.clientId and config.OIDC_API_AUDIENCE: the MCP server needs a client of its own, so tokens of the app do not open it" }}
{{- end }}
{{- if and .Values.persistence.existingClaim (ne .Values.persistence.accessMode "ReadWriteMany") }}
{{- fail "the MCP server and the web instances share DATA_DIR; mcp.enabled needs a ReadWriteMany claim (persistence.accessMode) or S3" }}
{{- end }}
{{- end }}
{{- $reserved := list "DATABASE_URL" "BASE_URL" "OIDC_PROVIDER" "OIDC_ISSUER" "OIDC_CLIENT_ID" "STORAGE_BACKEND" "S3_BUCKET" "S3_PREFIX" "S3_ENDPOINT_URL" "S3_REGION" "VALKEY_URL" "MIGRATE_ON_START" "IMPORT_WORKER" "IMPORT_WORKER_THREADS" "METRICS_ENABLED" "MCP_OIDC_AUDIENCE" "MCP_PUBLIC_URL" "DATA_DIR" }}
{{- range $key, $_ := .Values.config }}
{{- if eq $key "DATABASE_URL" }}
{{- fail "config.DATABASE_URL would put the database password into the values; put DATABASE_URL into secrets.existingSecret or use database.existingSecret" }}
{{- end }}
{{- if has $key $reserved }}
{{- fail (printf "config.%s is set by the chart, use the value for it instead" $key) }}
{{- end }}
{{- end }}
{{- end }}

{{/*
Environment of every Tutti container. The Secret comes in through envFrom (tutti.envFrom).
@param .root          the chart context
@param .importWorker  whether this container runs the import thread (IMPORT_WORKER)
*/}}
{{- define "tutti.env" -}}
{{- $v := .root.Values -}}
{{- if $v.database.existingSecret }}
# From the Secret of the database (e.g. <cluster>-app of CloudNativePG); an env entry wins over
# the same key from envFrom. A plain postgresql:// URI works, the app adds the driver.
- name: DATABASE_URL
  valueFrom:
    secretKeyRef:
      name: {{ $v.database.existingSecret }}
      key: {{ required "database.key is required with database.existingSecret" $v.database.key }}
{{- end }}
- name: BASE_URL
  value: {{ $v.baseUrl | quote }}
- name: OIDC_PROVIDER
  value: {{ $v.oidc.provider | quote }}
- name: OIDC_ISSUER
  value: {{ $v.oidc.issuer | quote }}
- name: OIDC_CLIENT_ID
  value: {{ $v.oidc.clientId | quote }}
- name: STORAGE_BACKEND
  value: {{ $v.storage.backend | quote }}
{{- if eq $v.storage.backend "s3" }}
- name: S3_BUCKET
  value: {{ $v.storage.s3.bucket | quote }}
- name: S3_PREFIX
  value: {{ $v.storage.s3.prefix | quote }}
- name: S3_ENDPOINT_URL
  value: {{ $v.storage.s3.endpointUrl | quote }}
- name: S3_REGION
  value: {{ $v.storage.s3.region | quote }}
{{- end }}
{{- if $v.valkey.url }}
- name: VALKEY_URL
  value: {{ $v.valkey.url | quote }}
{{- end }}
# The migration hook brings the schema up to date before new pods start
- name: MIGRATE_ON_START
  value: {{ (not $v.migration.enabled) | toString | quote }}
- name: IMPORT_WORKER
  value: {{ .importWorker | toString | quote }}
- name: IMPORT_WORKER_THREADS
  value: {{ $v.worker.threads | toString | quote }}
- name: METRICS_ENABLED
  value: {{ $v.metrics.enabled | toString | quote }}
{{- with $v.mcp.audience }}
# aud of the members' tokens for the MCP server
- name: MCP_OIDC_AUDIENCE
  value: {{ . | quote }}
{{- end }}
{{- with include "tutti.mcpPublicUrl" .root }}
# Read by the MCP server for the sign-in and by the app for the profile page
- name: MCP_PUBLIC_URL
  value: {{ . | quote }}
{{- end }}
- name: DATA_DIR
  value: /data
{{- range $key, $value := $v.config }}
- name: {{ $key }}
  value: {{ $value | toString | quote }}
{{- end }}
{{- end }}

{{/*
Secret of the installation, every key becomes a variable.
*/}}
{{- define "tutti.envFrom" -}}
- secretRef:
    name: {{ .Values.secrets.existingSecret }}
{{- end }}

{{/*
Writable volumes of a pod with a read-only root file system: /tmp (Tesseract, uploads in
progress, heartbeat of the worker) and /data (DATA_DIR: caches, or all files with local storage).
*/}}
{{- define "tutti.volumes" -}}
- name: tmp
  emptyDir: {}
- name: data
{{- if .Values.persistence.existingClaim }}
  persistentVolumeClaim:
    claimName: {{ .Values.persistence.existingClaim }}
{{- else }}
  emptyDir: {}
{{- end }}
{{- end }}

{{/*
Mounts of the volumes from tutti.volumes.
*/}}
{{- define "tutti.volumeMounts" -}}
- name: tmp
  mountPath: /tmp
- name: data
  mountPath: /data
{{- end }}
