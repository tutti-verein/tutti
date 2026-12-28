# Konfiguration

Alle Werte kommen aus der Umgebung, siehe [.env.example](../.env.example). Die Tabelle nennt die Variablen der Beispiel-Compose. Die Compose setzt daraus `DATABASE_URL` für den Container, `DATA_DIR` ist im Image `/data`. `DATABASE_URL` darf auch eine einfache URI `postgresql://…` oder `postgres://…` sein (etwa aus dem Secret von CloudNativePG), die App ergänzt dann den Treiber psycopg.

| Variable | Bedeutung |
|---|---|
| `BASE_URL` | Öffentliche Adresse der App. Mit `https://` werden Cookies als `Secure` gesetzt. Sie steht in den QR-Codes der Etiketten und muss deshalb die Adresse sein, unter der die App dauerhaft erreichbar ist |
| `APP_STORE_URL` | Store-Seite der nativen App im App Store, angezeigt auf `/app` und der Profilseite. Leer (Standard) lässt den Link weg |
| `PLAY_STORE_URL` | Store-Seite der nativen App bei Google Play, wie `APP_STORE_URL`. Leer (Standard) lässt den Link weg |
| `SECRET_KEY` | Signiert die Sessions, erzeugen mit `openssl rand -hex 32` |
| `SECRET_KEY_PREVIOUS` | Nur während eines Schlüsselwechsels: der bisherige `SECRET_KEY`. Sitzungen damit bleiben gültig und werden mit dem neuen Schlüssel neu signiert, siehe [Secrets rotieren](betrieb.md#secrets-rotieren) |
| `DATA_ENCRYPTION_KEY` | Schlüssel für alle sensiblen Daten, die Tutti verschlüsselt speichert (heute die IBAN der Mitglieder, #719, die der Geldkonten der Buchhaltung, #692, die in Kontoauszügen und Bankregeln, #696, die für Auslagen, #699, und die des Vereins samt der Lastschriftdateien der Beitragsläufe, #720; ein Schlüssel für alle Module), erzeugt mit `python -m tutti.data_crypto new` oder vorab ohne Container mit `openssl rand -base64 32 \| tr '+/' '-_'` (nicht `openssl rand -hex 32`, das ist kein gültiger Schlüssel, siehe [Datenschutz](datenschutz.md#schlüssel-data_encryption_key-vor-dem-ersten-start-erzeugen)). Ohne Schlüssel läuft Tutti, die verschlüsselten Daten (etwa die Bankdaten) sind aber gesperrt. **Geheim, geht der Schlüssel verloren, sind die verschlüsselten Daten unlesbar.** Wechsel siehe [Secrets rotieren](betrieb.md#secrets-rotieren) |
| `DATA_ENCRYPTION_KEY_PREVIOUS` | Nur während eines Schlüsselwechsels: der bisherige `DATA_ENCRYPTION_KEY`, bis `data_crypto rekey` alle verschlüsselten Daten neu verschlüsselt hat |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Datenbank. Das Passwort landet in einer URL, also nur URL-sichere Zeichen verwenden |
| `POSTGRES_VERSION` | Tag von `pgautoupgrade/pgautoupgrade`, Standard `19-alpine`. Ein höherer Major aktualisiert die Datenbank beim Start, siehe [Postgres aktualisieren](sicherung-und-updates.md#postgres) |
| `TUTTI_DB_DIR` | Hostpfad der Datenbank |
| `TUTTI_DATA_DIR` | Hostpfad der PDFs, Logos, Importe und Exporte |
| `PUID`, `PGID` | Benutzer des App-Containers, muss in `TUTTI_DATA_DIR` schreiben dürfen |
| `OIDC_PROVIDER` | Anbieter der Anmeldung: `pocketid` (Standard), `authentik`, `authelia`, `entra` oder `generic` für jeden anderen OIDC-Anbieter. Setzt die Voreinstellungen von `OIDC_SCOPES` und `OIDC_GROUPS_CLAIM` und prüft beim Start Aussteller und API-Einstellungen, ein Fehler bricht den Start ab. Siehe [Anmeldung einrichten](anmeldung.md) |
| `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` | OIDC-Client. Bei Entra muss der Aussteller `https://login.microsoftonline.com/<tenant-id>/v2.0` lauten. `common`, `organizations`, `consumers`, `{tenantid}`, ohne `v2.0` oder mit `http` lehnt der Start ab, sonst kämen Konten jedes Tenants hinein. Bei Authentik ist es der Aussteller der Anwendung `https://<host>/application/o/<slug>/` mit Schrägstrich am Ende, sonst bricht der Start ab. Bei Authelia die Wurzel der Adresse, z. B. `https://auth.example.org` |
| `OIDC_SCOPES` | Scopes der Anmeldung, durch Leerzeichen getrennt. Leer gilt die Voreinstellung: bei `entra` und `authentik` `openid profile email`, sonst zusätzlich `groups` |
| `OIDC_GROUPS_CLAIM` | Claim mit Gruppen oder Rollen. Leer gilt die Voreinstellung: bei `entra` `roles` (App-Rollen), sonst `groups` |
| `OIDC_REQUIRED_GROUPS` | Kommagetrennte Namen aus dem Gruppen-Claim. Wer in keiner davon ist, wird abgelehnt (`403`, es wird kein Benutzer angelegt, in der API `401`). Die nächste Anmeldung fragt mit `prompt=login` neu, damit ein anderes Konto gewählt werden kann. `OIDC_ADMIN_GROUPS` zählen immer mit. Leer lässt jeden zu, den der Anbieter durchlässt |
| `OIDC_ADMIN_GROUPS` | Kommagetrennte Namen der OIDC-Gruppen, deren Mitglieder App-Admin sind. Exakt, ohne Eintrag gibt es keine App-Admins |
| `OIDC_EMAIL_FROM_USERNAME` | `false` (Standard). `true` übernimmt die E-Mail-Adresse aus `preferred_username`, sonst aus `upn`, wenn der Claim `email` fehlt und der Wert wie eine Adresse aussieht (Gastkonten von Entra mit `#EXT#` nie). Passt nur, wenn der Anmeldename der echten Mailadresse entspricht, bei Entra ID also der UPN gleich der Adresse des Postfachs ist, **und** Benutzer ihren Anmeldenamen beim Anbieter nicht selbst ändern können (bei Entra ID vergibt der Administrator den UPN). Die übernommene Adresse dient auch dazu, einen Benutzer per Adresse zu finden (etwa als neuer Besitzer einer Gruppe) und erscheint in der API. Ein selbst änderbarer Anmeldename erlaubte, sich als jemand anderes auszugeben. Sonst gehen außerdem E-Mails und der Abruf des Gravatars an eine falsche Adresse. Ein vorhandener Claim `email` geht immer vor. Das Profil zeigt jedem Mitglied seine Adresse und aus welchem Claim sie stammt, siehe [Microsoft Entra ID](anmeldung.md#microsoft-entra-id) |
| `OIDC_API_AUDIENCE` | Erwartetes `aud` der Access-Tokens für die API (siehe [API anmelden](api-anmelden.md)). Leer schaltet die API ab, ihre Routen antworten dann mit 404 |
| `OIDC_API_SCOPES` | Scopes, die die native App anfragt, veröffentlicht unter `/api/v1/server`. Leer nimmt `OIDC_SCOPES`. Bei Entra mit API Pflicht: ein Scope der eigenen API, z. B. `api://<client-id>/access_as_user` |
| `OIDC_API_ISSUER` | Aussteller der Access-Tokens der nativen App, wenn er von `OIDC_ISSUER` abweicht (Authentik: ein eigener Provider und damit ein eigener Aussteller `https://<host>/application/o/<slug-der-app>/`). Leer nimmt `OIDC_ISSUER`. `/api/v1/server` veröffentlicht diesen Aussteller und seine Discovery-URL, die API prüft `iss` dagegen. Bei Entra und Authentik prüft der Start ihn wie `OIDC_ISSUER` |
| `OIDC_API_CLIENT_ID` | Client-ID der nativen App beim IdP, veröffentlicht unter `/api/v1/server`. Leer nimmt `OIDC_API_AUDIENCE` (bei PocketID dieselbe) |
| `INSTANCE_NAME` | Name der Installation in der Serverliste der App, Standard `Tutti` |
| `DEFAULT_LANGUAGE` | Sprache der Oberfläche und der API-Texte, wenn weder die Sprachwahl im Benutzermenü noch der Browser (`Accept-Language`) eine unterstützte Sprache nennt: `de` (Standard) oder `en`. Für eine englische Instanz (etwa eine Demo) `en` setzen |
| `OIDC_FETCH_PICTURE` | `true` (Standard) holt bei jedem Login das Profilbild (Claim `picture`, nur vom Host von `OIDC_ISSUER`, höchstens 1 MB, PNG, JPEG oder WebP) und liefert es selbst aus. `false` lässt es bei den Initialen und löscht gespeicherte Bilder beim nächsten Login, sofern `GRAVATAR_FALLBACK` aus ist |
| `OIDC_GRAPH_PHOTO` | `true` (Standard), nur wirksam bei `OIDC_PROVIDER=entra` und `OIDC_FETCH_PICTURE=true`. Fordert beim Web-Login zusätzlich den Scope `User.Read` an und holt das Foto des Mitglieds mit dem Zugriffstoken des Logins aus Microsoft Graph (nur `https://graph.microsoft.com/v1.0/me/photo/$value`). Vor dem Update `User.Read` in der App-Registrierung eintragen und die Administratoreinwilligung erteilen: Ohne sie sieht der Benutzer eine Zustimmungsseite, bei gesperrter Benutzerzustimmung scheitert der Login. `false` für Tenants, die `User.Read` nicht erteilen wollen. Ein selbst gesetztes `OIDC_SCOPES` geht vor. Siehe [Profilbilder](profilbilder.md#foto-aus-microsoft-entra-id) |
| `PROFILE_PICTURE_UPLOAD` | `true` (Standard). Mitglieder können in „Mein Profil“ und über die API ein eigenes Profilbild hochladen (höchstens 1 MB, PNG, JPEG oder WebP, wird auf höchstens 256 px verkleinert). Es geht dem Bild des Anmeldedienstes und Gravatar vor. `false` blendet die Bedienelemente aus und lässt Hochladen mit 404 antworten, schon hochgeladene Bilder bleiben sichtbar und lassen sich noch entfernen. Siehe [Profilbilder](profilbilder.md#eigenes-bild-hochladen) |
| `GRAVATAR_FALLBACK` | `false` (Standard). `true` holt das Bild von Gravatar, wenn der Anbieter keins liefert (etwa Microsoft Entra ID) oder der Claim `picture` auf einen fremden Host zeigt oder `OIDC_FETCH_PICTURE=false` ist, mit denselben Prüfungen, siehe [Profilbilder von Gravatar](profilbilder.md#profilbilder-von-gravatar) |
| `CALENDAR_FEEDS_ENABLED` | `true` (Standard). `false` blendet *Mein Profil → Kalender-Abo* und die Seite aus, die Feed-Route `/calendar/<token>.ics` und die API `/api/v1/me/calendar` antworten `404`. Gespeicherte Links bleiben erhalten und gehen wieder, wenn die Variable eingeschaltet wird. Siehe [Kalender-Abo](betrieb.md#kalender-abo) |
| `IMPORT_WORKER` | `true` (Standard) verarbeitet die Aufträge des Import-Assistenten und die großen „Meine Mappe“-Downloads (#408) auf je einem Thread des App-Prozesses. Dazu laufen dort die Erinnerungen an Sitzungen, die Mails zu Auslagen und Spenden und der Abgleich der Mitgliedschaften mit der Kartei. `false` schaltet **alles** davon ab und ist nur richtig, wenn der Dienst `worker` läuft (siehe [Mehrere Instanzen](betrieb.md#mehrere-instanzen)). Beim Start steht das im Log. Wer den Import nicht braucht, schaltet das Modul „Import“ in der Gruppe aus und lässt die Variable auf `true` |
| `IMPORT_WORKER_THREADS` | Aufträge, die ein Prozess gleichzeitig bearbeitet, Standard `1` |
| `STORAGE_BACKEND` | `local` (Standard): Dateien unter `DATA_DIR`. `s3`: Dateien in einem S3-kompatiblen Bucket, den alle Instanzen teilen. `DATA_DIR` hält dann nur Zwischenablage und Caches der Instanz |
| `S3_BUCKET`, `S3_PREFIX` | Bucket und optionales Präfix der Schlüssel (z. B. `tutti`), nur mit `STORAGE_BACKEND=s3` |
| `S3_ENDPOINT_URL`, `S3_REGION` | Adresse eines selbst betriebenen Speichers (MinIO, Garage) und Region. Leer nutzt AWS bzw. dessen Standard |
| `S3_PATH_STYLE` | `true` (Standard): Adressen der Form `<endpoint>/<bucket>`, wie sie die meisten selbst betriebenen Speicher brauchen. `false` überlässt die Form dem S3-Client (AWS) |
| `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` | Zugang zum Bucket, der Schlüssel **nur** in `.env.local` oder als Secret. Beide leer nimmt die üblichen Quellen von AWS (`AWS_*`, Rolle der Maschine) |
| `VALKEY_URL` | Valkey als Cache, in der Beispiel-Compose ohne Angabe ihr Dienst `valkey` (`valkey://valkey:6379/0`). Teilt Rate-Limits und Caches (Schlüssel des IdP, Userinfo der API, Berechtigungen). Ohne Valkey (außerhalb der Compose leer, oder solange Valkey nicht antwortet) bleibt alles im Speicher des Prozesses. Abschalten in der Compose: Dienst `valkey` und die Zeile `VALKEY_URL` herausnehmen |
| `VALKEY_PASSWORD` | Passwort von Valkey, **nur** in `.env.local` oder als Secret. Leer für ein Valkey ohne Passwort im internen Netz |
| `VALKEY_PREFIX` | Präfix aller Schlüssel, Standard `tutti:`. Trennt mehrere Installationen auf einem Valkey |
| `RATE_LIMITS_ENABLED` | `true` (Standard): Anmeldung (100 je 5 Minuten und Adresse, großzügig, weil eine ganze Kapelle hinter einem Router eine Adresse teilt), Uploads (300 je Stunde und Nutzer), die Eingabehilfe (600 je Minute und Nutzer), das Auflösen von Kurzlinks (120 je Minute und Nutzer), das Zeichnen von Etiketten, der Export des Inventars und Leih- und Ausgabescheine (je 30 je Minute und Nutzer, auch im Browser), forScore-Setlists mit PDFs (10 je Minute und Nutzer, auch im Browser), PDFs von Tagesordnung und Protokoll des Ausschusses (30 je Minute und Nutzer, auch im Browser), der Versand an den Ausschuss per E-Mail (10 je Stunde und Nutzer, auch im Browser), Meldungen von Schäden und Verlusten unter „Meine Ausrüstung“ (10 je Tag und Nutzer, auch im Browser; dazu höchstens 3 offene Meldungen je Gegenstand und Mitglied und 10 Fotos aus Meldungen je Gegenstand, unabhängig von diesem Schalter), das Prüfen der festgeschriebenen Bücher (10 je 10 Minuten und Nutzer, auch im Browser), der Kalender-Feed (120 je Stunde und Link, dazu Fehlversuche je Adresse), das Erneuern der Anmeldung von KI-Assistenten bei Entra ID (300 je 5 Minuten und Adresse) und die API (1200 je Minute und Nutzer) werden begrenzt, darüber antwortet die App mit `429`. Sonstige Downloads im Browser sind nie begrenzt, Downloads über die API zählen zur Grenze `api`. Grenzen je Adresse brauchen die echte Adresse des Clients, siehe `FORWARDED_ALLOW_IPS` |
| `RATE_LIMITS` | Ändert einzelne Grenzen, z. B. `login=10/60,api=600/60` (Anfragen je Sekunden). Namen: `login`, `upload`, `suggest`, `links`, `labels`, `export`, `slips`, `toc`, `timeline`, `shifts`, `forscore`, `reports`, `committee_pdf`, `committee_mail`, `calendar`, `books_check`, `mcp_token`, `api` |
| `MIGRATE_ON_START` | `true` (Standard) bringt beim Start des Containers die Datenbank auf den Stand. Starten mehrere Container gleichzeitig, migriert einer, die anderen warten. Mit mehreren Instanzen trotzdem `false` und einmal der Dienst `migrate` |
| `IMPORT_POLL_SECONDS` | Wartezeit des Workers (Import und Mappen-Export) bei leerer Warteschlange in Sekunden, Standard `2` |
| `IMPORT_STOP_TIMEOUT_SECONDS` | So viele Sekunden lässt ein Worker, der beendet wird (Neustart, Update, Herunterskalieren), laufende Importe und Mappen-Exporte noch fertig werden. Neue Aufträge nimmt er dann nicht mehr an. Standard `25`, unter der Frist des Containers (Compose `stop_grace_period` in der Beispiel-Compose 30 s, Kubernetes `terminationGracePeriodSeconds` Standard 30 s). Wer lange Importe erwartet, hebt beide gemeinsam an. Im App-Prozess (`IMPORT_WORKER=true`) beginnt die Frist erst, wenn offene Anfragen beantwortet sind. Ein Import, der nicht rechtzeitig fertig wird, startet nach 5 Minuten ohne Fortschritt neu und zählt dabei als Versuch (höchstens 3) |
| `IMPORT_MAX_RUNNING_PER_GROUP` | Höchstzahl gleichzeitig laufender Importe einer Gruppe über alle Worker, Standard `0` (keine Grenze). Unabhängig davon bedient die Warteschlange die Gruppen reihum, ein großer Import einer Gruppe hält die anderen höchstens einen Auftrag lang auf |
| `IMPORT_RETENTION_DAYS` | Tage nach dem Ende, nach denen die nächtliche Pflege fertige (`done`) oder fehlgeschlagene Importaufträge samt hochgeladenem PDF löscht, die niemand bestätigt hat, Standard `30`, `0` heißt nie. Bestätigte Importe verschwinden schon bei der Bestätigung, wartende und laufende Aufträge bleiben unberührt. Gelöscht wird wie von Hand, das Speicherkontingent folgt. Läuft nur mit `QUOTA_RECONCILE` |
| `IMPORT_VISION_ENDPOINT`, `IMPORT_VISION_MODEL` | Optionaler Bild-Fallback: Basisadresse eines OpenAI-kompatiblen Chat-Endpunkts (z. B. `https://host/v1`) und Modellname. Beide leer (Standard) heißt aus |
| `IMPORT_VISION_API_KEY` | Schlüssel für den Endpunkt, **nur** in `.env.local` oder als Secret, nie in der `.env` |
| `IMPORT_VISION_TIMEOUT_SECONDS` | Wartezeit je Anfrage, Standard `30`. Danach bleibt die Seite „unsicher“ |
| `ACCENT` | Standard-Akzentfarbe: `petrol` (Standard), `red`, `orange`, `yellow`, `blue` oder `purple` |
| `MAX_UPLOAD_MB` | Größenlimit für einen PDF-Upload und für jede Datei, die an einen Inventargegenstand angehängt wird, Standard `100`. Für den Import eines Kontos durch einen App-Admin gelten 4 GB |
| `QUOTAS_ENABLED` | `false` (Standard): Die Zähler laufen, Grenzen gelten nicht. `true`: Die Kontingentprofile (App-Admin unter `/admin/quotas`) gelten. Ab 80 % warnt die Oberfläche, bei 100 % lehnt der Server neue Uploads, Importe, Aufnahmen von Mitgliedern und Gruppen ab. Lesen, Löschen und Export gehen immer |
| `DEMO_MODE` | `false` (Standard). `true` macht die Installation zur öffentlichen Demo, siehe [Demo-Installation](betrieb.md#demo-installation). **Nie** bei einer Installation mit echten Daten: Jede Nacht wird die ganze Datenbank gelöscht |
| `DEMO_RESET_HOUR` | Stunde (0–23, Zeitzone `TZ`), in der die Demo zurückgesetzt wird, Standard `3` |
| `DEMO_MAX_UPLOAD_MB` | Größte Datei in der Demo, Standard `5`. Gilt statt `MAX_UPLOAD_MB`, wenn kleiner |
| `DEMO_STORAGE_MB` | Speicher eines Kontos in der Demo, Standard `100`, auch ohne `QUOTAS_ENABLED` |
| `QUOTA_RECONCILE` | `true` (Standard) gleicht die Zähler beim Start und jede Nacht nach 4 Uhr (Zeitzone `TZ`) gegen Dateien und Tabellen ab und schreibt die Tageswerte der Statistik. Davor läuft die nächtliche Pflege der Module (z. B. `IMPORT_RETENTION_DAYS`), bei `false` entfällt sie. Nur zum Testen abschalten |
| `METRICS_ENABLED` | `false` (Standard): `/metrics` antwortet `404`. `true` liefert Metriken im Prometheus-Format |
| `METRICS_TOKEN` | Optional, nur in `.env.local` oder als Secret: verlangt `Authorization: Bearer <token>` für `/metrics` |
| `FORWARDED_ALLOW_IPS` | Adressen der Reverse-Proxys, deren `X-Forwarded-For` und `X-Forwarded-Proto` gelten, Standard `*` (jeder). Bei `*` den Port nur über den Proxy erreichbar machen. Der Proxy muss `X-Forwarded-For` ersetzen statt anhängen, sonst kann ein Client eine fremde Adresse vorgeben und die Grenzen je Adresse umgehen |
| `LOG_FORMAT` | `text` (Standard) oder `json` (ein JSON-Objekt je Zeile mit Request-Id) |
| `ACCESS_LOG_CLIENT_IPS` | `true` (Standard). `false` schreibt `-` statt der Adresse des Aufrufers ins Zugriffslog, etwa für eine Demo ohne personenbezogene Daten. Die Rate-Limits zählen weiter je Adresse, die Adresse steht dann nur für die Dauer des Zeitfensters als Zähler im Speicher des Prozesses bzw. in Valkey (ohne Persistenz) und in keinem Log. |
| `TZ` | Zeitzone des Containers, z. B. `Europe/Berlin`. Sie bestimmt, welcher Tag „heute“ ist (Aussondern, Ausgabe, Fälligkeiten, Tage der Statistik, Monat der Kontingente, letzter Tag geteilter Setlists) und in welcher Zeit die Seiten Uhrzeiten zeigen. Ohne `TZ` gilt UTC |
| `SMTP_HOST` | Adresse des SMTP-Relays für den E-Mail-Versand, siehe [E-Mail-Versand](#e-mail-versand). Leer (Standard) schaltet den Versand aus |
| `SMTP_PORT` | Port des Relays. `0` (Standard) nimmt den üblichen Port der Verbindung: 587 bei `starttls`, 465 bei `ssl`, 25 bei `none` |
| `SMTP_SECURITY` | Art der Verbindung: `starttls` (Standard), `ssl` (verschlüsselt von Anfang an) oder `none` (unverschlüsselt, nur im vertrauenswürdigen Netz). Mit `none` und `SMTP_USER` geht auch das Passwort unverschlüsselt über das Netz, die Seite „Allgemein“ warnt dann |
| `SMTP_USER`, `SMTP_PASSWORD` | Anmeldung am Relay, das Passwort **nur** in `.env.local` oder als Secret. Beide leer sendet ohne Anmeldung, nur eins von beiden bricht den Start ab |
| `SMTP_FROM_ADDRESS` | Absenderadresse, Pflicht, sobald `SMTP_HOST` gesetzt ist (sonst bricht der Start ab) |
| `SMTP_FROM_NAME` | Anzeigename des Absenders. Leer nimmt `INSTANCE_NAME` |
| `SMTP_TIMEOUT` | Wartezeit auf den Relay in Sekunden, Standard `10` |
| `SMTP_VERIFY_TLS` | `true` (Standard) prüft das Zertifikat des Relays. `false` nimmt auch selbst signierte Zertifikate, nur im vertrauenswürdigen Netz: Die Verbindung ist dann verschlüsselt, der Relay aber nicht geprüft |
| `SOURCE_URL` | Adresse des Quellcodes (AGPL). Sie steht im Fenster „Was ist neu“ (Version unter dem Benutzerblock der Sidebar) und unter Verwaltung → Allgemein, ebenso die Links zum Changelog und zur Lizenz. Das veröffentlichte Image setzt sie beim Build, ohne sie fehlen diese Links |

Nur mit der laufenden Sicherung der Datenbank ([compose.backup.yaml](../compose.backup.yaml), siehe [Laufende Sicherung mit WAL-G](sicherung-und-updates.md#laufende-sicherung-mit-wal-g)), die App selbst liest sie nicht:

| Variable | Bedeutung |
|---|---|
| `WALG_S3_PREFIX` | Bucket und Pfad dieser Datenbank, z. B. `s3://backups/tutti-pg19`. Ein neues Postgres-Major bekommt einen neuen Pfad |
| `WALG_S3_ENDPOINT`, `WALG_S3_REGION` | Adresse eines selbst betriebenen Speichers (MinIO, Garage) und Region, Standard `us-east-1`. Leer nutzt AWS |
| `WALG_S3_FORCE_PATH_STYLE` | `true` (Standard): Adressen der Form `<endpoint>/<bucket>`, wie sie die meisten selbst betriebenen Speicher brauchen |
| `WALG_S3_ACCESS_KEY_ID`, `WALG_S3_SECRET_ACCESS_KEY` | Zugang nur für diesen Bucket, der Schlüssel **nur** in `.env.local` oder als Secret |
| `WALG_COMPRESSION_METHOD` | `zstd` (Standard) oder `lz4` |
| `WALG_BACKUP_INTERVAL_HOURS` | Stunden zwischen zwei Vollsicherungen, Standard `24` |
| `WALG_RETAIN_FULL` | Vollsicherungen, die bleiben, Standard `7`. Zurückspielen geht auf jeden Zeitpunkt seit der ältesten |
| `WALG_ARCHIVE_TIMEOUT` | Sekunden, nach denen ein WAL-Segment auch halb voll archiviert wird, Standard `60`. So viel geht höchstens verloren |
| `WALG_PG_USER` | Besitzer des Datenverzeichnisses, unter dem Sicherung und Prüfung laufen: `70:70` (Standard) für die `-alpine`-Images von Postgres, `999:999` für `-debian` |
| `WALG_RESTORE_PG_MAJOR`, `WALG_RESTORE_BACKUP`, `WALG_RESTORE_TARGET_TIME` | Nur beim Zurückspielen: Postgres-Major (Standard `19`, wie `POSTGRES_VERSION`), Vollsicherung (`LATEST` oder ein Name aus `wal-g backup-list`) und Zeitpunkt, bis zu dem das WAL eingespielt wird (leer: alles) |

## E-Mail-Versand

Tutti verschickt E-Mails über einen Relay, den ihr selbst wählt, und bringt keinen Mailserver mit (siehe [Komponenten](komponenten.md#e-mail-versand-smtp-relay)). Darüber gehen Tagesordnungen, Protokolle und Erinnerungen des Ausschusses, die Hinweise zu Auslagen (#699), Zuwendungsbestätigungen an Spender (#700) und die Test-E-Mail unter *Verwaltung → Allgemein* oder `docker compose exec tutti python -m tutti.mail test <adresse>`. Beispiele für die `.env`, das Passwort gehört in die `.env.local`:

```bash
# Eigener Mailserver (z. B. Postfix) im internen Netz, ohne Anmeldung
SMTP_HOST=mail.example.org
SMTP_SECURITY=none
SMTP_FROM_ADDRESS=tutti@example.org

# Brevo: Port 587 mit STARTTLS (Standard), Anmeldung mit den SMTP-Zugangsdaten des Kontos
SMTP_HOST=smtp-relay.brevo.com
SMTP_USER=<login>
SMTP_FROM_ADDRESS=tutti@example.org

# Mailgun: 587 mit STARTTLS (Standard), für 465 zusätzlich SMTP_SECURITY=ssl
SMTP_HOST=smtp.mailgun.org
SMTP_USER=postmaster@mg.example.org
SMTP_FROM_ADDRESS=tutti@mg.example.org

# Allgemeiner Mailanbieter mit SSL auf 465
SMTP_HOST=smtp.example.org
SMTP_SECURITY=ssl
SMTP_USER=tutti@example.org
SMTP_FROM_ADDRESS=tutti@example.org
```

```bash
# .env.local
SMTP_PASSWORD=<passwort>
```

Bei `none` gilt Port 25, bei `ssl` 465, sonst 587, `SMTP_PORT` ändert das. Ein Relay im eigenen Netz mit selbst signiertem Zertifikat braucht `SMTP_VERIFY_TLS=false`. Der Relay muss den Absender erlauben, sonst lehnt er die E-Mail ab.

## MCP-Server

Der optionale [MCP-Server](mcp.md) prüft die Access-Tokens der Mitglieder wie die API, mit einer eigenen Audience. Er nutzt alle Variablen der App außer `OIDC_CLIENT_SECRET`, die darf in seinem Container fehlen. Keiner dieser Werte ist ein Geheimnis. `MCP_PUBLIC_URL`, `MCP_OIDC_CLIENT_ID`, `MCP_GATEWAY_URL` und `MCP_ASSISTANTS` liest auch die App, für den Abschnitt „KI-Assistent verbinden“ der Profilseite. An `MCP_OIDC_AUDIENCE` erkennt sie, dass es einen MCP-Server gibt, und antwortet an seiner Stelle mit `503`, solange er nicht läuft.

| Variable | Bedeutung |
|---|---|
| `MCP_OIDC_AUDIENCE` | `aud` der Access-Tokens für den MCP-Server (eigener Client beim Anbieter, weder `OIDC_API_AUDIENCE` noch `OIDC_CLIENT_ID`): bei PocketID mit direkten Clients die Adresse des Servers, hinter einem Gateway ohne Resource Indicator die Client-ID, bei Entra die Anwendungs-ID, siehe [MCP-Server](mcp.md#anbieter). Pflicht für den Dienst `mcp` |
| `MCP_OIDC_ISSUER` | Aussteller dieser Tokens, falls nicht `OIDC_ISSUER` (nur Authentik) |
| `MCP_OIDC_SCOPES` | Scopes für die Clients, leer gilt `OIDC_SCOPES`. Bei Entra Pflicht mit dem Scope der eigenen API (`https://<host>/mcp/access`, `api://<client-id>/<scope>` nur für Clients ohne `resource`), bei PocketID mit direkten Clients zusätzlich `access` |
| `MCP_PUBLIC_URL` | Adresse, unter der die Clients `/mcp` erreichen, falls nicht `<BASE_URL>/mcp` (hinter einem Gateway im internen Netz dessen interne Adresse). Die Profilseite zeigt sie den Mitgliedern |
| `MCP_OIDC_CLIENT_ID` | Client-ID des öffentlichen Clients „Tutti MCP“ beim Anbieter (PocketID) bzw. Anwendungs-ID (Entra ID), kein Geheimnis. Sobald sie gesetzt ist, zeigt die Profilseite den Abschnitt „KI-Assistent verbinden“, und `GET /api/v1/server` liefert das Feld `mcp` (sonst `null`). Hinter einem Gateway gilt stattdessen `MCP_GATEWAY_URL` |
| `MCP_GATEWAY_URL` | Adresse des MCP-Servers in einem MCP-Gateway (etwa LiteLLM), mit dem die Mitglieder ihren Assistenten statt mit dem Server verbinden. Gesetzt zeigt die Profilseite sie statt `MCP_PUBLIC_URL` (dann die interne Adresse für das Gateway) und keine Client-ID, die hält das Gateway. Schaltet den Abschnitt auch ohne `MCP_OIDC_CLIENT_ID` ein |
| `MCP_ASSISTANTS` | Komma-Liste der Assistenten, deren Rücksprungadresse beim Anbieter eingetragen ist (hinter einem Gateway: die dort freigegebenen): `claude`, `chatgpt`, `gemini`, `copilot`, `mistral`, `perplexity`. Sie stehen unter „Eingerichtet für:“ auf der Profilseite, die Reihenfolge bleibt. Ein unbekannter Schlüssel bricht den Start ab, die Meldung nennt die erlaubten |
