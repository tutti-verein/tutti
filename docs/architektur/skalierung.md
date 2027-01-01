# Skalierung

Analyse, wie Tutti mit mehreren hundert Gruppen und je Gruppe Dutzenden Endgeräten betrieben
werden kann: was die heutige Architektur schon mitbringt, was umgebaut werden muss, wie Kontingente,
Updates und der Lebenszyklus eines Kontos laufen und wie Ausfälle abgefangen werden.

Stand 16.11.2026, auf Basis von `develop`. Das Dokument ist ein **Konzept, keine Freigabe**. Es
vertieft die Phasen „Mandanten und Betrieb“ und „Skalierung“.

**Rahmen (Entscheidung vom 16.11.2026, #187):** Tutti ist und bleibt ausschließlich zum
Selbsthosten gedacht und wird aus rechtlichen Gründen nie als kommerzieller oder öffentlicher Dienst
betrieben. Es gibt keine Abrechnung, keine Selbstanlage durch Fremde und keine Zusagen gegenüber
Dritten. Die skalierbare Architektur (Compose, Kubernetes, viele Gruppen) bleibt Ziel, aber als
Übung und Nachweis, nicht für einen Betreiber. Wo dieses Dokument von „Mandanten“ spricht, sind
Gruppen und Konten (Vereine, Verbände) einer selbst betriebenen Installation gemeint. Dasselbe
Image, jede Funktion hat einen Standard, mit dem eine bestehende Installation unverändert läuft.

Entschieden am 12.11.2026: Konten, Kontingente, Statistiken, Metriken und skalierbare Import-Worker
gehören zu „Mandanten und Betrieb“ und sind umgesetzt. Alles läuft auch mit Docker Compose,
Kubernetes ist keine Voraussetzung (siehe [Funktionen im Eigenbetrieb](#funktionen-im-eigenbetrieb)
und [Laufzeitumgebung](#laufzeitumgebung)).

## Inhalt

1. [Kurzfassung](#kurzfassung)
2. [Annahmen zur Last](#annahmen-zur-last)
3. [Bewertung der heutigen Architektur](#bewertung-der-heutigen-architektur)
4. [Zielarchitektur](#zielarchitektur)
5. [Mandantentrennung bei mehreren Konten](#mandantentrennung-bei-mehreren-konten)
6. [Kontingente](#kontingente)
7. [Statistiken](#statistiken)
8. [Funktionen im Eigenbetrieb](#funktionen-im-eigenbetrieb)
9. [Updates und Lebenszyklus](#updates-und-lebenszyklus)
10. [Ausfall und Lastverteilung](#ausfall-und-lastverteilung)
11. [Laufzeitumgebung](#laufzeitumgebung)
12. [Beobachtbarkeit und Betrieb](#beobachtbarkeit-und-betrieb)
13. [Fahrplan](#fahrplan)
14. [Offene Entscheidungen](#offene-entscheidungen)

## Kurzfassung

- **Die Last ist klein, die Daten sind es nicht.** Mehrere hundert Gruppen erzeugen in der Spitze
  wenige hundert Anfragen pro Sekunde, das tragen eine Handvoll App-Instanzen und eine
  Postgres-Instanz. Kosten und Risiken liegen woanders: im Speicher der PDFs (Terabyte), im
  Datenverkehr beim Synchronisieren der Endgeräte und in der Texterkennung des Import-Assistenten,
  die beim Einstieg eines Vereins Dutzende CPU-Stunden braucht.
- **Die Grundlage stimmt.** Sitzungen sind signierte Cookies, Postgres ist die einzige Datenhaltung,
  die Import-Warteschlange verträgt schon mehrere Worker (`FOR UPDATE SKIP LOCKED`), jede Tabelle
  hängt an `group_id`, die Mandantentrennung ist zentral (`access.py`) und per Routen-Sweep getestet,
  alles kommt aus Umgebungsvariablen, und es gibt eine versionierte API mit OpenAPI-Schema.
- **Was die horizontale Skalierung blockierte:** Dateien im lokalen `DATA_DIR`, der Import-Worker als
  Thread im App-Prozess, Migrationen beim Start jeder Instanz, „Meine Mappe“ im Arbeitsspeicher und
  ein Proxy, der Weiterleitungs-Headern von jeder Adresse vertraut. Der Fahrplan führt, was davon
  umgesetzt ist.
- **Was bei vielen Gruppen fehlte:** Rechte und Mitgliedschaften kamen nur aus OIDC-Gruppen
  („Mandanten und Betrieb“ löst das), Stückekatalog und Synonyme waren global und von jeder Gruppe aus
  änderbar, es gab keine Ebene „Konto“ über den Gruppen und keine Fairness zwischen Gruppen in der
  Import-Warteschlange.
- **Zielarchitektur:** zustandslose App-Instanzen hinter einem Lastverteiler, eigene Import-Worker,
  die nach Länge der Warteschlange skalieren, S3-kompatibler Objektspeicher hinter einer
  Speicherschnittstelle, Postgres hochverfügbar mit Verbindungspool, Valkey optional für Rate-Limits
  und geteilte Caches.
- **Konten und Kontingente:** Ein „Konto“ (meist ein Verein oder Verband) besitzt eine oder mehrere
  Gruppen. Kontingente (`QUOTAS_ENABLED`) gelten pro Konto, gezählt werden Speicher, Mitglieder,
  Gruppen und Importseiten. Sie sind ein Werkzeug des App-Admins: Er setzt die Grenzen, etwa um den
  Speicher eines Servers auf Vereine aufzuteilen.
- **Eigenbetrieb und Compose:** Die App bleibt neutral gegenüber dem Orchestrator, Docker Compose
  trägt den vollen Funktionsumfang auf einem Server. Kubernetes (Helm-Chart, #188) ist eine Übung für
  Ausfallsicherheit und Skalierung über mehrere Knoten.
- **Übung und Nachweis:** Die Phase „Skalierung“ (#142, #143, #188, #189) belegt die
  Architektur mit Postgres-Failover, Login unter Last, Helm-Chart und einem Lasttest mit etwa 300
  Gruppen.

## Annahmen zur Last

Die Zahlen sind Schätzungen und Übungsziel, keine Messung. Sie bestimmen, wo sich Aufwand lohnt.
Gemessen wird im Lasttest mit synthetischen Daten (#189).

| Größe | Annahme | Herleitung |
|---|---|---|
| Konten (Vereine) | 300 bis 800 | Übungsziel „mehrere hundert“ |
| Gruppen | 500 bis 1.500 | 1 bis 3 Gruppen je Verein (Orchester, Jugend, Big Band) |
| Benutzer | 15.000 bis 40.000 | 30 bis 50 Mitglieder je Gruppe, Mehrfachmitgliedschaften abgezogen |
| Endgeräte | 10.000 bis 30.000 | „Dutzende“ je Konto: iPad am Pult, Handy, Rechner des Notenwarts |
| Notensätze je Gruppe | 300 bis 3.000 | typische Archive von Blasorchestern |
| Speicher je Gruppe | 1 bis 20 GB, im Mittel etwa 5 GB | 15 bis 25 Stimmen je Notensatz, 150 KB (Textebene) bis 2 MB (Scan) je Stimme |
| Speicher gesamt | 3 bis 15 TB netto | mal 2 bis 3 durch Replikation und Sicherung |
| Metadaten in Postgres | wenige GB | Stücke, Notensätze, Setlists, Importseiten mit Kopftext |

**Lastprofil.** Musikvereine proben abends, fast alle in derselben Zeitzone. Die Spitze liegt an
Wochentagen zwischen 18 und 21 Uhr, dazu kommen Spitzen vor Konzerten und Festen am Wochenende,
wenn eine ganze Gruppe ihre Mappe lädt. Nachts ist fast nichts los, dort haben Wartung,
Sicherungen und große Importe Platz.

**Anfragen.** Wenn in der Spitze 20 % der Geräte aktiv sind und jedes etwa alle 15 Sekunden eine
Anfrage stellt, sind das 150 bis 400 Anfragen pro Sekunde. Eine Instanz mit 2 CPUs schafft bei
synchronem SQLAlchemy grob 100 bis 300 einfache Anfragen pro Sekunde, die Trigramm-Suche weniger.
Drei bis sechs Instanzen reichen also, mit Reserve für den Ausfall einer Zone.

**Datenverkehr.** Lädt ein Gerät das Archiv seines Instruments offline (Ziel der nativen App), sind
das bis zu 1 GB. 20.000 Geräte, die einmal alles laden, erzeugen 20 TB Datenverkehr. Ohne
Delta-Synchronisation wiederholt sich das bei jeder Neuinstallation. Danach ist der laufende Verkehr
klein, weil sich Noten selten ändern. **Delta-Abgleich und ETags (optional ein CDN vor den PDFs) sind deshalb
wichtiger als mehr App-Instanzen.**

**Texterkennung.** Eine Seite braucht mit Drehungserkennung (vier Durchläufe mit 120 dpi, dann der
Kopf mit 300 dpi) grob 2 bis 6 Sekunden CPU. Ein Verein, der beim Einstieg 1.000 Notensätze mit je
20 Seiten importiert, erzeugt 20.000 Seiten, also 10 bis 30 CPU-Stunden. Kommen 50 neue Vereine in
einem Monat, sind das über 1.000 CPU-Stunden in Schüben. Das ist der größte Rechenaufwand der
App und gehört in die Kontingente.

## Bewertung der heutigen Architektur

### Was die Skalierung schon trägt

| Eigenschaft | Wo | Warum es hilft |
|---|---|---|
| Sitzung als signiertes Cookie | `main.py` (`SessionMiddleware`), `auth/session.py` | Keine Sitzung auf dem Server, jede Instanz bedient jede Anfrage, kein Sticky Routing |
| Postgres als einzige Datenhaltung | Projektplan, „Valkey, Sitzungen und Warteschlange“ | Ein Ort für Konsistenz, Sicherung und Replikation |
| Warteschlange in Postgres mit `SKIP LOCKED` | `modules/importer/service.py` (`claim_next`, `requeue_stale`) | Beliebig viele Worker ohne Redis, abgestürzte Aufträge werden wieder eingereiht |
| Worker abschaltbar | `IMPORT_WORKER` | Derselbe Code läuft schon heute als eigener Prozess aus demselben Image |
| `group_id` an allem, zusammengesetzte Fremdschlüssel | `models/catalog.py` (`uq_score_sets_group_id_id`) | Referenzen bleiben in einer Gruppe, Grundlage für Row-Level-Security und spätere Aufteilung |
| Rechte an einer Stelle, Routen-Sweep | `access.py`, `tests/test_tenant_isolation.py`, `tests/test_api_isolation.py` | Neue Routen sind automatisch geprüft, fremde Ids ergeben 404 |
| Module mit Schalter je Gruppe | `modules/__init__.py` (`ModuleSpec`, `enabled_modules`) | Module lassen sich je Gruppe schalten, ohne dass der Kern Fachlogik kennt |
| Konfiguration nur aus der Umgebung | `config.py` | Gleiches Image in jeder Umgebung, Zwölf-Faktor-tauglich |
| Dateien mit Prüfsumme, Größe, Seitenzahl | `ScoreFile` (`sha256`, `size_bytes`, `page_count`) | Speicherverbrauch ist ohne Dateisystem zählbar, Inhalte sind eindeutig adressierbar |
| ETag auf ausgelieferten Dateien | `responses.py` (`file_with_etag`) | Geräte laden Unverändertes nicht noch einmal |
| API `/api/v1` mit Schema und Versionsregel | `api/`, `docs/api/` | Native Apps und Server lassen sich getrennt aktualisieren |
| Ein Image für x86 und ARM64 | `Dockerfile` | Freie Wahl der Maschinen bei jedem Hoster |

### Was umgebaut werden muss

Sortiert nach Wirkung. Die Spalte „Issue“ nennt das zugehörige Issue. Befunde, die vorher kein Issue
hatten, bekamen eines (#151 bis #156). Sie stehen im Meilenstein „Mandanten und Betrieb“, #142 in „Skalierung“.

| # | Befund | Wo | Folge bei vielen Gruppen | Issue |
|---|---|---|---|---|
| B1 | Rechte und Mitgliedschaft kamen aus OIDC-Gruppen (behoben, der Anbieter vergibt nur noch den App-Admin) | früher `auth/oidc.py` (`sync_oidc_memberships`) | Hunderte Gruppen müssten im IdP gepflegt werden, nicht betreibbar | #133 bis #136 |
| B2 | Dateien im lokalen `DATA_DIR` | `storage.py` und 9 weitere Dateien mit `data_dir` | Eine zweite Instanz sieht die Dateien der ersten nicht | #140 |
| B3 | Import-Worker als Thread im App-Prozess | `modules/importer/__init__.py`, `ImportWorker` | OCR-Last bremst Web-Anfragen derselben Instanz, Skalierung nur gemeinsam | #140 |
| B4 | Migrationen beim Start jeder Instanz | `scripts/start.sh` (`alembic upgrade head`) | Parallele Starts migrieren gleichzeitig, alte Instanzen laufen während des Rollouts gegen das neue Schema | #140 |
| B5 | Stückekatalog global und von jeder Gruppe änderbar | `models/catalog.py` (`Piece`), `catalog/routes.py:387` (`apply_piece_fields(score_set.piece, …)`) | Gruppe A ändert Titel und Komponist eines Stücks, das Gruppe B auch nutzt; die Vorschläge beim Anlegen zeigen Einträge fremder Mandanten | #151 |
| B6 | Instrumente und Synonyme global, Importe lernen Synonyme dazu | `models/instrument.py`, `modules/importer/confirm.py` | Bestätigungen eines Mandanten ändern die Erkennung aller anderen, Missbrauch möglich | #152 |
| B7 | Keine Ebene „Konto“ über der Gruppe | `models/group.py` | Kontingente und Katalog pro Verein mit mehreren Gruppen nicht abbildbar | #163 |
| B8 | Import-Warteschlange streng nach Alter | `service.py` (`claim_next`, `order_by(created_at)`) | Ein Mandant mit 500 PDFs blockiert alle anderen stundenlang | #153 |
| B9 | „Meine Mappe“ baut PDF und ZIP im Speicher | `modules/noten/folder/service.py` (`merged_pdf`, `zip_archive`, `io.BytesIO`) | Mehrere Downloads vor einem Konzert sprengen das Speicherlimit (heute 1 GB je Container) | #154 |
| B10 | Weiterleitungs-Header von jeder Adresse | `scripts/start.sh` (`--forwarded-allow-ips '*'`) | Client-Adresse fälschbar, Rate-Limits pro Adresse wirkungslos | #141 |
| B11 | `/health` prüft die Datenbank | `main.py` | Als Liveness-Probe startet ein Datenbankausfall alle Instanzen neu; es fehlt eine getrennte Readiness | #140 |
| B12 | Ein einzelner `SECRET_KEY` | `main.py` | Rotation meldet alle Benutzer ab, kein gleitender Schlüsselwechsel | #155 |
| B13 | Verbindungspool mit Standardwerten | `main.py` (`create_engine`) | 40 Threads für synchrone Routen teilen sich 5 + 10 Verbindungen, unter Last warten Anfragen auf den Pool | #142 |
| B14 | Caches für JWKS und Userinfo im Prozess (behoben: Discovery und JWKS über Valkey geteilt, letzte Schlüssel bleiben bei Ausfall in Gebrauch) | `api/tokens.py` | Je Instanz ein eigener Abruf beim IdP, bei Ausfall keine Schlüssel | #141, #143 |
| B15 | Keine Metriken | — | Kein Autoscaling nach Last oder Warteschlange, keine Verbrauchszahlen je Mandant | #156 |

B5 und B6 sind für eine Installation mit einem Verein gewollt (er teilt seinen Katalog zwischen
eigenen Gruppen) und deshalb keine Fehler. Sobald eine Installation mehrere Konten trägt, sind sie eine Lücke in der
Mandantentrennung, siehe [unten](#mandantentrennung-bei-mehreren-konten).

## Zielarchitektur

```mermaid
flowchart LR
    subgraph Clients
        Web[Browser]
        App[Native App<br/>iPad, iPhone, Mac]
    end

    Proxy[Reverse-Proxy,<br/>TLS]
    Web --> Proxy
    App --> Proxy

    subgraph Standort
        LB[Lastverteiler]
        A1[App 1]
        A2[App 2]
        A3[App n]
        W1[Import-Worker 1..n]
        PGB[PgBouncer]
        PG[(Postgres primär<br/>+ synchrone Replik)]
        VK[(Valkey<br/>optional)]
        S3[(Objektspeicher)]
    end

    Proxy --> LB
    LB --> A1 & A2 & A3
    A1 & A2 & A3 --> PGB
    W1 --> PGB
    PGB --> PG
    A1 & A2 & A3 --> VK
    A1 & A2 & A3 --> S3
    W1 --> S3
    Proxy -. signierte Links .-> S3

    IdP[OIDC-Anbieter]
    A1 -. Login, JWKS .-> IdP
```

### App-Instanzen

- **Zustandslos.** Kein Zustand außer Caches zur Beschleunigung. Jede Instanz darf jederzeit
  beendet werden.
- **Ein Prozess je Container**, skaliert wird über die Anzahl der Container, nicht über
  `uvicorn --workers`. So passen Speicherlimit und Autoscaling zusammen.
- **Pool richtig dimensionieren:** `pool_size` etwa gleich der Zahl der Threads für synchrone
  Routen (AnyIO-Standard 40) oder die Threads auf den Pool begrenzen. Beides als Umgebungsvariable
  (`DB_POOL_SIZE`, `DB_MAX_OVERFLOW`), Standard wie heute.
- **Vor Postgres sitzt PgBouncer** im Transaktionsmodus. 10 Instanzen mal 40 Verbindungen sind sonst
  400 Verbindungen auf dem Primärknoten. Mit psycopg 3 entweder serverseitige Prepared Statements
  ausschalten (`prepare_threshold=None`) oder einen PgBouncer ab 1.21 mit Unterstützung dafür nutzen.
- **Health und Readiness getrennt (B11):** `/health/live` antwortet ohne Datenbank, `/health/ready`
  prüft Datenbank und Objektspeicher. Der Lastverteiler nimmt eine Instanz aus der Verteilung, wenn
  sie nicht bereit ist, ein Datenbankausfall startet aber nicht alle Instanzen neu. `/health` bleibt
  für die Docker-Healthcheck-Zeile.
- **Vertrauenswürdige Proxys konfigurierbar (B10):** `FORWARDED_ALLOW_IPS` als Variable, Standard
  `*` wie heute, bei mehreren Instanzen die Adressen des Lastverteilers.
- **Gleitender Schlüsselwechsel (B12):** `SECRET_KEY` plus optional `SECRET_KEY_PREVIOUS`. Signiert
  wird mit dem neuen Schlüssel, geprüft mit beiden. Nach 24 Stunden (Lebensdauer eines Logins) fällt
  der alte weg. Starlettes `SessionMiddleware` kennt nur einen Schlüssel, das braucht eine kleine
  eigene Middleware auf Basis von `itsdangerous`.

### Speicherschnittstelle und Objektspeicher (B2)

Eine Schnittstelle `FileStore` im Kern mit zwei Umsetzungen: `LocalFileStore` (heutiges `DATA_DIR`,
Standard) und `S3FileStore` (jeder S3-kompatible Speicher). Auswahl über `STORAGE_BACKEND=local|s3`
und `S3_ENDPOINT`, `S3_BUCKET`, `S3_REGION`; die Zugangsdaten nur aus `.env.local` oder einem
Secret.

| Methode | Zweck |
|---|---|
| `put(key, stream) -> StoredObject` | Schreiben mit Prüfsumme und Größe, beim lokalen Speicher wie heute über `.partial` und Umbenennen |
| `open(key) -> Stream` | Lesen für die Verarbeitung (Import, Mappe, Vorschau) |
| `delete(key)`, `delete_prefix(prefix)` | Löschen einer Datei oder eines ganzen Mandanten |
| `serve(request, key, filename) -> Response` | Ausliefern: lokal als `FileResponse` mit ETag, bei S3 als Weiterleitung auf einen signierten Link |
| `stat(key)`, `list(prefix)` | Abgleich von Zählern und Aufräumen verwaister Dateien |

- **Schlüssel** bleiben wie die heutigen Pfade: `groups/<group_id>/score-sets/<score_set_id>/<stored_name>`,
  `groups/<group_id>/imports/<job_id>/…`, `users/<user_id>/avatar…`. Der Mandant steht vorne, damit
  Export, Löschen und Zählen mit einem Präfix gehen.
- **Ausliefern:** Die Route prüft wie heute die Gruppe (`GroupAccess`), danach leitet sie mit 302
  auf einen signierten Link weiter, der 60 bis 300 Sekunden gilt und den Downloadnamen per
  `response-content-disposition` mitbringt. Der Link ist an den Schlüssel gebunden, nicht an die
  Person. Wer ihn weitergibt, gibt eine Datei für wenige Minuten weiter, so viel wie mit einem
  Download auch. Die CSP muss den Host des Speichers bzw. CDN erlauben.
- **CDN (optional):** Vor dem Objektspeicher ein CDN, das signierte Links versteht oder die Signatur
  an der Edge prüft. Tutti liefert dann kaum noch Bytes selbst aus.
- **Reihenfolge beim Schreiben:** erst die Datei, dann der Commit. Schlägt der Commit fehl, wird
  die Datei gelöscht (so arbeitet `confirm.py` schon). Was dabei trotzdem liegen bleibt, räumt ein
  nächtlicher Abgleich auf (Datei ohne Zeile, älter als 24 Stunden).
- **Verarbeitung ohne lokale Pfade:** pypdf und PyMuPDF lesen aus Streams. Wo ein Pfad gebraucht
  wird, schreibt der Worker in ein temporäres Verzeichnis, das nach dem Auftrag verschwindet.
- **Wahl des Speichers:** Tutti verlangt nur die S3-API. Infrage kommen ein Objektspeicher
  des Hosters oder ein selbst betriebener, verteilter Speicher wie Garage (AGPL) oder Ceph RGW.
  Bei MinIO vorher Lizenz und Stand der Community-Ausgabe prüfen, dort hat sich 2025 einiges
  geändert.

### „Meine Mappe“ ohne Arbeitsspeicher (B9)

`merged_pdf` und `zip_archive` schreiben heute in einen `BytesIO`. Im Zielbild:

1. Der Plan der Mappe bekommt einen Schlüssel aus den `sha256` der enthaltenen Dateien und dem
   Format. Gleicher Plan, gleiche Datei: Zwanzig Klarinetten einer Gruppe laden dieselbe Mappe, sie
   entsteht einmal.
2. Die Mappe wird in eine temporäre Datei geschrieben (oder als ZIP gestreamt) und unter
   `groups/<group_id>/cache/folders/<schlüssel>.pdf` abgelegt, mit Ablauf nach einigen Tagen.
3. Ausgeliefert wird wie jede Datei über `serve`.
4. Umgesetzt für große Mappen (#408): Was über 30 MB hat und nicht im Cache liegt, baut der Worker
   (Tabelle `folder_exports`, eigener Thread neben den Import-Threads, bis 500 MB) und legt es mit S3
   zusätzlich unter `<group>/cache/…` im Bucket ab, damit jede Instanz es ausliefert.

Für die native App ist das ohnehin der falsche Weg: Sie lädt Einzelstimmen und setzt die Mappe
selbst zusammen. Dafür braucht die API einen Delta-Abgleich, siehe
[Endgeräte](#endgeräte-und-synchronisation).

### Import-Worker (B3, B8)

- **Eigener Container** aus demselben Image: `IMPORT_WORKER=true` dort, `false` in den
  App-Containern. Ein Startbefehl `tutti-worker` (oder `python -m tutti.worker`) startet nur
  die Schleife, ohne Webserver, mit eigenem Health-Endpunkt oder Datei-Heartbeat.
- **Skalieren nach Warteschlange, ohne Orchestrator:** Der Worker-Container führt selbst einen Pool
  von Prozessen zwischen `IMPORT_WORKER_MIN` (Standard 1) und `IMPORT_WORKER_MAX` (Standard 1, also
  wie heute). Ein kleiner Steuerprozess vergleicht alle paar Sekunden die wartenden Aufträge
  (`SELECT count(*) FROM import_jobs WHERE status = 'queued'`) mit den laufenden Prozessen, startet
  bei Bedarf weitere und beendet Prozesse, die einige Minuten nichts zu tun hatten. Prozesse statt
  Threads, weil Tesseract und PyMuPDF CPU-gebunden sind. Die Obergrenze richtet sich nach dem
  CPU-Limit des Containers. Das funktioniert mit Compose, Swarm und Kubernetes gleich. Unter
  Kubernetes kann zusätzlich KEDA mit demselben Postgres-Scaler die Zahl der Pods steuern, dann
  bleibt der Pool je Pod klein.
- **Mehrere Worker-Container** gehen schon heute (`FOR UPDATE SKIP LOCKED`), etwa
  `docker compose up -d --scale worker=3` für mehrere Server-Kerne oder Hosts.
- **Fairness zwischen Mandanten:** `claim_next` nimmt nicht mehr den ältesten Auftrag überhaupt,
  sondern den ältesten Auftrag der Gruppe, die am längsten nichts bekommen hat, und höchstens
  `IMPORT_MAX_RUNNING_PER_GROUP` (z. B. 2) gleichzeitig je Gruppe. Das geht weiter mit
  `FOR UPDATE SKIP LOCKED`, etwa über eine Unterabfrage mit `DISTINCT ON (group_id)` und einer
  Spalte `last_claimed_at` an einer kleinen Tabelle je Gruppe.
- **Granularität:** Ein Auftrag ist heute eine ganze Datei. Bei sehr großen Gesamt-PDFs (300
  Seiten) läuft ein Auftrag lange und wird nach einem Absturz ganz wiederholt. Später lassen sich
  die Seiten in Abschnitte teilen, die einzeln gespeichert werden (`import_pages` hat den Text je
  Seite schon), damit ein Neustart dort weitermacht.
- **Kontingent:** Importseiten pro Monat zählen ins Kontingentprofil, siehe
  [Kontingente](#was-gezählt-wird).

### Valkey (optional, #141)

Valkey übernimmt nur, was mehrere Instanzen teilen müssen, und ist nie für die Korrektheit nötig:

- Rate-Limits für Anmeldung, Upload und API, je Benutzer und je Adresse
- geteilter Cache für Mitgliedschaft und Rollen mit Versionsschlüssel an der Gruppe (nach #133)
- Sperren für Aufgaben, die nur eine Instanz zur Zeit ausführen darf (nächtlicher Abgleich,
  Aufräumen), alternativ Advisory Locks in Postgres
- Ohne `VALKEY_URL` fallen Rate-Limits auf Speicher im Prozess zurück (gelten dann je Instanz) und
  Caches entfallen

### Postgres (#142)

- **Betrieb:** Für Kubernetes passt der Operator CloudNativePG (Apache 2.0): Primärknoten mit
  synchroner Replik in einer anderen Zone, automatischer Failover innerhalb des Standorts,
  Sicherung als Basis-Backup plus fortlaufendes WAL-Archiv in den Objektspeicher (Wiederherstellung
  auf einen Zeitpunkt), eingebauter PgBouncer (`Pooler`). Ohne Kubernetes leistet Patroni dasselbe. In Compose gibt es den Failover nicht, dort sichert das
  Profil `backup` die Datenbank auf einen Zeitpunkt (WAL-Archiv in den Objektspeicher). Umsetzung,
  Failover-Test in kind und automatische Prüfung der Wiederherstellung: #142 (Übung).
  Tutti verlangt weiter nur `DATABASE_URL`.
- **`pgautoupgrade` bleibt in Compose.** Im HA-Betrieb übernimmt der Operator das Major-Update,
  die Ausnahme gehört nach dem Projektplan per PR ins `engineering-handbook`.
- **Verhalten der App beim Failover:** `pool_pre_ping=True` ist gesetzt. Dazu kommen kurze
  Verbindungs- und Anweisungs-Timeouts (`connect_timeout`, `statement_timeout`) und eine Wiederholung
  lesender Anfragen bei abgebrochener Verbindung. Schreibende Anfragen werden nicht automatisch
  wiederholt, der Benutzer sieht eine Fehlerseite und versucht es erneut.
- **Lesende Repliken** sind in dieser Größe nicht nötig. Falls doch: nur für Suche und Listen, nie
  direkt nach einem Schreibzugriff desselben Benutzers.
- **Größe:** Die Metadaten bleiben im einstelligen GB-Bereich. Ein Primärknoten mit 4 bis 8 vCPU
  und 16 bis 32 GB RAM hält alles im Speicher. Postgres ist hier kein Engpass, sondern eine Frage
  der Verfügbarkeit.

### Endgeräte und Synchronisation

Dutzende Geräte je Konto heißt vor allem: viele Geräte, die dieselben Dateien offline halten wollen.

- **Delta-Abgleich in der API** (neu, additive Erweiterung von `/api/v1`): `GET /api/v1/g/{slug}/sync?since=<cursor>`
  liefert geänderte und gelöschte Notensätze, Stimmen und Setlists seit einem Cursor (fortlaufende
  Änderungsnummer je Gruppe). Die App lädt nur, was sich geändert hat, und erkennt Gelöschtes.
- **Inhaltsadressierte Dateien:** Die App speichert Stimmen unter ihrer `sha256`. Ein ETag gibt es
  heute schon, mit der Prüfsumme in der Antwort des Abgleichs muss die App gar nicht erst nachfragen.
- **Range-Anfragen** für abgebrochene Downloads großer Scans (der Objektspeicher kann das).
- **Gerätezahl nicht begrenzen.** Geräte lassen sich schlecht zählen (Neuinstallationen, Browser).
  Begrenzt wird nach Mitgliedern und Speicher, Geräte zählen nur als Signal für Missbrauch
  (sehr viele Abrufe je Benutzer).
- **Mindestversion der App:** Die Serverbeschreibung (#137) nennt die kleinste unterstützte
  App-Version. Ist die App älter, fordert sie zum Update auf, statt an einer geänderten API zu
  scheitern.

## Mandantentrennung bei mehreren Konten

### Modell: ein Schema, Spalte `group_id`

Für einige hundert bis wenige tausend Mandanten ist das heutige Modell richtig: eine Datenbank, ein
Schema, jede Zeile mit `group_id`. Eine Datenbank oder ein Schema je Mandant würde Migrationen,
Verbindungen und Sicherungen vervielfachen, ohne dass die Last das verlangt.

Zusätzlicher Schutz, nach den Rechten in der Datenbank (#133):

- **Row-Level-Security** als zweite Sicherung hinter `access.py`. Die App setzt je Transaktion
  `SET LOCAL app.group_id = …` (funktioniert mit PgBouncer im Transaktionsmodus), die Policies
  erlauben nur Zeilen dieser Gruppe. Worker und Verwaltung laufen mit einer eigenen Rolle. Aufwendig
  sind Abfragen über mehrere Gruppen (`/api/v1/me`, Gruppenwechsel), dafür braucht es eine eigene
  Policy über die Mitgliedschaft. Lohnt sich erst, wenn `access.py` und der Routen-Sweep stehen, als
  Netz für Fehler in neuen Modulen.
- **Zellen** (später, nur bei Bedarf): Mehrere vollständige Stacks, ein Verzeichnis ordnet jeden
  Mandanten einer Zelle zu. Das begrenzt die Wirkung eines Fehlers oder eines lauten Mandanten.
  Hindernisse heute: Benutzer können in Gruppen
  verschiedener Zellen sein, Katalog und Instrumente sind global. Für die angenommene Größe nicht
  nötig, die folgenden Punkte halten den Weg aber offen.

### Globaler Katalog und globale Synonyme (B5, B6)

Heute teilen alle Gruppen die Tabellen `pieces`, `instruments` und `instrument_synonyms`. Ein
Notenwart, der einen Notensatz bearbeitet, ändert dabei das Stück für jede Gruppe, die einen
Notensatz davon hat. Die Vorschläge beim Anlegen (`suggest_pieces`) zeigen Stücke, die andere
Mandanten eingetragen haben, und Synonyme aus der Prüfmaske eines Mandanten ändern die
Stimmenerkennung aller.

Bei mehreren Konten ist das nicht haltbar. Umgesetzt ist:

| Ebene | Inhalt | Wer ändert |
|---|---|---|
| Referenzkatalog (global, nur lesen) | Gepflegte Stücke mit Komponist, Verlag, GEMA-Werknummer; Standardinstrumente mit Standardsynonymen | Betreiber (App-Admin) |
| Mandantenkatalog (je Konto) | Eigene Stücke und Abweichungen vom Referenzkatalog, eigene Synonyme | Notenwarte des Kontos |

- `pieces` bekommt eine Spalte `account_id` (leer heißt Referenzkatalog). Ein Notensatz zeigt auf ein
  Stück des eigenen Kontos oder auf ein Referenzstück. Bearbeitet ein Notenwart ein Referenzstück,
  entsteht eine Kopie im eigenen Konto (Copy-on-Write), das Original bleibt.
- `instrument_synonyms` bekommt ebenso `account_id`. Die Erkennung nutzt Referenz- plus eigene
  Synonyme. Gelernte Synonyme landen immer im eigenen Konto.
- Eine bestehende Installation bekommt genau ein Konto, damit bleibt das heutige Verhalten
  (geteilter Katalog zwischen den eigenen Gruppen) unverändert. Legt der App-Admin
  weitere Konten an, sind deren Kataloge und Synonyme getrennt.
- Die Suche braucht dann einen Index auf `(account_id)` neben dem Trigramm-Index, beides verträgt
  Millionen Zeilen.

### Konto über den Gruppen (B7)

Ein **Konto** ist meist ein Verein oder Verband, der eine oder mehrere Gruppen führt. Es trägt
Profil, Kontingente und Besitzer. Gruppen gehören genau einem Konto. Ohne Konto ließen
sich weder die Kontingente eines Vereins mit drei Gruppen gemeinsam führen noch sein Katalog trennen.

- Neue Tabelle `accounts` (`id`, `name`, `quota_profile`, `state`, `created_at`, Besitzer über eine
  Rolle aus #133 und #134), `groups.account_id` als Pflichtfeld (#163).
- Migration: Jede bestehende Installation bekommt ein Konto „Standard“, alle Gruppen hängen daran.
- Der App-Admin legt Konten unter `/admin` an, etwa wenn ein Verband Tutti für mehrere Vereine
  betreibt. Gibt es nur ein Konto, blendet die Oberfläche die Konten aus.

## Kontingente

Konzept für #164 (umgesetzt). Kontingente sind ein Werkzeug des App-Admins im Eigenbetrieb: Er teilt
damit Speicher und Rechenzeit einer Installation auf Konten auf. Sie zählen und begrenzen, sonst
nichts.

| Schalter | Standard | Wirkung |
|---|---|---|
| `QUOTAS_ENABLED` | `false` | Zähler laufen immer (für Statistiken), Grenzen gelten nur mit `true` |

### Schnittstelle im Kern: Berechtigungen statt Planlogik

Der Kern kennt nur eine Frage: „Was darf dieses Konto?“

```python
class Entitlements(Protocol):
    def limits_for(self, account_id: UUID) -> Limits: ...
    def state_of(self, account_id: UUID) -> AccountState: ...
```

- `UnlimitedEntitlements` gilt mit `QUOTAS_ENABLED=false`: keine Grenzen, Zustand immer „aktiv“.
- `ProfileEntitlements` gilt mit `QUOTAS_ENABLED=true`: liest Kontingentprofil und Zustand des Kontos
  aus der eigenen Datenbank. Der App-Admin pflegt Profile und Zuordnung unter `/admin`, einzelne
  Grenzen lassen sich je Konto überschreiben.
- Module melden in ihrer `ModuleSpec`, ob sie zu einem Profil gehören, `enabled_modules` bleibt der
  Schalter je Gruppe.

### Was gezählt wird

| Zähler | Quelle | Geprüft bei | Warum |
|---|---|---|---|
| Speicher in Bytes | `score_files.size_bytes`, Logos, Schriften, laufende Importe, Cache der Mappen nicht | Upload, Import-Bestätigung, Logo, Schrift | Größter Kostentreiber |
| Mitglieder | Mitgliedschaften aller Gruppen des Kontos, eine Person einmal | Aufnahme eines Mitglieds | Gut verständliche Größe für Vereine, steht für Geräte und Verkehr |
| Gruppen | `groups` des Kontos | Gruppe anlegen | Begrenzt die Zahl der Gruppen je Konto |
| Importseiten pro Monat | Seiten in `import_pages` je Auftrag | Upload in den Import-Assistenten | Rechenzeit der Texterkennung |
| Bildanalyse-Seiten | Aufrufe von `vision.py` | vor dem Aufruf | Fremdkosten pro Aufruf, nur wenn eingeschaltet |
| Datenverkehr | Zugriffslogs des Proxys oder CDN | nicht hart geprüft | Nur Warnung und Missbrauchserkennung |

Laufende Importe zählen zum Speicher, solange sie liegen. Abgebrochene Importe räumt ein Ablauf nach
einigen Tagen auf, sonst füllt ein vergessener Import das Kontingent.

### Datenmodell

| Tabelle | Inhalt |
|---|---|
| `accounts` | Konto mit `quota_profile`, `state` (siehe [Lebenszyklus](#lebenszyklus-eines-kontos)), optional Grenzen, die das Profil überschreiben |
| `quota_profiles` | Schlüssel, Name, Grenzen je Zähler, enthaltene Module; vom App-Admin gepflegt |
| `account_usage` | eine Zeile je Konto und Zähler mit aktuellem Wert und Zeitpunkt der letzten Abstimmung |
| `usage_events` | Buchungen (`+size`, `-size`, Importseiten) mit Bezug auf das auslösende Objekt; Grundlage für Abgleich, Nachweis und [Statistiken](#statistiken) |

### Durchsetzung ohne Wettlauf

Mehrere Instanzen nehmen gleichzeitig Uploads desselben Kontos an. Der Zähler darf trotzdem nicht
überlaufen:

1. Vor dem Upload: `SELECT … FROM account_usage WHERE account_id = … AND metric = 'storage' FOR UPDATE`,
   prüfen, ob `Content-Length` (oder `MAX_UPLOAD_MB`) noch passt, Betrag reservieren, Commit.
2. Upload streamen und prüfen wie heute (`store_pdf`).
3. In der Transaktion, die `ScoreFile` anlegt, die Reservierung durch die echte Größe ersetzen. Bei
   Fehler die Reservierung freigeben.
4. Löschen bucht den Betrag in derselben Transaktion zurück.
5. Ein nächtlicher Abgleich rechnet den Zähler aus `score_files` und dem Objektspeicher neu aus
   und korrigiert Abweichungen (verlorene Reservierungen, Fehler im Code). Abweichungen landen im Log.

Grenzen sind gestuft:

| Stufe | Wirkung |
|---|---|
| 80 % | Hinweis für Besitzer und Notenwarte in der Verwaltung und per E-Mail |
| 100 % | Neue Uploads und Importe werden abgelehnt (Meldung am Formular, API `409` mit eigenem Fehlercode), Lesen, Löschen und Export gehen weiter |
| Kulanz | Ein Upload, der während des Uploads die Grenze überschreitet, wird noch angenommen (höchstens eine Datei), damit kein halber Notensatz entsteht |

Mitgliedergrenzen sperren nie bestehende Mitglieder aus. Sie verhindern, dass neue Mitglieder
aufgenommen werden.

### Kontingentprofile (Beispiel)

Die Zahlen sind ein Gerüst. Der App-Admin legt eigene Profile an, etwa „Verein klein“ und „Verein
groß“ für einen Verband, der den Speicher seines Servers aufteilt.

| Profil | Gruppen | Mitglieder | Speicher | Importseiten/Monat | Module |
|---|---|---|---|---|---|
| Gruppe | 1 | 60 | 10 GB | 2.000 | Noten, Import |
| Verein | 4 | 200 | 50 GB | 10.000 | alle |

## Statistiken

Metriken (siehe [Beobachtbarkeit](#beobachtbarkeit-und-betrieb)) sind für den Betrieb: technisch,
kurzlebig, ohne Mandanten in den Labels. Statistiken sind für Menschen in der App: fachlich,
langfristig, je Konto und Gruppe.

| Wer | Sieht | Wo |
|---|---|---|
| Notenwart | eigene Gruppe | Verwaltung der Gruppe → Statistik |
| Besitzer eines Kontos | alle Gruppen des Kontos, Verbrauch gegen Kontingent | Verwaltung des Kontos |
| App-Admin | alle Konten als Übersicht, ohne Inhalte (keine Titel, keine Namen) | `/admin` |

Inhalt:

- **Bestand:** Notensätze nach Status (vollständig, unvollständig, fehlt), Stimmen, Speicher,
  Setlists, Stücke ohne Stimmen für ein eingetragenes Instrument
- **Nutzung:** aktive Mitglieder in 7 und 30 Tagen, aktive Geräte der App, Downloads je Tag, die am
  häufigsten geladenen Notensätze der Gruppe
- **Import:** Aufträge, Seiten, Wartezeit und Dauer, Anteil der Stimmen, die in der Prüfmaske
  unverändert bestätigt wurden. Das ist laufend die Trefferquote der Stimmenerkennung mit echten
  Noten, die #100 heute nur einmalig misst
- **Kontingente:** Verlauf von Speicher, Mitgliedern und Importseiten gegen die Grenzen

Umsetzung:

- Eine Tabelle `usage_daily` (Konto, Gruppe, Tag, Kennzahl, Wert), gefüllt aus `usage_events` und
  einem nächtlichen Lauf über die Bestandstabellen. Abfragen für die Seiten lesen nur diese Tabelle,
  nie die großen Tabellen live.
- Zugriffe werden nur gezählt, nicht protokolliert: Ein Download erhöht den Zähler des Tages für
  Gruppe und Notensatz. Wer was geladen hat, speichert Tutti nicht. „Aktiv“ kommt aus einem
  Datum `last_seen_on` an Mitgliedschaft und Gerät, auf den Tag genau.
- Aufbewahrung der Tageswerte begrenzt (z. B. 24 Monate), danach Monatswerte.
- Export der Statistik als CSV für den Vorstand, wie die GEMA-Liste mit BOM und Semikolon.

## Funktionen im Eigenbetrieb

Jede Funktion hat einen Standard, mit dem eine bestehende Installation nach dem Update unverändert
läuft.

| Funktion | Schalter, Standard |
|---|---|
| Konten über den Gruppen (App-Admin legt an) | immer, Konto „Standard“ |
| Katalog und Synonyme je Konto | immer, bei einem Konto wie heute |
| Rechte und Mitgliedschaft in der App | immer, kein Schalter |
| Zähler und Statistiken | immer |
| Kontingente (Profile vom App-Admin) | `QUOTAS_ENABLED=false` |
| Lebenszyklus (nur lesen, Export, Löschung, Zustand setzt der App-Admin) | immer, Zustand „aktiv“ |
| Export und Import eines Kontos | immer |
| Metriken unter `/metrics` | `METRICS_ENABLED=false` |
| Import-Worker getrennt und skalierend | `IMPORT_WORKER=true`, Pool 1 |
| Mehrere App-Instanzen | eine Instanz |
| Objektspeicher (optional) | `STORAGE_BACKEND=local` |
| Valkey (optional) | ohne `VALKEY_URL` im Prozess |
| Postgres hochverfügbar (optional, Übung #142) | einzelne Instanz mit `pgautoupgrade` |

Es gibt kein zweites Produkt und keine Betriebsarten: dasselbe Image mit anderer Konfiguration.
`DEPLOYMENT_MODE` ist entfallen, das API-Feld `deployment_mode` in `GET /api/v1/server` bleibt aus
Kompatibilität und liefert immer `selfhost`.

## Updates und Lebenszyklus

### Releases und Rollout

Heute: Merge nach `main` erzeugt `YYYY.MM.N`, das Image heißt zusätzlich `latest`. Für mehrere
Instanzen kommt dazu:

- **Feste Versionen statt `latest`** im Deployment. Der Rollout setzt eine Version, nicht einen
  rollenden Tag, sonst läuft jede neu gestartete Instanz plötzlich mit anderem Code.
- **Signierte Images und SBOM** (z. B. cosign und syft im Workflow `build`), das Deployment
  akzeptiert nur signierte Images.
- **ARM64 mitbauen:** Das Dockerfile kann es, der Workflow lässt es nur weg. Für freie Wahl der
  Maschinen bei jedem Hoster beide Architekturen veröffentlichen.
- **Rollout in Ringen:**
  1. Ring 0: Test-Stack (gibt es mit dem Image `develop`)
  2. Ring 1: eigene Test-Gruppen auf der produktiven Installation (Canary, z. B. 10 % der
     Instanzen oder eigene Instanzen für ausgewählte Konten)
  3. Ring 2: alle, als Rolling Update ohne Unterbrechung
- **Rückweg:** Jede Version muss mit dem Schema der Vorversion und der Folgeversion laufen (siehe
  Migrationen). Dann ist ein Rückweg ein erneuter Rollout der alten Version, ohne Datenbankänderung.
- **Funktionsschalter je Konto:** Neue Funktionen lassen sich über `enabled_modules` oder einen
  allgemeinen Schalter je Konto zuerst für Ring 1 freigeben.

### Datenbankmigrationen ohne Ausfall (B4)

Heute migriert jeder Container beim Start. Bei mehreren Instanzen und einem Rolling Update führt das
zu zwei Problemen: Mehrere Instanzen migrieren gleichzeitig, und während des Rollouts laufen alte
Instanzen gegen das neue Schema.

- **Migration als eigener Schritt vor dem Rollout** (Kubernetes-Job oder ein Lauf des Images mit
  `alembic upgrade head`), die App-Container starten mit `MIGRATE_ON_START=false`. Standard bleibt
  `true`, damit ein einzelner Container unverändert auskommt.
- **Advisory Lock** um `alembic upgrade` in `alembic/env.py`, damit auch mehrere gleichzeitige Starts
  nacheinander migrieren.
- **Expand/Contract:** Eine Version erweitert das Schema nur (neue Tabellen, neue Spalten mit
  Default oder nullable, neue Indizes mit `CREATE INDEX CONCURRENTLY`). Erst eine spätere Version
  entfernt, was nicht mehr gebraucht wird. Umbenennen heißt: neue Spalte, beide schreiben,
  umkopieren, alte lesen beenden, alte löschen, verteilt auf mehrere Releases. Darauf baut
  `/health/ready`: Eine Revision, die der Code nicht kennt, gilt als neuer, alte Instanzen bleiben
  während des Rollouts bereit (#370). Nur ein Schema hinter dem Code gibt `503`.
- **Kurze Sperren:** `lock_timeout` von 15 Sekunden für jede Migration einer Datenbank mit Daten (`schema.begin_migration`, #1097), große Datenänderungen in Stapeln in
  einem eigenen Skript, nicht in der Migration.
- **Zahl der Sperren (#1393):** Eine Transaktion hält bis zu ihrem Ende eine Sperre je Tabelle und Index, die sie
  anlegt oder löscht. `alembic/env.py` baut eine leere Datenbank deshalb mit einer Transaktion je Migration auf
  (höchstens rund 830 Sperren statt 4.200). Offene Migrationen einer Datenbank mit Daten bleiben in einer Transaktion.
  Das Zurücksetzen („Alles“, Demo) löscht und baut in einer Transaktion, damit ein Fehler die Daten nicht kostet, und
  hält rund 12.000. `tests/test_factory_reset.py` schlägt ab 14.000 an, Postgres vor Version 19 hat mit Standardwerten
  Platz für rund 14.900.
- **Prüfung in der CI:** Ein zusätzlicher Job startet die Tests der Vorversion gegen das Schema der
  neuen Version. Schlägt er fehl, ist die Migration nicht rückwärtskompatibel.
- `test_models_match_the_migrations` bleibt, es prüft das Ziel, nicht den Weg.

### Postgres-Updates im HA-Betrieb

- **Minor-Updates:** Rolling über den Operator, erst die Repliken, dann ein Switchover.
- **Major-Updates:** über den Operator (je nach Version in-place mit `pg_upgrade` oder als neuer
  Cluster mit Import bzw. logischer Replikation), einmal pro Jahr in einem Wartungsfenster in der
  Nacht. Vorher Wiederherstellung aus der Sicherung testen. Die Regeln der Konventionen (ein Stack
  pro Release, vorher sichern, Kollationen prüfen) gelten sinngemäß weiter.

### API und native Apps

- `/api/v1` wächst nur additiv, das gilt schon. Bevor `v1` nach Einführung von `v2` entfällt:
  `Deprecation`- und `Sunset`-Header an jeder `v1`-Antwort, mindestens 12 Monate Übergang, weil
  Geräte im Verein selten aktualisiert werden.
- Die Serverbeschreibung (#137) nennt unterstützte API-Versionen und die kleinste App-Version.

### Abhängigkeiten und Sicherheitsupdates

- Automatische PRs für Abhängigkeiten und Basis-Images (z. B. Renovate), Basis-Images mit Digest
- Image-Scan auf bekannte Schwachstellen im Workflow `build`, kritische Funde brechen den Build ab
- Sicherheitsupdates gehen als `hotfix/*` über alle Ringe an einem Tag

### Lebenszyklus eines Kontos

```mermaid
stateDiagram-v2
    state "Nur lesen" as NurLesen
    state "Löschung" as Loeschung
    [*] --> Aktiv: Konto angelegt (App-Admin)
    Aktiv --> NurLesen: App-Admin setzt Zustand
    NurLesen --> Aktiv: App-Admin hebt auf
    NurLesen --> Loeschung: App-Admin gibt frei
    Loeschung --> [*]: Daten und Dateien gelöscht
```

| Zustand | Lesen | Schreiben | Export | Hinweis |
|---|---|---|---|---|
| Aktiv | ja | ja | ja | |
| Nur lesen | ja | nein | ja | Etwa wenn ein Verein den Verband verlässt und seine Noten exportieren soll |
| Löschung | nein | nein | nein | Ankündigung 30 und 7 Tage vorher, danach endgültig, die Fristen sind Vorschläge |

Den Zustand setzt der App-Admin von Hand, es gibt keine automatischen Übergänge.

- **Export je Konto:** ZIP mit allen PDFs unter lesbaren Namen und den
  Metadaten als CSV und JSON (Stücke, Notensätze, Setlists, Mitglieder ohne IdP-Daten). Läuft als
  Hintergrundauftrag in derselben Warteschlange, das Ergebnis liegt einige Tage im Objektspeicher.
- **Löschen** eines Kontos (von Hand durch den App-Admin mit #356 umgesetzt, offen bleiben Frist und Ankündigung, siehe oben): Zeilen per `ON DELETE CASCADE` (gibt es an `group_id`), Dateien über
  `delete_prefix`, Caches des CDN verfallen (falls vorhanden). In Sicherungen bleiben die Daten bis zum Ablauf der
  Aufbewahrung (z. B. 30 Tage).
- **Wiederherstellen eines einzelnen Kontos** geht mit der Sicherung auf einen Zeitpunkt nicht, die
  stellt immer den ganzen Cluster her. Dafür: die Sicherung in eine getrennte Instanz einspielen und
  das Konto mit demselben Export- und Importweg zurückholen. Den Import eines Exports deshalb von
  Anfang an mit planen, er ist auch der Weg, ein Konto auf eine andere Installation zu verschieben.

## Ausfall und Lastverteilung

Gesichert wird innerhalb eines Standorts. Ein zweiter Standort oder Anbieter ist nicht vorgesehen,
bei einem Totalausfall wird aus der Sicherung (Objektspeicher an anderem Ort) von Hand
wiederhergestellt.

| Ausfall | Wahrscheinlichkeit | Ziel |
|---|---|---|
| Eine Instanz oder ein Knoten | häufig | keine Unterbrechung |
| Eine Zone oder ein Server | selten | Unterbrechung unter 5 Minuten, kein Datenverlust, sofern Postgres synchron repliziert (Kubernetes, #142) |
| Datenfehler (Fehlbedienung, Fehler im Code) | gelegentlich | Wiederherstellung auf einen Zeitpunkt der letzten 30 Tage |

### Lastverteilung

- **Im Standort:** Lastverteiler oder Ingress, Round Robin über alle bereiten App-Instanzen.
  Sticky Sessions sind nicht nötig. Lange Uploads (bis `MAX_UPLOAD_MB`) brauchen passende Timeouts.
- **Autoscaling** (Kubernetes, #188): App nach CPU (HPA), mindestens 2 Instanzen über die Knoten
  verteilt; Worker nach Länge der Warteschlange, optional mit KEDA, mindestens 1 (#1098).

### Was bei einem Ausfall passiert

| Ausfall | Ablauf |
|---|---|
| App-Instanz | Lastverteiler nimmt sie nach fehlgeschlagener Readiness heraus, Orchestrierung startet eine neue. Laufende Anfragen dieser Instanz scheitern einmal |
| Import-Worker | Auftrag bleibt `running`, `requeue_stale` reiht ihn nach 5 Minuten wieder ein (gibt es), ebenso Aufträge des Mappen-Exports (`folder_exports`, #408) |
| Postgres-Primärknoten | Mit Operator (#142) befördert er die synchrone Replik innerhalb von Sekunden, `pool_pre_ping` und Wiederverbindung fangen das ab. In Compose steht der Dienst bis zum Neustart oder zur Wiederherstellung |
| Objektspeicher | Verteilter Speicher (z. B. Garage mit Replikationsfaktor 3) übersteht den Ausfall eines Knotens |
| Valkey | Rückfall wie ohne Valkey: Rate-Limits je Instanz, Caches leer |
| IdP | Bestehende Sitzungen laufen bis zum Ablauf (24 Stunden) weiter, neue Logins scheitern mit 503 und `Retry-After`, Access-Tokens der App laufen ab. API-Tokens mit bekannten Schlüsseln gelten bis zu ihrem Ablauf, mit Valkey liegen die Schlüssel auch für neu gestartete Instanzen bereit. Die App zeigt ihre Offline-Mappe weiter. Details: [Betrieb](../betrieb.md#ausfall-des-anmeldedienstes), #143 |

### Proben

- Failover der Datenbank im Test in kind üben und die Wiederherstellung aus der Sicherung
  automatisch in eine Wegwerf-Instanz prüfen (#142)
- IdP-Ausfall und Login unter Last gegen Dex messen (#143, der Lasttest folgt mit #189)

## Laufzeitumgebung

**Die App setzt keinen Orchestrator voraus.** Sie verlangt nur Umgebungsvariablen, einen
Health- und einen Readiness-Endpunkt, getrennte Startbefehle für App, Worker und Migration und
Standarddienste über ihre Adresse (`DATABASE_URL`, S3, `VALKEY_URL`, OIDC). Was ein Orchestrator
zusätzlich bringt, betrifft die Verfügbarkeit, nicht den Funktionsumfang.

| Anforderung | Docker Compose (ein Server) | Docker Swarm (mehrere Server) | Kubernetes |
|---|---|---|---|
| Mehrere App-Instanzen | `deploy.replicas` oder `--scale`, Proxy verteilt | `deploy.replicas` | Deployment |
| Lastverteilung mit Health | Proxy, der die Container erkennt und ungesunde auslässt (z. B. Traefik mit Docker-Provider) | eingebaut, dazu Proxy | Service und Ingress |
| Migration vor dem Start | Dienst `migrate`, App mit `depends_on: condition: service_completed_successfully` | eigener `docker run` vor `docker stack deploy` | Job oder Init-Container |
| Worker skalieren | Pool im Container, `--scale worker=n` | Pool, `replicas` | Pool, Replikas, KEDA |
| Updates ohne Unterbrechung | nicht eingebaut: Neustart dauert Sekunden, in der Nacht vertretbar; sonst ein Rollout-Plugin | `update_config: order: start-first` | Rolling Update |
| Ausfall eines Servers | Dienst steht bis zum Neustart | Container wandern auf andere Knoten | Pods wandern auf andere Knoten |
| Dateien | lokales `DATA_DIR` reicht | Objektspeicher nötig (Container auf verschiedenen Knoten) | Objektspeicher |
| Postgres | `pgautoupgrade`, Sicherung auf einen Zeitpunkt mit einem Sicherungs-Container (z. B. WAL-G oder pgBackRest nach S3) | wie Compose, Failover von Hand | Operator mit automatischem Failover |
| Mehrere Zonen | nein | eingeschränkt | ja |

Folgerung:

- **Compose ist die Referenz für den Eigenbetrieb** und trägt alles aus
  [Funktionen im Eigenbetrieb](#funktionen-im-eigenbetrieb) auf einem Server, auch mehrere
  App-Instanzen und einen skalierenden Worker. Ein Server mit 4 bis 8 Kernen reicht für einen
  Verband mit Dutzenden Vereinen.
- **Swarm** ist der nächste Schritt, wenn ein Server nicht mehr reicht oder Updates ohne
  Unterbrechung nötig sind, mit fast derselben Datei.
- **Kubernetes** ist eine Übung (#188): Das Helm-Chart unter `deploy/helm/tutti` hat neutrale
  Werte, Web- und Worker-Deployment, die Migration als Hook-Job vor jedem Upgrade, HPA nach CPU und
  optional KEDA für die Worker (Standard aus; Postgres-Scaler auf die wartenden Aufträge, alternativ
  Prometheus mit `max(tutti_import_jobs{status="queued"})`). Datenbank, Valkey und Objektspeicher
  kommen über ihre Adresse, Secrets aus einem vorhandenen Secret. Die CI prüft es mit `helm lint` und
  `helm template`, `deploy/helm/kind/run.sh` installiert es lokal in kind (amd64 oder arm64) mit
  Rauchtest über einen Worker-Pod und einem Upgrade ohne Migration, das `/health/ready` nie unterbrechen darf
  ([deploy/helm/README.md](../../deploy/helm/README.md)). Zusammen mit #142 zeigt es automatischen
  Failover der Datenbank und Autoscaling, ist aber keine Voraussetzung für den Betrieb.
- Die eigene Umgebung steht wie bisher in der Deployment-Konfiguration außerhalb des Repos.

### Compose im Zielbild

Die Beispiel-Compose im Repo (`compose.yaml`) wächst so, dass optionale Teile über Profile
dazukommen und der Standard so klein bleibt wie heute. Skizze ohne Umgebungswerte:

```yaml
services:
  db:
    image: pgautoupgrade/pgautoupgrade:${POSTGRES_VERSION:-19-alpine}

  # Runs the migrations once, the app waits for it to finish
  migrate:
    image: tutti:latest
    command: ["alembic", "upgrade", "head"]
    depends_on:
      db: { condition: service_healthy }

  tutti:
    image: tutti:latest
    environment:
      MIGRATE_ON_START: "false"
      IMPORT_WORKER: "false"
    deploy:
      replicas: ${APP_REPLICAS:-1}
    depends_on:
      migrate: { condition: service_completed_successfully }

  # Import worker with its own process pool, scaled by the length of the queue
  worker:
    image: tutti:latest
    command: ["tutti-worker"]
    environment:
      IMPORT_WORKER_MIN: "1"
      IMPORT_WORKER_MAX: ${IMPORT_WORKER_MAX:-2}
    depends_on:
      migrate: { condition: service_completed_successfully }

  # Optional: shared rate limits and caches for several app replicas
  valkey:
    image: valkey/valkey:${VALKEY_VERSION:-9-alpine}
    command: ["valkey-server", "--save", "", "--appendonly", "no"]
    profiles: ["valkey"]

  # Optional: point-in-time recovery of Postgres into object storage (#142)
  db-backup:
    profiles: ["backup"]
```

Wer heute mit einem Container betreibt, ändert nichts: Ohne `migrate` und `worker` migriert die App
weiter beim Start und führt den Worker als Thread (`MIGRATE_ON_START=true`, `IMPORT_WORKER=true`).

## Beobachtbarkeit und Betrieb

- **Metriken** unter `/metrics` (Prometheus-Format, nur intern erreichbar): Anfragen nach Route und
  Status, Laufzeiten, Pool-Auslastung, Länge der Import-Warteschlange und Alter des ältesten
  Auftrags, Größe des Worker-Pools, Importseiten, Speicher gesamt. Werte je
  Konto oder Gruppe stehen nicht in den Labels (zu viele Zeitreihen, Mandanten im Monitoring),
  sie gehören in die [Statistiken](#statistiken)
- **Logs** strukturiert als JSON mit Request-Id, Konto, Gruppe und Benutzer-Id (keine Namen, keine
  E-Mail), damit sich ein Problem einem Mandanten zuordnen lässt
- **Tracing** optional über OpenTelemetry, mit Spans für Datenbank, Objektspeicher und IdP
- **Richtwerte (SLO):** keine Zusagen, sondern Messlatte für den Lasttest (#189): Antwortzeit der
  Notenübersicht unter 500 ms im 95. Perzentil; Import einer Datei mit 20 Seiten beginnt innerhalb
  von 5 Minuten
- **Alarme** auf Fehlerquote, Länge der Warteschlange, Replikationsverzug der Replik, Alter der
  letzten Sicherung, fehlgeschlagene Abgleiche, Speicher kurz vor Kontingent

## Fahrplan

Die Arbeit verteilt sich auf zwei Phasen des Projektplans. „Mandanten und Betrieb“ ist umgesetzt.
„Skalierung“ (früher „Öffentlicher Dienst“) belegt die Architektur und beginnt erst nach
Freigabe. Jeder Punkt läuft im Eigenbetrieb unverändert weiter (Spalte „Ohne Schalter“).

**Mandanten und Betrieb (erledigt)**

| Inhalt | Ohne Schalter | Issue |
|---|---|---|
| Rechte und Mitgliedschaft in der App, Serverbeschreibung | immer, kein Schalter | #133 bis #137 |
| Health und Readiness getrennt, `FORWARDED_ALLOW_IPS`, Pool konfigurierbar | Standardwerte wie heute | #140 |
| Migrationen als eigener Schritt mit Advisory Lock, CI-Prüfung gegen die Vorversion | `MIGRATE_ON_START=true` | #140 |
| Speicherschnittstelle mit lokalem Speicher und S3 | `STORAGE_BACKEND=local` | #140 |
| Worker als eigener Prozess mit Pool nach Warteschlange, Compose mit `migrate` und `worker` | Thread im App-Prozess wie heute | #140 |
| Fairness der Import-Warteschlange je Gruppe | ein Worker verhält sich wie heute | #153 |
| Mappe ohne Arbeitsspeicher, mit Cache | gleiches Verhalten, weniger Speicher | #154 |
| Wechsel des `SECRET_KEY` ohne Abmelden | ohne `SECRET_KEY_PREVIOUS` wie heute | #155 |
| Metriken | `METRICS_ENABLED=false` | #156 |
| Valkey für Rate-Limits und Caches | Rückfall im Prozess | #141 |
| Konten über den Gruppen, Verwaltung unter `/admin`, Lebenszyklus, Export und Import eines Kontos | ein Konto „Standard“ | #163 |
| Katalog und Synonyme je Konto | bei einem Konto wie heute | #151, #152 |
| Kontingentprofile und Grenzen | `QUOTAS_ENABLED=false` | #164 |
| Zähler und Statistiken je Konto und Gruppe | Zähler laufen, Seiten neu | #161 |
| Delta-Abgleich für die native App | API additiv | #157 |

**Skalierung**

| Inhalt | Ohne Schalter | Issue |
|---|---|---|
| Postgres hochverfügbar mit Sicherung: CloudNativePG in Kubernetes, Sicherungsprofil `backup` in Compose, Failover-Test in kind, automatische Prüfung der Wiederherstellung | einzelne Instanz mit `pgautoupgrade` | #142 |
| Login unter Last und bei IdP-Ausfall: Standard-OIDC, Caches für Discovery, JWKS und Userinfo, Lasttest gegen Dex | Verhalten wie heute | #143 |
| Helm-Chart `deploy/helm/tutti`: Web- und Worker-Deployment, Migration als Job, HPA, optional KEDA und MCP-Server, Rauchtest in kind | Compose bleibt Referenz | #188, #382 |
| Lasttest mit vielen Gruppen: synthetische Daten (etwa 300 Gruppen), Locust, 1, 2 und 4 Instanzen, lokal auf amd64 und arm64 (`loadtest/`) | nur Testwerkzeug | #189 |

Entfallen (Entscheidung vom 16.11.2026, geschlossen): Selbstanlage (#138), Abrechnung (#139),
Recht und Datenschutz eines Dienstes (#144), Standby bei einem zweiten Anbieter (#158).

## Offene Entscheidungen

Keine. Die Entscheidungen zur Phase „Skalierung“ stehen unten.

Entschieden:

- **Konto über den Gruppen:** ein Konto besitzt Gruppen (#163, umgesetzt).
- **Phasen (12.11.2026):** Alles, was der Eigenbetrieb braucht, gehört zu „Mandanten und Betrieb“.
  Phasen tragen Namen statt Nummern (Projektplan).
- **Katalog:** Referenzkatalog des App-Admins plus Katalog je Konto (#151, #152, umgesetzt).
- **Rahmen (16.11.2026, #187):** nur Eigenbetrieb, kein öffentlicher oder kommerzieller Dienst.
  Entfallen sind Zahlungsanbieter, Abrechnungsgrößen und Preise, Fristen der Testphase, Anbieter für
  einen Standby, Edge und IdP für einen öffentlichen Dienst.
- **Laufzeitumgebung:** Compose bleibt die Referenz, Kubernetes über das Helm-Chart (#188) ist eine
  Übung.
- **Skalierung (30.11.2026):** Postgres hochverfügbar mit CloudNativePG und Sicherung mit WAL-G in
  Compose (#142). Helm-Chart mit optionalem KEDA für die Worker, standardmäßig aus (#188). Lasttest
  mit Locust und der Zahl der Gruppen als Parameter, Standard 300 (#189). Die CI prüft das Chart nur
  mit `helm lint` und `helm template`. Cluster, Failover und Lasttest laufen als Skripte lokal auf
  amd64 und arm64, so werden beide Images geprüft. Der Lasttest der Anmeldung aus #143 ist Teil von
  #189.
