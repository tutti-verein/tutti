# Betrieb mit Docker

Den kürzesten Weg zu einer laufenden Installation (App und PostgreSQL, Proxy und Anbieter vorhanden) beschreibt der [Schnellstart](schnellstart.md). [compose.yaml](../compose.yaml) ist ein Beispiel mit App, PostgreSQL im Image [pgautoupgrade](https://hub.docker.com/r/pgautoupgrade/pgautoupgrade) (Version über `POSTGRES_VERSION`) und Valkey als Cache (ohne Persistenz, nur im Netz der Compose). Fällt Valkey aus, arbeitet die App mit dem eigenen Speicher weiter. Was Pflicht ist und welche optionalen Komponenten es gibt, steht in [Aufbau und optionale Komponenten](komponenten.md). Das Image hört auf Port `8000` und legt Dateien unter `/data` ab, die Datenbank braucht ein eigenes Volume. Die Compose veröffentlicht keinen Port: Entweder einen eintragen (`ports: ["8000:8000"]`) oder einen Reverse-Proxy davorsetzen. Schützt der Proxy die App zusätzlich mit einem Login, muss `/s/…` frei bleiben, sonst sind die öffentlichen Setlist-Links nicht mehr erreichbar.

Vor dem ersten Start:

1. `.env` aus [.env.example](../.env.example) anlegen und für den Betrieb anpassen: Adressen und Pfade. Secrets (`SECRET_KEY`, `POSTGRES_PASSWORD`, `OIDC_CLIENT_SECRET`, optional `METRICS_TOKEN`, `IMPORT_VISION_API_KEY`, `SMTP_PASSWORD`, `DATA_ENCRYPTION_KEY`) in eine `.env.local` daneben, die nicht in Git landet.
2. In `compose.yaml` unter `image` das veröffentlichte Image eintragen, also `<registry>/<owner>/tutti:latest`.
3. Das Verzeichnis `TUTTI_DATA_DIR` anlegen und `PUID:PGID` zum Besitzer machen.

```bash
docker compose --env-file .env --env-file .env.local up -d
```

Die zweite Datei gewinnt bei gleichen Namen.

Die Migrationen laufen beim Start des Containers (`MIGRATE_ON_START`). Anschließend als Mitglied einer Gruppe aus `OIDC_ADMIN_GROUPS` anmelden und die Gruppen anlegen (beim Anbieter wird dafür nichts angelegt). Wer anlegt, wird Notenwart der Gruppe und hat als App-Admin ohnehin alle Rechte; weitere Personen legt der Betreiber beim Anbieter an, nach dem ersten Login nimmt der Vorstand oder App-Admin sie unter *Verwaltung → Mitglieder* auf. Logo, Farben, Schrift, Module und eine optionale Schmuckschrift für den Druck (WOFF2, WOFF, TTF oder OTF bis 2 MB, ohne Einbettungssperre, gespeichert als WOFF2) trägt der Vorstand unter *Verwaltung → Gruppe → Allgemein* ein.

## Secrets rotieren

Das Original jedes Secrets liegt im Passwortmanager, neue Werte entstehen dort zuerst.

| Secret | Neuer Wert | Ablauf | Prüfung und Rückweg |
|---|---|---|---|
| `SECRET_KEY` | `openssl rand -hex 32` | Bisherigen Wert nach `SECRET_KEY_PREVIOUS`, neuen nach `SECRET_KEY`, alle Instanzen neu starten. Angemeldete Sitzungen bleiben gültig und bekommen beim nächsten Aufruf ein Cookie mit dem neuen Schlüssel. Nach 24 Stunden (so lange gilt eine Anmeldung) `SECRET_KEY_PREVIOUS` wieder entfernen und neu starten | Anmelden und eine Seite laden. Rückweg: die Werte zurücktauschen. Ist der alte Schlüssel bekannt geworden, `SECRET_KEY_PREVIOUS` leer lassen, dann melden sich alle neu an |
| `DATA_ENCRYPTION_KEY` | `python -m tutti.data_crypto new` (im Container der App), den Wert in 1Password ablegen | **Ohne Umschlüsseln nicht tauschbar**, sonst sind alle verschlüsselten Daten unlesbar: Bisherigen Wert nach `DATA_ENCRYPTION_KEY_PREVIOUS`, neuen nach `DATA_ENCRYPTION_KEY`, App neu starten, dann `python -m tutti.data_crypto rekey` ausführen (verschlüsselt jeden Wert mit dem neuen Schlüssel und meldet die Zahl), danach `DATA_ENCRYPTION_KEY_PREVIOUS` entfernen und neu starten. Den Schlüssel nie verlieren: Sicherungen der Datenbank sind ohne ihn für diese Daten wertlos | Eine IBAN öffnen (Stammblatt, Bankdaten: „IBAN gespeichert“). Rückweg: vor dem Umschlüsseln die Werte zurücktauschen, nach dem Umschlüsseln gilt der alte Schlüssel nur noch als `DATA_ENCRYPTION_KEY_PREVIOUS` |
| `POSTGRES_PASSWORD` | Passwortmanager, nur URL-sichere Zeichen | In der Datenbank `ALTER USER <POSTGRES_USER> PASSWORD '…'`, dann den Wert in `.env.local` ändern und die App neu starten | `/health` antwortet `ok`. Rückweg: altes Passwort per `ALTER USER` zurück |
| `OIDC_CLIENT_SECRET` | Im IdP am Client neu erzeugen. Entra-Secrets laufen ab: vor dem Ablaufdatum ein neues Secret anlegen | Neuen Wert eintragen, App neu starten, bei Entra danach das alte Secret löschen | Neu anmelden. Der alte Wert gilt beim IdP meist sofort nicht mehr, Rückweg dann nur über ein weiteres neues Secret. Bei Entra gilt er bis zum Löschen weiter und lässt sich zurücktragen |
| `METRICS_TOKEN` | `openssl rand -hex 32` | In der App und in Prometheus gleichzeitig ändern | Prometheus meldet das Ziel als `up` |
| `IMPORT_VISION_API_KEY` | Beim Anbieter des Endpunkts | Neuen Schlüssel eintragen, App neu starten, alten beim Anbieter widerrufen | Ein Import mit unsicherer Seite bekommt wieder Vorschläge |
| `S3_SECRET_ACCESS_KEY` | Beim Anbieter des Speichers einen zweiten Schlüssel für denselben Benutzer anlegen | Neues Paar `S3_ACCESS_KEY_ID`/`S3_SECRET_ACCESS_KEY` eintragen, alle Instanzen und Worker neu starten, dann den alten Schlüssel beim Anbieter löschen | Eine Stimme hochladen und herunterladen. Rückweg: Solange der alte Schlüssel nicht gelöscht ist, das alte Paar wieder eintragen |
| `WALG_S3_SECRET_ACCESS_KEY` | Beim Anbieter des Speichers einen zweiten Schlüssel für den Zugang der Sicherung anlegen | Neues Paar `WALG_S3_ACCESS_KEY_ID`/`WALG_S3_SECRET_ACCESS_KEY` eintragen, `db` und `walg-backup` neu starten (`up -d` mit [compose.backup.yaml](../compose.backup.yaml)), dann den alten Schlüssel löschen | Im Log von `db` keine Fehler von `archive_command`, `walg-backup` legt beim Start eine Vollsicherung an. Rückweg: Solange der alte Schlüssel nicht gelöscht ist, das alte Paar wieder eintragen |
| `SMTP_PASSWORD` | Beim Anbieter des Relays ein neues Passwort bzw. einen neuen Zugang für denselben Absender erzeugen | Neuen Wert in `.env.local` eintragen, App neu starten, dann den alten Zugang beim Anbieter widerrufen | Unter *Verwaltung → Allgemein* oder mit `docker compose exec app python -m tutti.mail test <adresse>` eine Test-E-Mail schicken. Rückweg: Solange der alte Zugang nicht widerrufen ist, den alten Wert wieder eintragen |

## MCP-Server

Für KI-Assistenten gibt es einen optionalen eigenen Container im selben Image (`docker compose --profile mcp up -d`, Rolle `sh scripts/start.sh mcp`). Er hört auf Port `8000` (`/mcp`, `/.well-known/oauth-protected-resource/mcp` und `/health`), gehört hinter einen Reverse-Proxy mit TLS und führt weder Migrationen noch den Import-Worker aus. Mitglieder melden sich beim Anbieter an, der Server prüft ihre Access-Tokens (`MCP_OIDC_AUDIENCE`). Er hat kein eigenes Secret. Einrichtung, Rechte und Grenzen beschreibt [MCP-Server](mcp.md). `/health` prüft die Datenbank und eignet sich für die Überwachung.

## Mehrere Instanzen

Für den Betrieb auf einem eigenen Server reicht eine Instanz wie oben, nichts aus diesem Abschnitt ist dafür nötig. Hinter einem Lastverteiler laufen mehrere Instanzen desselben Images, wenn nichts an einer einzelnen hängt:

- **Dateien:** `STORAGE_BACKEND=s3` mit Bucket und Zugang. Die Schlüssel im Bucket sind dieselben Pfade wie unter `DATA_DIR` (`<gruppe>/<notensatz>/<datei>.pdf`, `<gruppe>/imports/…`, `users/…`, `accounts/…`), ein Umzug ist also ein Kopieren des Verzeichnisbaums, etwa mit `rclone copy <TUTTI_DATA_DIR> <ziel>:<bucket>/<präfix>` ohne die Ordner `.staging`, `.s3-cache` und `cache`. Ausgeliefert wird weiter über die geprüften Routen der App, der Bucket bleibt privat. Jede Instanz behält eigenes `DATA_DIR` für Zwischenablage, Lese-Cache, zusammengebaute Mappen und Stimmen mit Metadaten. Der nächtliche Abgleich räumt Zwischenablage und Lese-Cache auf und löscht auch Mappen und Stimmen unter `<gruppe>/cache/`, die drei Tage niemand geladen hat, ebenso die Kopien gelöschter Gruppen und von Gruppen ohne neuen Bau (das Löschen eines Präfixes im Bucket erreicht die lokalen Platten nicht).
- **Migrationen:** `MIGRATE_ON_START=false` für die App, vor jedem Rollout einmal `docker compose --profile scale run --rm migrate`. Eine Instanz, deren Code neuere Migrationen mitbringt, als die Datenbank hat, meldet sich unter `/health/ready` mit `503` und bekommt keinen Verkehr. Ist die Datenbank dagegen neuer als der Code (alte Instanzen während des Rollouts), bleiben sie bereit und bedienen weiter, bis die neuen übernehmen. Das setzt voraus, dass jede Migration rückwärtskompatibel ist (Expand/Contract).
- **Import:** `IMPORT_WORKER=false` für die App und der Dienst `worker` (`docker compose --profile scale up -d --scale tutti=3 --scale worker=2`). Die Warteschlange liegt in Postgres und verteilt Aufträge an beliebig viele Worker, ohne dass zwei denselben nehmen. Der Worker braucht denselben Speicher wie die App (Bucket oder dasselbe `DATA_DIR`).
- **Mappen-Export (#408):** Große „Meine Mappe“-Downloads (Stimmen zusammen über 30 MB, noch nicht im Cache) baut derselbe Worker: ein Thread des App-Prozesses bei `IMPORT_WORKER=true`, im Dienst `worker` ein weiterer Thread neben den `IMPORT_WORKER_THREADS` Import-Threads. Die Aufträge liegen in `folder_exports` (Postgres, `SKIP LOCKED`), der Worker meldet sich jede Minute, auch während er eine große Datei speichert oder hochlädt. Ein Auftrag ohne Lebenszeichen seit 5 Minuten kommt wieder in die Warteschlange, höchstens 3 Versuche. Bis 500 MB je Export, höchstens drei offene Aufträge je Mitglied. Die Datei landet im Cache `<gruppe>/cache/folders|forscore/`, mit `STORAGE_BACKEND=s3` legt der Worker sie zusätzlich unter demselben Schlüssel im Bucket ab, damit jede Instanz sie ausliefern kann. Der nächtliche Abgleich löscht fertige und fehlgeschlagene Aufträge nach drei Tagen und mit S3 auch die Kopie im Bucket, sobald kein Auftrag mehr darauf zeigt. Wird eine Setlist oder ein Benutzer gelöscht, bleiben ihre Aufträge bis dahin stehen, damit auch ihre Kopien im Bucket aufgeräumt werden. Ohne Worker (`IMPORT_WORKER=false` und kein Dienst `worker`) bleiben große Downloads in der Warteschlange.
- **Sitzungen:** Sie stehen signiert im Cookie, jede Instanz kann jede Anfrage beantworten, Sticky Sessions braucht es nicht. Alle Instanzen brauchen denselben `SECRET_KEY`.
- **Valkey:** `VALKEY_URL`, in der Compose der Dienst `valkey` (`valkey://valkey:6379/0`, Standard). Dann gelten die Rate-Limits über alle Instanzen zusammen, und Discovery und Schlüssel des IdP (mit Zeitpunkt, 24 Stunden aufbewahrt), Userinfo-Antworten der API und die Berechtigungen der Mitglieder werden nur einmal geholt. Ohne Valkey zählt und speichert jede Instanz für sich. Fällt Valkey aus, arbeitet die App mit dem eigenen Speicher weiter und versucht es nach 10 Sekunden erneut; nichts Wichtiges liegt in Valkey, es läuft ohne Persistenz. Die Warteschlange des Imports bleibt in Postgres. Valkey gehört zu den vertrauenswürdigen Diensten: nur im internen Netz, ohne veröffentlichten Port, möglichst mit Passwort. Zwischengespeicherte Werte tragen zusätzlich eine Signatur aus `SECRET_KEY`, ein Eintrag ohne passende Signatur zählt als fehlend; die Zähler der Rate-Limits sind nicht signiert.
- **Caches** beschleunigen nur. Eine Instanz ohne Cache fragt den IdP bzw. die Datenbank und kommt zum selben Ergebnis. Zwischengespeicherte Berechtigungen hängen an einer Versionsnummer der Gruppe, die die Datenbank bei jeder Änderung an Rollen und Zuordnungen selbst hochzählt; eine entzogene Berechtigung gilt deshalb sofort auf allen Instanzen.

In Kubernetes setzt das Helm-Chart unter `deploy/helm/tutti` diese Punkte um: Migration als Job vor jedem Upgrade, Worker als eigenes Deployment (optional mit KEDA nach der Länge der Warteschlange), Readiness über `/health/ready` und Rolling Updates (mit einer kurzen Lücke, wenn ein Release eine Migration mitbringt, #370). Einrichtung und ein Test in einem lokalen Cluster mit kind stehen in [deploy/helm/README.md](../deploy/helm/README.md). Für einen Verein bleibt Compose der einfachere Weg.

## Ausfall des Anmeldedienstes

Was ohne den IdP weiterläuft:

- Bestehende Sitzungen im Browser brauchen den IdP nicht und laufen bis zu ihrem Ablauf (24 Stunden).
- API-Tokens mit bekannten Signaturschlüsseln gelten bis zu ihrem Ablauf weiter, die zuletzt bekannten Schlüssel bleiben in Gebrauch.

Was nicht geht:

- Neue Anmeldungen: `/auth/login` und `/auth/callback` zeigen „Der Anmeldedienst ist gerade nicht erreichbar“ mit Status `503` und `Retry-After: 60`.
- Ein API-Token, das den IdP gerade braucht (noch keine Schlüssel bekannt, Gruppen nur über Userinfo), bekommt `503` mit `Retry-After: 30` statt `401`. Die Admin-Markierung des Benutzers bleibt dabei unverändert.

Jeder Aufruf des IdP hat ein Zeitlimit von 5 Sekunden. Nach einem Fehlschlag (nicht erreichbar, Zeitüberschreitung, 5xx, 408, 429 oder eine unbrauchbare Antwort) fragt die API ihn 10 Sekunden lang nicht. Discovery wird einmal am Tag neu gelesen, die Schlüssel stündlich (bei unbekannter `kid` höchstens einmal pro Minute). Mit Valkey teilen alle Instanzen beides samt Zeitpunkt und behalten es 24 Stunden: Die Last auf den IdP wächst nicht mit der Zahl der Instanzen, und eine Instanz, die während eines Ausfalls startet, findet die letzten Schlüssel. Bei mehreren Instanzen ist Valkey deshalb empfohlen. Während eines Ausfalls gelten die letzten Schlüssel bis zu 24 Stunden nach ihrem Abruf weiter, danach antwortet die API mit 503. Das gilt auch für einen Schlüssel, den der IdP inzwischen zurückgezogen hat; Ablauf (`exp`), Aussteller und Empfänger jedes Tokens werden trotzdem geprüft. Wer einen Schlüssel wegen eines Lecks zurückzieht, startet Tutti danach neu und leert die Einträge `tutti:oidc:*` in Valkey. Die Aufrufe zählt `tutti_idp_calls_total` ([Metriken](metriken-und-logs.md)).

Der Lastverteiler prüft `/health/ready` (Datenbank erreichbar, Schema passt) und startet Container neu, deren `/health/live` nicht antwortet. `/health` bleibt für bestehende Prüfungen und fragt nur die Datenbank.

## Ausfall der Datenbank

Ohne Datenbank arbeitet Tutti nicht, aber ein kurzer Ausfall (Neustart, Umschalten auf ein Replikat) soll so wenig
wie möglich auffallen:

- Jede Verbindung hat ein Zeitlimit von 5 Sekunden beim Aufbau, TCP-Keepalive für ruhende Verbindungen (nach 30
  Sekunden Ruhe, dann alle 10 Sekunden, nach 3 fehlenden Antworten gilt sie als tot) und unter Linux ein Zeitlimit
  von 30 Sekunden für unbestätigte Daten (`tcp_user_timeout`). Eine Abfrage an einen Server, der ohne Abmeldung
  verschwunden ist, hängt so etwa eine halbe Minute statt bis zu einer Viertelstunde. Vor jeder Benutzung prüft der
  Pool die Verbindung und ersetzt eine tote. Eigene Werte in `DATABASE_URL` (etwa `?connect_timeout=10`) haben
  Vorrang.
- Bricht eine Anfrage ab, weil die Verbindung weg ist, der Server herunterfährt oder die Datenbank nur noch liest
  (ein früherer Primary, der als Replikat zurückkommt), antwortet Tutti mit `503` und `Retry-After: 5` statt mit
  `500`: im Browser die Fehlerseite „Die Datenbank ist gerade nicht erreichbar“, in der API dieselbe Meldung als
  `detail` (siehe [Fehler der API](api/README.md#fehler)).
- Lesende Anfragen (`GET`, `HEAD`) wiederholt Tutti in diesem Fall einmal nach etwa einer Sekunde mit einer neuen
  Verbindung. Ein Umschalten, das schneller fertig ist, merkt der Benutzer nicht. Schreibende Anfragen wiederholt
  Tutti nie selbst: Ob die Änderung vor dem Abbruch noch gespeichert wurde, weiß nur der Client. Ebenfalls nicht
  wiederholt werden die Rückkehr vom Anmeldedienst (`/auth/callback`, ihr Code gilt nur einmal) und die
  Health-Checks.
- Bis die Datenbank wieder da ist, meldet `/health/ready` `503`, der Lastverteiler schickt dann keine Anfragen mehr.
  `/health` antwortet ebenfalls mit `503` und JSON. `/health/live` bleibt grün, der Ausfall startet keine Instanz
  neu.

## Kalender-Abo

Mitglieder abonnieren ihre Aufgaben, Schichten und Veranstaltungstage per geheimem Link `<BASE_URL>/calendar/<token>.ics` in ihrem Kalender (siehe [Funktionen](funktionen.md)). Für den Betrieb gilt:

- **Token im Zugriffslog des Reverse-Proxys.** Die App schreibt das Token nie in Logs und Metriken, im Zugriffslog von uvicorn steht der Pfad als `/calendar/***.ics`. Das Zugriffslog des Reverse-Proxys (Caddy, Traefik, nginx) enthält dagegen den vollen Pfad mit Token. Wer das Log lesen kann, kann den Feed abrufen. Begrenze die Aufbewahrung des Logs und maskiere den Pfad `/calendar/` im Proxy-Log oder nimm ihn aus.
- **Erreichbar aus dem Internet.** Google Kalender ruft den Link von seinen Servern ab. Die Instanz muss dafür aus dem Internet erreichbar sein, und kein Login vor dem Proxy (Forward-Auth o. Ä.) darf den Pfad `/calendar/` sperren. Der Pfad braucht keine Anmeldung, das Token ist die Zugangsberechtigung.
- **Abrufgrenze.** Der Feed ist je Link auf 120 Abrufe je Stunde begrenzt (`RATE_LIMITS`, Name `calendar`), dazu zählen Fehlversuche je Adresse.
- **Widerruf.** Ein Mitglied ersetzt oder löscht seinen Link selbst unter *Für mich → Kalender-Abo*. Ein Token, das in einem Log gelandet ist, wird so ungültig.
- **Abschalten.** `CALENDAR_FEEDS_ENABLED=false` blendet Menüeintrag und Seite aus, Feed und API antworten `404`. Die gespeicherten Links bleiben und gehen wieder, wenn die Variable eingeschaltet wird.

## Link-Vorschau

Jede Seite trägt im `<head>` Open-Graph- und Twitter-Tags sowie `<meta name="description">` (#589). Sie sind auf allen Seiten gleich und enthalten nie Seiteninhalte: Titel und `og:site_name` kommen aus `INSTANCE_NAME`, die Beschreibung ist ein fester, übersetzter Text, das Bild ist das App-Icon (`icon-512.png`) in der Farbe von `ACCENT`, `og:url` die Adresse der Seite ohne Query-String. Alle Adressen bauen auf `BASE_URL` auf, die deshalb die öffentliche `https://`-Adresse sein muss.

- Die Vorschau-Crawler (WhatsApp, Telegram, Signal, Slack) rufen Links ohne Anmeldung ab. Das Bild unter `/static/icons/` muss für sie erreichbar sein: kein Bot-Schutz, keine Firewall-Regel und kein Login des Proxys davor.
- Anonyme Aufrufe geschützter Seiten bekommen eine zwischengeschaltete Seite (Status `200`, `Cache-Control: no-store`) mit denselben generischen Tags. Sie leitet Browser sofort per Skript (`login-redirect.js`) zur Anmeldung beim Anbieter weiter (mit dem bisherigen `next`-Ziel, Link „Anmelden“ als Rückfall ohne JavaScript). Bewusst gibt es keine Weiterleitung per `<meta http-equiv="refresh">`, die ein Crawler verfolgen und damit bei der Seite des Anbieters landen könnte (Telegram zeigte so keine Vorschau, #589), und kein Crawler führt das Skript aus. Das gilt für jeden Aufruf, es gibt keine Erkennung des Browsers, und die Seite zeigt nichts vom Ziel außer dem Pfad in `og:url`. htmx-Aufrufe, Formulare und die API verhalten sich wie vorher.
- Messenger speichern Vorschauen. Nach einer Änderung an Name, Farbe oder Bild hilft ein neuer Link (etwa mit `?v=2`) oder bei Telegram der Bot `@WebpageBot`, der die Vorschau neu lädt.
- Zeigt Telegram trotzdem keine Vorschau: Im Zugriffslog des Proxys nach dem User-Agent `TelegramBot (like TwitterBot)` suchen. Fehlt die Anfrage, blockiert ein Bot-Schutz oder eine Anmeldung des Proxys (Cloudflare, Forward-Auth) den Crawler oder Telegram nutzt eine gespeicherte, auch leere Vorschau für genau diese Adresse (neuer Link oder `@WebpageBot`). Kommt sie an, mit `curl -A "TelegramBot (like TwitterBot)" <Adresse>` prüfen, dass die Antwort Status `200` hat und die `og:`-Tags enthält.

## Zwischenspeicher und Deploy

Nach einem Update sehen Browser neue Stylesheets und Skripte sofort (#679). Jede Datei unter `/static` steht in den Seiten mit dem Hash ihres Inhalts (`/static/css/layout.css?v=3f9a…`), er entsteht automatisch und ändert sich mit der Datei. Aufrufe mit dem passenden Hash antworten mit `Cache-Control: public, max-age=31536000, immutable`, Aufrufe ohne oder mit altem Hash mit `no-cache` (der Browser fragt per `ETag` nach, ein `304` kostet fast nichts). HTML-Seiten, auch htmx-Teile, und die erzeugten Antworten `/theme/*.css` und `/manifest/*.webmanifest` antworten mit `no-cache`, sofern eine Route nicht selbst etwas Strengeres (`no-store`, `private`) setzt.

- **Reverse-Proxy und CDN.** Sie dürfen `Cache-Control` der App nicht überschreiben und HTML nicht über `no-cache` hinaus zwischenspeichern, sonst liefern sie nach einem Deploy altes HTML mit alten Adressen. Statische Dateien mit `?v=` dürfen sie ein Jahr halten, die Query muss zum Cache-Schlüssel gehören (Traefik und die gängigen CDNs tun das standardmäßig).
- **Dateien in Dateien.** Schriften in `fonts.css` und Bootstrap Icons werden nicht umgeschrieben: Ihre Adressen haben kein `?v=`, der Browser prüft sie bei jeder Nutzung mit einem `304`. So ist nie eine alte Datei zu sehen, und Vendor-Dateien brauchen keine Pflege.
- Die nativen Apps nutzen nur die API und sind nicht betroffen.

## Demo-Installation

Eine Demo dient der Prüfung der nativen App durch Apple und Google und zum Ausprobieren, auch beim Entwickeln. Mit `DEMO_MODE=true`:

- **Anmeldung ohne IdP:** `/auth/login` führt auf `/demo`. Dort wählt man einen von fünf Demo-Benutzern (Vorstand, Notenwart, Inventarwart, Mitglied und ein neues Mitglied ohne Instrument, das das Onboarding zeigt), die in allen Demo-Gruppen Mitglied sind. Keiner ist App-Admin. Die native App liest die Benutzer über `GET /api/v1/demo/users` und holt sich mit `POST /api/v1/demo/token` ein Token (siehe [API](api/README.md)). `/api/v1/server` nennt dann das Merkmal `demo`. Abmelden führt zurück auf `/demo`.
- **Gruppen und Sprache:** Die Demo-Daten enthalten die deutschen Gruppen Stadtkapelle Beispielstadt und Brassband Musterhausen und die englische Gruppe Exampleton Community Band (#576), deren Inhalte (Stücke, Inventar, Projekte, Leihbedingungen) englisch sind. Die Sprache der Oberfläche wählen wie sonst Benutzermenü und Browser, `DEFAULT_LANGUAGE` braucht die Demo nicht.
- **Tägliches Zurücksetzen:** In der Stunde `DEMO_RESET_HOUR` löscht die App das Schema `public` samt allen Tabellen, die gespeicherten Dateien aller Gruppen, Benutzer und Konten, baut die Datenbank mit den Migrationen neu und legt die Demo-Daten (`make seed`) und die Demo-Benutzer wieder an. Beim ersten Start einer leeren Datenbank legt sie die Demo-Daten sofort an. Mehrere Instanzen setzen nur einmal zurück (Advisory Lock in Postgres, Tag des letzten Zurücksetzens als Kommentar am Schema). Der Datenbankbenutzer muss Besitzer des Schemas `public` sein, wie für die Migrationen.
- **Grenzen:** Uploads höchstens `DEMO_MAX_UPLOAD_MB`, je Konto `DEMO_STORAGE_MB` Speicher, 200 Importseiten im Monat, kein Bild-Fallback und keine weiteren Gruppen, auch ohne `QUOTAS_ENABLED`. Die Rate-Limits gelten wie sonst, die Anmeldung als Demo-Benutzer zählt zur Grenze `login`.
- **Was gleich bleibt:** `OIDC_ISSUER`, `OIDC_CLIENT_ID` und `OIDC_CLIENT_SECRET` müssen gesetzt sein, die App fragt den IdP in der Demo aber nicht. Für die native App braucht es `OIDC_API_AUDIENCE` wie sonst, ohne sie antwortet die API mit 404. Tokens des IdP nimmt die API weiter an.

Die Demo-Tokens sind mit einem aus `SECRET_KEY` abgeleiteten Schlüssel signiert (HS256, Aussteller `<BASE_URL>/demo`, 12 Stunden gültig). Ohne `DEMO_MODE` lehnt die API sie immer ab. Eine Demo läuft mit eigener Datenbank, eigenem `DATA_DIR` und eigenem `SECRET_KEY`, nie neben echten Daten.

## Image und Releases

Jedes Release erscheint auf GitHub als ein Commit mit dem Tag `YYYY.MM.N`. Daraus baut [.github/workflows/release.yaml](../.github/workflows/release.yaml) das Image für `linux/amd64` und `linux/arm64` und legt es als `ghcr.io/tutti-verein/tutti:YYYY.MM.N` und `:latest` ab, dazu ein GitHub-Release mit den Änderungen. Pull Requests auf GitHub schließt [.github/workflows/close-prs.yaml](../.github/workflows/close-prs.yaml) mit einem Hinweis, wie Beiträge ins Projekt kommen.

Vor dem Build schreibt der Workflow die Datei `src/tutti/build_info.json` (Version, Commit, Zeitpunkt, Änderungen seit dem letzten Release, nicht in Git). Das Image enthält sie, die Sidebar zeigt daraus die Version und „Was ist neu“ die Änderungen, ohne Netzzugriff. Ohne die Datei (lokaler Start) steht dort „Entwicklungsstand“. „Was ist neu“ und Verwaltung → Allgemein gliedern die Änderungen wie die Release-Notes nach Kategorien (Brechende Änderungen, Sicherheit, Neue Funktionen, Verbesserungen, Fehlerbehebungen, Dokumentation, Tests, Sonstiges; leere entfallen, #682). Jede Kategorie trägt in den Release-Notes und in der App ein Icon (🚨, 🔒, 🚀, 🌟, 🐛, 📚, 🧪, 🔧; #747), Überschriften mit und ohne Icon werden erkannt. Die Zuordnung liefert `scripts/release_notes.sh` aus den Labels der PRs und trägt sie als Schlüssel `category` je Änderung in die Datei ein; das öffentliche Image leitet sie aus den Überschriften des GitHub-Release ab. Fehlt sie (ältere Builds, Abfrage der Labels fehlgeschlagen), erscheint eine einfache Liste.

Neben der Version zeigt die Sidebar die Entwicklungsstufe aus `RELEASE_STAGE` in `src/tutti/build_info.py` (derzeit „Alpha“). Dieselbe Angabe setzt `release.yaml` als Hinweis über die Änderungen jedes GitHub-Release. Ist sie leer, fallen beide Hinweise weg.

## Datenschutz der Mitgliederverwaltung

Maßnahmen, Vorlagen für den Datenschutzbeauftragten, Voraussetzungen an den Host und den Meldeweg bei Datenpannen stehen unter [Datenschutz für Betreiber](datenschutz.md).

Die Kartei enthält persönliche Daten, die nicht ewig bleiben dürfen. Unter „Datenschutz“ in der Verwaltung der Mitgliederverwaltung stellt der Verein die Löschfrist ein (Vorgabe 24 Monate nach dem Austritt; nach dem Tod einstellbar oder leer, damit Verstorbene für die Chronik bleiben). Ist sie abgelaufen, weist die Startseite des Moduls darauf hin, und die Daten werden per Klick gelöscht: Kontakte, Bankdaten, Geburtsdaten, Anschrift, Notizen, Foto und eigene Felder verschwinden auch aus dem Verlauf der Person. Name, Nummer, Ehrungen und Zeiträume bleiben als Chronik, wenn die Einstellung das vorsieht. Das Löschen ist endgültig; ein Bestandteil einer Sicherung bleibt davon unberührt, bis diese ausläuft. Beitragsbuchungen bleiben in der Buchhaltung (deren Fristen gelten dort).

## Sicherung und Updates

Was gesichert wird, wie man zurückspielt und wie Tutti, Postgres und die übrigen Dienste aktualisiert werden, steht unter [Sicherung und Updates](sicherung-und-updates.md).

Das endgültige Löschen eines Kontos (App-Admin, `/admin/accounts/<id>`, nur im Zustand „Zur Löschung“) ist nicht umkehrbar: Es entfernt alle Gruppen des Kontos mit ihren Daten, die Katalogstücke des Kontos und die Dateien im Dateispeicher. Benutzer bleiben, sie sind global. Mit S3 räumt die Instanz nur ihren eigenen lokalen Cache der Mappen auf. Die Lesecaches anderer Instanzen verfallen von selbst, ihre Caches der Mappen bleiben vorerst liegen und lassen sich dort gefahrlos löschen (`DATA_DIR/<Gruppen-ID>/cache`). Das Protokoll nennt nur `Account <id> deleted with N group(s)`, ohne Namen. Sicherungen behalten die Daten, bis ihre Aufbewahrung abläuft (siehe [Ablauf und Aufbewahrung](sicherung-und-updates.md#ablauf-und-aufbewahrung)). Eine automatische Löschung nach einer Frist gibt es noch nicht.

Personenbezogene Daten Dritter im Modul Organisation: Kontakte (#449) und die Helferkartei (#542) speichern Name, Telefon, E-Mail, Notiz, Kreis und Zuordnung von Personen ohne Konto, dazu je Projekt die Anfrage mit Antwort, wer wann angefragt hat, zugesagten Schichten, Wünschen und einer Notiz. Lesen und ändern darf das nur, wer `organisation.helfer` hat. Der Verlauf einer Anfrage enthält nur Antwort, Anfragende, Datum und Schichten, keine Namen und Notizen. Löscht jemand eine Person, entfernt Tutti sie aus allen Anfragen samt Notiz und Wünschen; Antwort und Schichten bleiben anonym für die Zahlen alter Projekte. Personen, die länger als die Frist der Gruppe (Einstellungen der Kartei, Standard drei Jahre, höchstens 20) nicht angefragt wurden, schlägt die Kartei zum Löschen vor; Tutti löscht sie nie selbst. Wird ein Projekt gelöscht, gehen seine Anfragen mit. Sicherungen der Datenbank enthalten die Daten; in den Export des Kontos kommt das Modul Organisation erst mit #451.

Das Zurücksetzen der ganzen Installation (#531, App-Admin, `/admin/reset`) ist ebenfalls nicht umkehrbar. Es geht nur auf der Website mit einer Anmeldung im Browser, nie über die API, die Apps oder den MCP-Server: Es gibt dafür keine Route unter `/api/v1` und kein MCP-Werkzeug, und eine Anfrage mit Bearer-Token bekommt 404 (Basic Auth eines vorgeschalteten Proxys stört nicht). Vorher bietet die Seite den Export jedes Kontos an, der sich unter `/admin/accounts/import` wieder einspielen lässt. Eine Sicherung der Datenbank wie unter [Sicherung und Updates](sicherung-und-updates.md) beschrieben ersetzt er nicht. „Nur Inhalte“ löscht Zeilen in der Reihenfolge der Fremdschlüssel, auch Tabellen späterer Versionen, und lässt Benutzer, Instrumente, Referenzkatalog und Kontingentprofile stehen. „Alles“ löscht das Schema `public` und baut es mit den Migrationen neu wie der nächtliche Reset der Demo, beides in einer Transaktion. Scheitert eine Migration, bleibt die alte Datenbank mit allen Daten stehen, die Dateien werden erst danach gelöscht, und das Log meldet `Factory reset failed (everything)` mit dem Fehler. Rückweg: den Fehler beheben (meist fehlende Rechte auf das Schema `public` oder eine Erweiterung) und `scripts/start.sh migrate` (bzw. `alembic upgrade head`) ausführen, um zu prüfen, dass das Schema vollständig ist; dann den Reset wiederholen. Der Datenbankbenutzer braucht dafür wie für die Migrationen das Schema `public` (das hat der Besitzer der Datenbank). Mit mehreren Instanzen wartet das Löschen, bis offene Transaktionen der übrigen beendet sind. Sitzungen im Browser sind signierte Cookies: „Nur Inhalte“ setzt bei allen Benutzern `sessions_valid_from`, ältere Anmeldungen gelten danach als abgemeldet (eine Anmeldung in derselben Sekunde wie der Reset bleibt gültig, die Anmeldezeit hat ganze Sekunden), „Alles“ entfernt die Benutzer selbst. Bearer-Tokens des Anbieters, mit denen sich Apps und der MCP-Server melden, bleiben bis zu ihrem Ablauf gültig. Sie geben danach nur Zugriff auf das, was nach dem Reset noch da ist; bei „Alles“ legt die erste Anfrage den Benutzer neu an wie eine erste Anmeldung. Das Anwendungslog hält Beginn und Ende mit Variante, Benutzer-ID und Subjekt fest (`Factory reset started (content) by user <id>, subject <sub>`), ohne Namen und E-Mail. Mit S3 gilt für die Caches der Mappen anderer Instanzen dasselbe wie beim Löschen eines Kontos.
