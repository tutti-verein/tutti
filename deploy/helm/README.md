# Tutti in Kubernetes (Helm)

Ein Helm-Chart für Tutti, gedacht als Beispiel und Übung (#188). Für den Eigenbetrieb eines Vereins reicht
Docker Compose ([Betrieb](../../docs/betrieb.md)). Kubernetes lohnt sich erst, wenn mehrere Server, Updates ohne
Unterbrechung oder Autoscaling gebraucht werden, siehe [Skalierung](../../docs/architektur/skalierung.md#laufzeitumgebung).

| Pfad | Inhalt |
|---|---|
| `tutti/` | das Chart: Web-Instanzen, Import-Worker, Migration als Hook, Service, optional MCP-Server, Ingress, HPA, KEDA, ServiceMonitor |
| `tutti/ci/` | Wertedateien, mit denen die CI `helm lint` und `helm template` ausführt |
| `kind/` | Installation und Rauchtest in einem lokalen [kind](https://kind.sigs.k8s.io/)-Cluster |

## Was das Chart anlegt

- **Web** (`<release>-web`): `scripts/start.sh web`, standardmäßig zwei Instanzen hinter dem Service. Rolling
  Update mit `maxUnavailable: 0` (mit einem Volume `ReadWriteOnce` stattdessen `Recreate`), Readiness über
  `/health/ready` (Datenbank erreichbar, Schema nicht älter als der Code), Liveness über `/health/live` (nur der Prozess, ein
  Ausfall der Datenbank startet keine Instanz neu).
- **Worker** (`<release>-worker`): `scripts/start.sh worker`, verarbeitet Importe und große Mappen, verschickt
  Erinnerungen und Mails und gleicht Mitgliedschaften mit der Kartei ab. Mehrere Pods teilen sich die Arbeit sicher. Ist `worker.enabled` aus, arbeiten die Web-Instanzen die
  Aufträge selbst ab (`IMPORT_WORKER=true`).
- **Migration** (`<release>-migrate`): Job als Helm-Hook vor jeder Installation und jedem Upgrade. Schlägt er fehl,
  bricht das Upgrade ab und die alten Pods laufen weiter.
- **MCP-Server** (`<release>-mcp`, Standard aus): `scripts/start.sh mcp` mit eigenem Service auf Port 8000, siehe
  [MCP-Server für KI-Assistenten](#mcp-server-für-ki-assistenten). Readiness über `/health` (Datenbank erreichbar),
  Liveness über die Metadaten der Anmeldung, die keine Datenbank brauchen.
- Optional: Ingress, PodDisruptionBudget (Standard an ab zwei Instanzen), HPA nach CPU für Web und Worker,
  ein KEDA-`ScaledObject` für den Worker, ein `ServiceMonitor` für den Prometheus Operator.

Alle Pods laufen ohne root (uid 1000), mit schreibgeschütztem Dateisystem, ohne Capabilities und ohne
API-Token. Schreibbar sind nur `/tmp` und `/data` (`DATA_DIR`).

## Voraussetzungen

Das Chart bringt keine Datenbank, keinen Cache und keinen Speicher mit, es erwartet sie über ihre Adresse:

- **PostgreSQL** (getestet mit 18), Adresse in `DATABASE_URL` im Secret oder in einem eigenen Secret
  (`database.existingSecret`). Für Ausfallsicherheit mit CloudNativePG, siehe
  [PostgreSQL mit CloudNativePG](#postgresql-mit-cloudnativepg).
- **Objektspeicher** (S3, MinIO, Garage) für die Dateien. Mehrere Pods brauchen einen Speicher, den alle erreichen.
  Alternativ `storage.backend: local` mit einem vorhandenen Volume (`persistence.existingClaim`): mit
  `persistence.accessMode: ReadWriteMany` wie mit S3, mit `ReadWriteOnce` (Standard) nur eine Web-Instanz ohne
  eigenen Worker (`worker.enabled: false`) und ohne MCP-Server. Updates halten dann die alte Instanz an, bevor die neue startet.
- **Valkey** (optional, empfohlen ab zwei Instanzen), damit Rate-Limits und Caches für alle Pods gelten.
- **OIDC-Anbieter**, eingerichtet wie in der [Anmeldung](../../docs/anmeldung.md) beschrieben. Redirect-URI
  `<baseUrl>/auth/callback`, Abmelde-URL `<baseUrl>/auth/logged-out`.
- Kubernetes ab 1.30 (der Web-Pod nutzt `preStop: sleep`), Helm 3 oder 4.

## Installation

Secrets kommen nie in die Werte, sondern aus einem Secret, das vor der Installation existiert (von Hand, mit
External Secrets oder Sealed Secrets). Jeder Schlüssel wird zur Umgebungsvariable gleichen Namens. Von Hand etwa
aus einer Datei `tutti-secrets.env`, die nur der eigene Benutzer lesen kann und die nach dem Anlegen gelöscht wird
(so stehen die Werte nicht in der Shell-Historie):

```sh
# tutti-secrets.env, eine Zeile je Schlüssel:
#   SECRET_KEY=<openssl rand -hex 32>
#   OIDC_CLIENT_SECRET=<client-secret>
#   DATABASE_URL=postgresql+psycopg://tutti:<passwort>@<db-host>:5432/tutti
#   S3_ACCESS_KEY_ID=<key-id>
#   S3_SECRET_ACCESS_KEY=<secret>
#   DATA_ENCRYPTION_KEY=<openssl rand -base64 32 | tr '+/' '-_'>
kubectl create namespace tutti
kubectl -n tutti create secret generic tutti-secrets --from-env-file=tutti-secrets.env
```

Wie jedes Secret gewechselt wird, steht unter [Secrets rotieren](../../docs/betrieb.md#secrets-rotieren). Im Cluster
heißt das: Schlüssel im Secret ändern, dann `kubectl -n tutti rollout restart deployment -l
app.kubernetes.io/instance=tutti`, weil Pods ein geändertes Secret erst nach einem Neustart lesen.

Werte in einer eigenen Datei, z. B. `tutti-values.yaml`:

```yaml
image:
  tag: "<YYYY.MM.N>"
baseUrl: https://tutti.example.org
oidc:
  provider: pocketid
  issuer: https://id.example.org
  clientId: <client-id>
secrets:
  existingSecret: tutti-secrets
storage:
  backend: s3
  s3:
    bucket: tutti
    endpointUrl: https://s3.example.org
valkey:
  url: valkey://<valkey-host>:6379/0
config:
  TZ: Europe/Berlin
  OIDC_ADMIN_GROUPS: tutti-admins
ingress:
  enabled: true
  className: <ingress-class>
  host: tutti.example.org
  tlsSecretName: tutti-tls
```

```sh
helm upgrade --install tutti deploy/helm/tutti -n tutti -f tutti-values.yaml \
  --wait --wait-for-jobs --timeout 15m
```

`--timeout` deckt die Migration (bis zu `migration.activeDeadlineSeconds`, Standard 10 Minuten) und den Rollout ab,
ohne die Angabe gibt Helm nach 5 Minuten auf.

Ein Update ist dasselbe mit neuem `image.tag`: Erst läuft die Migration, dann ersetzt Kubernetes die Pods
nacheinander. Neue Pods bekommen erst Anfragen, wenn `/health/ready` antwortet. Bringt das Release eine Migration mit,
bleiben die alten Pods nach dem Migrations-Job bereit und bedienen weiter, bis die neuen übernehmen (#370). Fehlerfrei
geht das nur, wenn die Migrationen des Releases rückwärtskompatibel sind (Expand/Contract, siehe
[Mehrere Instanzen](../../docs/betrieb.md#mehrere-instanzen)).

Von einer Chart-Version vor 0.3.0:

- `config.MCP_OIDC_AUDIENCE` und `config.MCP_PUBLIC_URL` lehnt das Chart jetzt ab, auch ohne `mcp.enabled`. Die Werte
  gehören nach `mcp.audience` und `mcp.publicUrl`. Die übrigen `MCP_*`-Variablen bleiben unter `config`.
- Wer Werte aus der letzten Installation übernimmt, statt sie mit `-f` anzugeben, nimmt
  `--reset-then-reuse-values`. Mit `--reuse-values` fehlen dem Chart die neuen Standardwerte, es kennt `mcp` nicht und
  bricht ab.

`helm rollback` dreht keine Migration zurück. Nach einem Release ohne Migration ist es unbedenklich. Nach einer
Migration melden sich die Pods zwar bereit, weil ein neueres Schema nicht als Fehler gilt, ob der ältere Code damit
arbeiten kann, ist aber nicht gesagt, und mit `migration.enabled: false` startet er gar nicht. Zurück geht es dann nur
mit der Sicherung von vor dem Update, siehe [Sicherung und Updates](../../docs/sicherung-und-updates.md).

## Werte

Jeder Wert ist in [`tutti/values.yaml`](tutti/values.yaml) kommentiert. Die wichtigsten:

| Wert | Bedeutung |
|---|---|
| `image.repository`, `image.tag` | Image, Standard `ghcr.io/tutti-verein/tutti:latest`; im Betrieb ein Release festlegen oder die Versionslinie (`v1`, `docs/sicherung-und-updates.md`), diese mit `image.pullPolicy=Always`, sonst behalten die Nodes ein altes Image |
| `baseUrl` | öffentliche Adresse (`BASE_URL`), Pflicht |
| `oidc.provider`, `oidc.issuer`, `oidc.clientId` | Anmeldung, Pflicht (außer `provider`) |
| `database.existingSecret`, `database.key` | `DATABASE_URL` aus einem eigenen Secret, etwa `tutti-db-app` mit dem Schlüssel `uri` von CloudNativePG. Leer liest es aus `secrets.existingSecret`. Eine einfache URL `postgresql://…` genügt, die App ergänzt den Treiber |
| `secrets.existingSecret` | Name des Secrets, Pflicht. Erwartet `SECRET_KEY`, `OIDC_CLIENT_SECRET`, `DATABASE_URL` (außer mit `database.existingSecret`), je nach Einrichtung `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `VALKEY_PASSWORD`, `METRICS_TOKEN`, `IMPORT_VISION_API_KEY`, `SMTP_PASSWORD`, `DATA_ENCRYPTION_KEY` (ohne ihn speichert Tutti keine Bankdaten), während eines Schlüsselwechsels `SECRET_KEY_PREVIOUS` und `DATA_ENCRYPTION_KEY_PREVIOUS`, und für KEDA `KEDA_POSTGRES_CONNECTION` |
| `storage.backend`, `storage.s3.*` | `s3` (Standard) oder `local`, Bucket, Präfix, Adresse und Region |
| `persistence.existingClaim`, `persistence.accessMode` | Volume für `DATA_DIR`, Pflicht bei `local`; `ReadWriteOnce` (Standard) erlaubt eine Web-Instanz ohne Worker-Pod und ohne MCP-Server und aktualisiert mit `Recreate` |
| `valkey.url` | `VALKEY_URL`, leer hält Rate-Limits und Caches je Pod |
| `config` | weitere Umgebungsvariablen aus der [Konfiguration](../../docs/konfiguration.md), z. B. `TZ`, `OIDC_ADMIN_GROUPS`, `OIDC_REQUIRED_GROUPS`, `OIDC_API_AUDIENCE`, `QUOTAS_ENABLED`. Variablen, die das Chart selbst setzt, lehnt es hier ab |
| `web.replicas`, `web.autoscaling.*` | Zahl der Web-Instanzen bzw. HPA nach CPU |
| `worker.enabled`, `worker.replicas`, `worker.threads` | Worker-Pods und Aufträge je Pod (`IMPORT_WORKER_THREADS`) |
| `worker.autoscaling.*`, `worker.keda.*` | HPA nach CPU oder KEDA nach der Warteschlange (Postgres oder Prometheus), nur eins von beiden |
| `migration.enabled` | Migration als Hook (Standard). Aus migriert jede Web-Instanz beim Start, das Chart erlaubt das nur mit einer Instanz |
| `ingress.*` | Ingress für `ingress.host`, TLS mit `tlsSecretName` |
| `mcp.enabled`, `mcp.audience`, `mcp.replicas` | MCP-Server einschalten, `aud` seiner Tokens (`MCP_OIDC_AUDIENCE`, Pflicht), Zahl der Instanzen |
| `mcp.ingress.*`, `mcp.publicUrl` | Ohne `mcp.ingress.host` liegt er unter `/mcp` im Ingress der App, mit Host bekommt er einen eigenen. `mcp.publicUrl` (`MCP_PUBLIC_URL`) nur, wenn die Clients eine andere Adresse aufrufen |
| `metrics.enabled`, `metrics.tokenKey`, `metrics.serviceMonitor.*` | `/metrics` einschalten, Token aus dem Secret, ServiceMonitor |

Das Chart bricht beim Rendern mit einer Meldung ab, wenn eine Pflichtangabe fehlt oder Werte nicht zusammenpassen
(etwa lokaler Speicher ohne Volume, KEDA und HPA zugleich).

## MCP-Server für KI-Assistenten

Der [MCP-Server](../../docs/mcp.md) ist optional. Beim OIDC-Anbieter braucht er einen eigenen Client, wie unter
[Anbieter](../../docs/mcp.md#anbieter) beschrieben. Ein weiteres Secret braucht er nicht: Jedes Mitglied meldet sich
selbst an, der Server prüft nur die Access-Tokens, `OIDC_CLIENT_SECRET` ist in seinem Container leer.

```yaml
mcp:
  enabled: true
  # aud der Tokens, je nach Anbieter die Adresse des Servers oder die ID seines Clients
  audience: https://tutti.example.org/mcp
config:
  # je nach Anbieter, siehe docs/mcp.md
  MCP_OIDC_SCOPES: openid profile email groups access
  # schaltet den Abschnitt „KI-Assistent verbinden“ im Profil ein
  MCP_OIDC_CLIENT_ID: <client-id>
  MCP_ASSISTANTS: claude
```

- **Unter dem Host der App (Standard).** Der Ingress der App (`ingress.enabled`) gibt `/mcp`,
  `/.well-known/oauth-protected-resource` und (nur bei Entra ID benutzt) `/.well-known/oauth-authorization-server` an
  den MCP-Server. Die Pfade unter `/.well-known` lesen die Clients vor der Anmeldung: Eine
  Anfrage ohne Token bekommt `401`, und der Header `WWW-Authenticate` zeigt auf
  `https://<host>/.well-known/oauth-protected-resource/mcp`. Diese Adresse beginnt immer an der Wurzel des Hosts, eine
  Regel nur für `/mcp` genügt deshalb nicht.
- **Eigener Host.** Mit `mcp.ingress.host` legt das Chart einen zweiten Ingress mit denselben Pfaden an und setzt
  `MCP_PUBLIC_URL` auf `https://<host>/mcp` (Schema von `baseUrl`). Sinnvoll, wenn der Ingress der App Annotationen
  trägt, die für den MCP-Server nicht passen, etwa eine vorgeschaltete Anmeldung.

  ```yaml
  mcp:
    enabled: true
    audience: https://mcp.example.org/mcp
    ingress:
      host: mcp.example.org
      tlsSecretName: tutti-mcp-tls
  ```

- **Nur über ein Gateway im Cluster** ([Gateway](../../docs/mcp.md#gateway-beispiel-mit-litellm)):
  `mcp.ingress.enabled: false` und die Adresse des Service als `mcp.publicUrl` (`http://<service>:8000/mcp`, `helm status`
  nennt sie).
- **Ohne Ingress des Charts** (Gateway API, eigener Proxy) dieselben beiden Pfade an den Service `<release>-mcp`, Port
  8000, geben.

Einstellungen am Ingress braucht er nicht: Jede Anfrage steht für sich, die Antworten sind JSON, mehrere Instanzen kommen
ohne feste Zuordnung (Sticky Sessions) aus. Öffnet ein Client zusätzlich per `GET` einen Kanal für Meldungen des Servers,
darf ein Timeout ihn trennen, darüber kommt nichts. Der Ingress darf aber `401` nicht durch eine eigene Fehlerseite
ersetzen (bei ingress-nginx `custom-http-errors`), sonst findet der Client die Anmeldung nicht. Ob alles ankommt, zeigen
die beiden Aufrufe unter [Fehlersuche](../../docs/mcp.md#fehlersuche). Beendet sich der Pod mit Exit-Code `78`, nennt sein
Log die falsche Variable.

Seine Readiness prüft nur, ob die Datenbank antwortet, anders als `/health/ready` der Web-Instanzen nicht das Schema. Mit
der Migration als Hook ist das Schema aktuell, bevor die Pods starten. Mit `migration.enabled: false` migriert die
Web-Instanz beim Start, der MCP-Server kann dann schon Anfragen bekommen, während die Migration noch läuft, und einzelne
Aufrufe schlagen bis zu ihrem Ende fehl. Wer das vermeiden will, lässt die Migration als Hook an.

Mit lokalem Speicher braucht der MCP-Server wie der Worker ein Volume mit `ReadWriteMany`, weil er dieselben Dateien
nutzt.

## Worker mit KEDA skalieren

Mit [KEDA](https://keda.sh/) richtet sich die Zahl der Worker nach der Länge der Warteschlange. Standard ist der
Postgres-Scaler: KEDA zählt die wartenden Importe und großen Mappen (`import_jobs` und `folder_exports` mit
`status = 'queued'`) direkt in der Datenbank. Die Verbindung steht als eigener Schlüssel im Secret, weil KEDA die
Schreibweise von SQLAlchemy in `DATABASE_URL` (`postgresql+psycopg://`) nicht versteht:

```sh
kubectl -n tutti create secret generic tutti-secrets … \
  --from-literal=KEDA_POSTGRES_CONNECTION='postgresql://tutti:<passwort>@<db-host>:5432/tutti?sslmode=require'
```

Die Verbindung baut der KEDA-Operator auf, nicht ein Pod von Tutti. Er läuft in seinem eigenen Namespace (meist
`keda`), dort löst sich der Kurzname eines Service wie `db` nicht auf. Liegt die Datenbank im Cluster, steht in
`KEDA_POSTGRES_CONNECTION` deshalb der volle Name, etwa `db.tutti.svc.cluster.local`, auch wenn `DATABASE_URL`
mit `db` auskommt.

```yaml
worker:
  keda:
    enabled: true
    minReplicas: 1
    maxReplicas: 4
    # Wartende Aufträge je Worker-Pod
    threshold: "2"
```

Wer ohnehin Prometheus betreibt, nimmt `source: prometheus` mit `prometheus.serverAddress`. KEDA fragt dann
`max(tutti_import_jobs{status="queued"})` ab, dafür muss Prometheus `/metrics` der Web-Instanzen abfragen
(`metrics.enabled`, etwa über den ServiceMonitor). Jede Instanz liest den Wert aus der Datenbank und meldet
denselben, deshalb `max` und nicht `sum`. Diese Metrik zählt nur Importe, Mappen baut dann der ständig laufende
Worker-Pod.

KEDA richtet sich nach den wartenden, nicht nach den laufenden Aufträgen. Beim Herunterskalieren wartet ein Worker-Pod
bis zu 25 Sekunden (`IMPORT_STOP_TIMEOUT_SECONDS`) auf seinen laufenden Import und beendet sich dann (#371). Den
abgebrochenen Auftrag nimmt ein anderer Worker nach fünf Minuten ohne Lebenszeichen wieder auf, nach drei Versuchen
gilt er als fehlgeschlagen. Ein längerer `cooldownPeriod` macht das seltener.

`minReplicas` ist mindestens `1`, eine `0` lehnt das Chart ab, ebenso bei `worker.replicas` und dem HPA. Der Worker
arbeitet nicht nur die Warteschlange ab, er verschickt auch Erinnerungen, die Mails zu Auslagen und Spenden und gleicht
jede Stunde die Mitgliedschaften mit der Kartei ab. Ohne laufenden Pod fiele das ohne Meldung aus.

## PostgreSQL mit CloudNativePG

[CloudNativePG](https://cloudnative-pg.io/) betreibt Postgres als Cluster aus einem Primary und Replikaten. Fällt
der Primary aus, macht der Operator ein Replikat zum neuen Primary und lenkt den Service `<cluster>-rw` darauf um.
Sicherungen gehen über das [Barman Cloud Plugin](https://cloudnative-pg.io/plugin-barman-cloud/) laufend in einen
S3-Speicher. Ein Beispiel mit drei Instanzen, täglicher Vollsicherung und laufendem WAL-Archiv liegt unter
[`cnpg/cluster.yaml`](cnpg/cluster.yaml), das Zurückspielen auf einen Zeitpunkt unter
[`cnpg/recovery.yaml`](cnpg/recovery.yaml).

Voraussetzungen im Cluster, in dieser Reihenfolge (Versionen wie im kind-Test, `kind/run.sh`):

```sh
kubectl apply --server-side -f https://github.com/cert-manager/cert-manager/releases/download/v1.21.3/cert-manager.yaml
helm upgrade --install cnpg cloudnative-pg --repo https://cloudnative-pg.github.io/charts --version 0.29.2 \
  -n cnpg-system --create-namespace --wait
kubectl apply -f https://github.com/cloudnative-pg/plugin-barman-cloud/releases/download/v0.16.0/manifest.yaml
```

Dann das Secret mit dem Zugang zum Speicher anlegen (siehe Kopf von `cnpg/cluster.yaml`), die Platzhalter in
`cnpg/cluster.yaml` ersetzen und anwenden. Der Operator legt das Secret `tutti-db-app` an, das Chart liest daraus
`DATABASE_URL`:

```yaml
database:
  existingSecret: tutti-db-app
  key: uri
```

Was im Betrieb wichtig ist:

- **Image.** Das Image kommt von CloudNativePG (`ghcr.io/cloudnative-pg/postgresql`) mit vollem Tag
  (`18.7-standard-trixie`), nicht `pgautoupgrade` wie in der Compose. Ein Minor-Update ist ein neuer Tag in
  `imageName`, der Operator tauscht dann erst die Replikate und schaltet zuletzt den Primary um. Ein Major-Update
  folgt der [Anleitung des Operators](https://cloudnative-pg.io/documentation/current/postgres_upgrades/).
- **Failover.** Die App merkt den Wechsel des Primary an abgebrochenen Verbindungen. Lesende Anfragen wiederholt sie
  einmal, alle anderen beantwortet sie für die wenigen Sekunden mit `503` und `Retry-After` (siehe
  [Ausfall der Datenbank](../../docs/betrieb.md#ausfall-der-datenbank)). Pods starten dabei nicht neu, weil die
  Liveness-Probe die Datenbank nicht fragt.
- **Sicherung.** Das WAL geht laufend in den Speicher, `ScheduledBackup` legt täglich eine Vollsicherung an (vom
  Replikat). `retentionPolicy` im `ObjectStore` bestimmt, wie weit zurück man zurückspielen kann. Die Dateien
  der App liegen im S3-Bucket der App und brauchen ihre eigene Sicherung (siehe
  [Sicherung und Updates](../../docs/sicherung-und-updates.md)).
- **Zurückspielen.** CloudNativePG spielt nie in einen laufenden Cluster zurück, sondern legt einen neuen an
  (`cnpg/recovery.yaml`, mit `targetTime` auf einen Zeitpunkt). Danach `database.existingSecret` auf
  `tutti-db-restored-app` stellen, `helm upgrade`, prüfen, erst dann den alten Cluster löschen. Der neue Cluster
  archiviert unter eigenem Namen (`serverName`), die Sicherungen des alten bleiben unangetastet.

## Ausprobieren mit kind

`kind/run.sh` legt einen lokalen Cluster an und prüft das Chart von Anfang bis Ende. Gebraucht werden Docker,
[kind](https://kind.sigs.k8s.io/docs/user/quick-start/#installation), `kubectl` und `helm`, auf dem Mac etwa mit
`brew install kind kubectl helm`. Es läuft auf `arm64` (Mac) und `amd64` (Linux) und baut das Image für die eigene
Architektur, so lassen sich beide Varianten des Images prüfen.

```sh
sh deploy/helm/kind/run.sh                 # Image aus dem Checkout bauen
sh deploy/helm/kind/run.sh --image ghcr.io/tutti-verein/tutti:<YYYY.MM.N>
sh deploy/helm/kind/run.sh --keda          # zusätzlich KEDA, Worker nach der Warteschlange
sh deploy/helm/kind/run.sh --cnpg          # Postgres mit CloudNativePG, dann Failover und Zurückspielen
sh deploy/helm/kind/run.sh --keep          # Cluster stehen lassen
sh deploy/helm/kind/run.sh --clean         # Cluster löschen
```

Ablauf:

1. Cluster `tutti` anlegen (oder den vorhandenen nehmen), Image bauen bzw. holen und in den Cluster laden.
2. Postgres (`pgautoupgrade`), Valkey und [moto](https://github.com/getmoto/moto) als S3 aus
   `kind/dependencies.yaml` starten, Bucket anlegen, Secret mit frischen Werten erzeugen.
3. `helm install` mit `kind/values.yaml`: zwei Web-Instanzen, zwei Worker, Migration als Hook. Mit `--keda`
   installiert das Skript vorher KEDA, der Worker skaliert dann zwischen einem und drei Pods, und das Skript wartet,
   bis das `ScaledObject` die Datenbank erreicht.
4. Demo-Daten einspielen (`python -m tutti.seed`) und Rauchtest (`kind/smoke.py`): Ein Web-Pod legt einen
   Importauftrag mit einer erfundenen Stimme an, ein Worker-Pod muss ihn abschließen, die Dateien müssen im Bucket
   liegen.
5. `helm upgrade` mit Neustart aller Pods, während ein Pod fünfmal je Sekunde `/health/ready` über den Service
   abfragt. Jede Antwort außer 200 zählt als Ausfall, das Skript endet dann mit Fehler.
6. Mit `--cnpg` statt des einzelnen Postgres-Pods: cert-manager, der Operator, das Barman Cloud Plugin und ein
   Cluster mit drei Instanzen aus `kind/cnpg.yaml`, gesichert nach moto. Nach Schritt 5 führt `kind/cnpg.sh` zwei
   Prüfungen aus (allein aufrufbar auf einem mit `--keep` stehen gelassenen Cluster):
   - **Failover:** Während ein Pod `/health/ready` abfragt, wird der Primary gelöscht. Ein Replikat muss
     übernehmen, die App muss danach wieder mit 200 antworten, und kein Pod der App darf neu starten. Das Skript
     nennt, wie lange die App mit 503 geantwortet hat.
   - **Zurückspielen auf einen Zeitpunkt:** Vollsicherung, eine Markierungszeile, der Zeitpunkt, eine zweite Zeile,
     dann ein neuer Cluster aus der Sicherung bis zu diesem Zeitpunkt. Er muss nur die erste Zeile enthalten, und
     `start.sh check` (Prüfung der Wiederherstellung, siehe [Sicherung und Updates](../../docs/sicherung-und-updates.md))
     muss ihn annehmen.
7. Cluster löschen, außer mit `--keep`. Mit `--keep` ist die App unter `http://localhost:8000` erreichbar nach
   `kubectl -n tutti port-forward svc/tutti 8000:80`. Anmelden geht dort nicht, der Anbieter in `kind/values.yaml`
   ist nur ein Platzhalter.

Die CI führt nur `helm lint` und `helm template` mit den Dateien aus `tutti/ci/` und `kind/values.yaml` aus, einen
Cluster startet sie nicht.
