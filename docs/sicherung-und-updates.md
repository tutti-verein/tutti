# Sicherung und Updates

Wie eine Installation gesichert, zurückgespielt und aktualisiert wird. Die Namen von Diensten und Variablen stammen aus der [compose.yaml](../compose.yaml) und der [Konfiguration](konfiguration.md), der Stack selbst steht unter [Betrieb mit Docker](betrieb.md).

Alle Befehle auf dieser Seite laufen im Ordner der `compose.yaml` und brauchen beide Env-Dateien, sonst bricht Compose ab, weil die Secrets fehlen. In jeder neuen Shell und in jedem Skript deshalb zuerst:

```bash
export COMPOSE_ENV_FILES=.env,.env.local
```

## Was gesichert wird

| Bestandteil | Wo | Wie |
|---|---|---|
| Datenbank | Dienst `db`, Volume `TUTTI_DB_DIR` | `pg_dump -Fc` bei laufender Datenbank, nie das Verzeichnis kopieren; optional zusätzlich laufend mit WAL-G (siehe unten) |
| Dateien | `TUTTI_DATA_DIR`, mit `STORAGE_BACKEND=s3` der Bucket | Dateien kopieren, ohne Caches |
| Konfiguration | `compose.yaml`, `.env` | am besten in Git |
| Secrets | Passwortmanager | Originale dort, nicht in der Sicherung der Dateien |
| Anmeldedienst | beim Betreiber des IdP | bei eigenem IdP mit dessen Datenbank sichern |

**Datenbank.** Ein Dump bei laufender Datenbank ist konsistent, eine Kopie von `TUTTI_DB_DIR` im laufenden Betrieb nicht. Der Dump enthält persönliche Daten, die Datei bekommt deshalb nur Rechte für den Besitzer:

```bash
umask 077
docker compose exec -T db pg_dump -U <POSTGRES_USER> -Fc <POSTGRES_DB> > tutti.dump
```

**Dateien.** `TUTTI_DATA_DIR` enthält Stimmen, Logos, Schriften, Fotos und Dokumente des Inventars (unter `<gruppe>/inventory/`, nicht in der Datenbank), Profilbilder und Kontoexporte. Die Ordner `cache/` (zusammengebaute Mappen und Stimmen mit Metadaten, der nächtliche Abgleich löscht sie nach drei Tagen ohne Nutzung), `.staging/` und `.s3-cache/` entstehen bei Bedarf neu und bleiben draußen. Mit `STORAGE_BACKEND=s3` liegen die Dateien im Bucket unter `S3_PREFIX`, dort auch Kopien großer Mappen-Exporte unter `<gruppe>/cache/` (#408), die eine Kopie des Buckets auslassen darf. Die Versionierung des Anbieters ersetzt keine eigene Kopie, sie schützt nicht vor einem gelöschten Bucket oder Konto.

**Secrets.** Das Original jedes Secrets liegt im Passwortmanager (siehe [Secrets rotieren](betrieb.md#secrets-rotieren)). Geht `SECRET_KEY` verloren, gehen keine Daten verloren, alle melden sich neu an. `POSTGRES_PASSWORD` steckt nicht im Dump: Nach dem Zurückspielen in eine neue Datenbank setzt man es neu. Anders `DATA_ENCRYPTION_KEY`: Mit diesem Schlüssel sind die Bankverbindungen in Kartei und Buchhaltung verschlüsselt. **Ohne ihn sind sie auch in jeder Sicherung unlesbar**, der Rest der Daten nicht. Er gehört deshalb in den Passwortmanager, getrennt von der Sicherung und auch dann erreichbar, wenn der Server weg ist. Nach einem Wechsel des Schlüssels hebt man den alten so lange auf, wie es Sicherungen von davor gibt.

**Anmeldedienst.** Tutti erkennt Benutzer nur an ihrer Kennung beim Anbieter (`sub`, bei Entra `oid`). Ein selbst betriebener Anbieter (etwa PocketID, Authentik oder Authelia) gehört mit seiner Datenbank in dieselbe Sicherung. Wird er neu aufgesetzt, bekommen alle neue Kennungen, und Tutti hält sie für neue Benutzer ohne Gruppen. Bei Entra liegen die Konten bei Microsoft, dort genügen Client-ID und Secret.

**Nicht nötig:** Valkey (nur Cache), die Zertifikate des Reverse-Proxys (entstehen neu) und alle Caches.

Der Kontoexport (ZIP auf der Kontoseite) hilft bei einem Umzug von Gruppen, ist aber keine Sicherung. Beim Import darf das Archiv bis zu 4 GB groß sein, unabhängig von `MAX_UPLOAD_MB`, aber nur für einen App-Admin. Ein Reverse-Proxy mit eigenem Limit (nginx: `client_max_body_size`) muss das für `/admin/accounts/import` und `/api/v1/admin/accounts/import` ebenfalls erlauben. Der Export enthält außer den Daten für den Import auch lesbare Tabellen (XLSX und CSV), siehe [Tabellenexport](export.md). Die Buchhaltung zieht mit um: Nummern, Festschreibung und Protokoll bleiben, wie sie waren (#706). Sie lässt sich je Installation nur einmal einlesen, solange die alten Bücher dort noch liegen. Auch die Mitgliederkartei zieht mit um (#1042), nur die Anmeldungen der Mitglieder musst du dort neu verbinden. Damit auch die Bankverbindungen ankommen, muss auf der neuen Installation vor dem Import `DATA_ENCRYPTION_KEY` gesetzt sein.

## Ablauf und Aufbewahrung

Die Empfehlung:

- **Täglich nachts:** erst der Dump, dann die Dateien. Dateien, die zwischen beiden entstehen, haben keine Zeile in der Datenbank und stören nicht. Wer es ganz konsistent will, stoppt dafür kurz die Dienste `tutti`, `worker` und `mcp` (soweit sie laufen), die Datenbank läuft weiter.
- **Eine Kopie außer Haus** mit einem Werkzeug, das versioniert, verschlüsselt und nur Änderungen überträgt, etwa restic oder Borg (3-2-1: drei Kopien, zwei Medien, eine an einem anderen Ort). Verschlüsselt, weil Namen, Ausgaben, Rechnungen und Profilbilder darin stehen.
- **Aufbewahrung** zum Beispiel 7 tägliche, 4 wöchentliche und 12 monatliche Stände.

Ein Beispiel mit restic. Das Passwort des Repositorys liegt in einer Datei mit Rechten nur für den Besitzer oder kommt aus dem Passwortmanager, nie ins Skript:

```sh
#!/bin/sh
# Nightly backup of Tutti: database dump first, then the files.
set -eu
umask 077

cd <compose-verzeichnis>
# Cron does not know the variable of your shell; without it Compose finds no secrets and stops
export COMPOSE_ENV_FILES=.env,.env.local
export RESTIC_REPOSITORY=<ziel>
export RESTIC_PASSWORD_FILE=<passwortdatei>

dump=<arbeitsverzeichnis>/tutti.dump
docker compose exec -T db pg_dump -U <POSTGRES_USER> -Fc <POSTGRES_DB> > "$dump.new"
# Only a complete dump replaces the last one
mv "$dump.new" "$dump"

restic backup "$dump" <TUTTI_DATA_DIR> compose.yaml .env \
  --exclude '<TUTTI_DATA_DIR>/*/cache' \
  --exclude '<TUTTI_DATA_DIR>/.staging' \
  --exclude '<TUTTI_DATA_DIR>/.s3-cache'
restic forget --keep-daily 7 --keep-weekly 4 --keep-monthly 12 --prune
```

Mit `STORAGE_BACKEND=s3` entfällt `<TUTTI_DATA_DIR>`, der Bucket wird mit einem eigenen Werkzeug (etwa `rclone`) an einen anderen Ort kopiert, ohne die Schlüssel unter `<gruppe>/cache/` (etwa `rclone copy --exclude '*/cache/**'`).

Prüfen:

- Das Skript einmal so starten, wie es nachts läuft, also aus Cron und nicht aus der eigenen Shell, und danach mit `restic snapshots` nachsehen.
- Das Werkzeug meldet Fehler per Mail oder Benachrichtigung, ein stiller Fehlschlag fällt sonst erst im Ernstfall auf.
- Mindestens einmal im Quartal ein Probe-Zurückspielen in eine getrennte Installation mit eigener Datenbank, eigenem Datenverzeichnis und eigener Adresse, nie über die echten Daten.

## Laufende Sicherung mit WAL-G

Der nächtliche Dump verliert im Ernstfall bis zu einem Tag. Wer weniger verlieren will, schaltet mit [compose.backup.yaml](../compose.backup.yaml) zusätzlich eine laufende Sicherung der Datenbank mit [WAL-G](https://github.com/wal-g/wal-g) ein. Sie schreibt in einen S3-kompatiblen Speicher (etwa MinIO, Garage oder einen Anbieter), möglichst auf einem anderen Gerät als die Datenbank:

- Die Datenbank legt jedes fertige WAL-Segment sofort im Speicher ab, spätestens nach `WALG_ARCHIVE_TIMEOUT` Sekunden (Standard 60). So viel geht höchstens verloren, wenn der Server ausfällt.
- Der Dienst `walg-backup` legt alle `WALG_BACKUP_INTERVAL_HOURS` Stunden eine Vollsicherung an und behält die letzten `WALG_RETAIN_FULL` (Standard 7) samt dem WAL dazwischen. Zurückspielen geht damit auf jeden Zeitpunkt seit der ältesten Vollsicherung. Nach einem Neustart wartet er den Rest des Intervalls ab, ohne Sicherung im Speicher sichert er sofort.

Die Dateien unter `TUTTI_DATA_DIR` sichert WAL-G nicht, der nächtliche Ablauf oben bleibt dafür. Der Dump läuft am besten weiter: Er ist unabhängig von WAL-G und lässt sich in jedes neuere Postgres einspielen.

Alle Befehle brauchen beide Compose-Dateien und beide Env-Dateien, sonst bricht Compose wegen fehlender Pflichtwerte ab. Unten steht `dc` dafür:

```bash
alias dc='docker compose -f compose.yaml -f compose.backup.yaml --env-file .env --env-file .env.local'
```

Einrichten:

1. Im Speicher einen Bucket und einen Zugang nur für diesen Bucket anlegen. WAL-G legt keinen Bucket an.
2. In der `.env` die Variablen `WALG_*` aus [.env.example](../.env.example) setzen, den geheimen Schlüssel als `WALG_S3_SECRET_ACCESS_KEY` in die `.env.local` (Original im Passwortmanager). `WALG_S3_PREFIX` nennt Bucket und Pfad, etwa `s3://backups/tutti-pg19`.
3. Starten. `--build` baut das kleine Image mit WAL-G aus `deploy/walg/`, es wird nirgends geladen:

   ```bash
   dc up -d --build
   ```

4. Prüfen: `dc logs walg-backup` zeigt die erste Vollsicherung und die Liste aus `wal-g backup-list`. Im Log der Datenbank stehen keine Fehler von `archive_command`.

WAL-G verschlüsselt hier nicht selbst. Der Speicher gehört deshalb in die eigene Hand oder verschlüsselt serverseitig, der Zugang ist nur für diesen Bucket. Schlägt das Archivieren fehl (Speicher weg, Zugang falsch), behält Postgres das WAL und versucht es weiter. Der Platz unter `TUTTI_DB_DIR` wächst dann, deshalb gehören die Logs von `db` und `walg-backup` in die Überwachung.

Ein neues Postgres-Major bekommt einen neuen `WALG_S3_PREFIX` (etwa `…/tutti-pg20`), denn die alten Vollsicherungen passen nicht zum neuen Major. Nach dem Upgrade legt `walg-backup` beim Neustart die erste Vollsicherung im neuen Pfad an. Den alten Pfad erst löschen, wenn die neue Sicherung geprüft ist.

### Wiederherstellung prüfen

Eine Sicherung, die nie zurückgespielt wurde, ist keine. Die Prüfung spielt die neueste Vollsicherung samt allem WAL in eine eigene Datenbank neben der echten ein (Volume `restore-check-data`) und zählt dort unter anderem Konten, Gruppen, Benutzer, Notensätze, Gegenstände, Personen der Kartei und Buchungen. Außerdem entschlüsselt sie jede gespeicherte Bankverbindung mit `DATA_ENCRYPTION_KEY`, ohne sie auszugeben:

```bash
dc --profile restore-check run --rm restore-check
dc --profile restore-check rm -sf restore-check-db
```

Der Exit-Code ist 0, wenn alles da ist, 1, wenn Tabellen fehlen, keine Gruppe da ist oder der Schlüssel nicht zu den Bankverbindungen passt, und 2, wenn die Datenbank nicht erreichbar war. Die Ausgabe nennt die Zahlen und das jüngste Ereignis im Protokoll, so sieht man, wie aktuell die Sicherung ist. Die eigene Datenbank schreibt nichts in den Speicher. Das Volume `restore-check-data` enthält danach eine vollständige Kopie der Datenbank, die nächste Prüfung leert es zuerst. Wer sie nicht liegen lassen will, löscht es mit `docker volume rm <projekt>_restore-check-data`. Einmal im Monat, etwa per Cron, und die Meldung bei einem Exit-Code ungleich 0 an dieselbe Stelle wie die der übrigen Sicherung.

## Zurückspielen

Der Dump kommt immer in eine **leere** Datenbank, nie über den bestehenden Stand. Auch `pg_restore --clean` löscht nur, was im Dump steht. Tabellen, die ein neueres Release angelegt hat, bleiben stehen, und heraus kommt eine Mischung aus beiden Ständen, an der das nächste Update scheitert.

1. Alle Dienste stoppen, die in die Datenbank schreiben. Die Datenbank läuft weiter:

   ```bash
   docker compose --profile scale --profile mcp stop tutti worker mcp
   ```

2. Die bisherige Datenbank umbenennen und eine leere anlegen. So bleibt der alte Stand, bis alles geprüft ist. Auf einem neuen Server startet man zuerst nur die Datenbank (`docker compose up -d db`). Sie legt eine leere Datenbank an, dieser Schritt entfällt dann. Lief die App dort schon, hat sie ihre Tabellen angelegt, und der Schritt gilt auch hier:

   ```bash
   docker compose exec -T db psql -U <POSTGRES_USER> -d postgres -c 'ALTER DATABASE "<POSTGRES_DB>" RENAME TO "<POSTGRES_DB>_alt"'
   docker compose exec -T db createdb -U <POSTGRES_USER> <POSTGRES_DB>
   ```

   Meldet der erste Befehl, dass noch andere die Datenbank benutzen, läuft noch ein Dienst oder ein Werkzeug darauf.

3. Den Dump einspielen. Mit `--single-transaction` kommt er ganz an oder gar nicht, bei einem Fehler bleibt die Datenbank leer. Das Postgres-Major muss gleich oder neuer sein als beim Sichern:

   ```bash
   docker compose exec -T db pg_restore --single-transaction -U <POSTGRES_USER> -d <POSTGRES_DB> < tutti.dump
   ```

4. In der `.env.local` muss derselbe `DATA_ENCRYPTION_KEY` stehen wie beim Sichern. Ist er inzwischen gewechselt, kommt der damalige nach `DATA_ENCRYPTION_KEY_PREVIOUS`. Nach dem Start verschlüsselt `docker compose exec tutti python -m tutti.data_crypto rekey` die Werte mit dem neuen (siehe [Secrets rotieren](betrieb.md#secrets-rotieren)).
5. Die Dateien nach `TUTTI_DATA_DIR` zurückkopieren, Besitzer `PUID:PGID`.
6. Dasselbe oder ein neueres Image verwenden als beim Sichern. Die Migrationen laufen beim Start nur vorwärts. Ein älteres Image kennt die neueren Migrationen der Sicherung nicht und bricht beim Start ab (`MIGRATE_ON_START=true`, Standard). Mit `MIGRATE_ON_START=false` startet es und meldet sich unter `/health/ready` bereit, verlässt sich aber darauf, dass die neueren Migrationen nichts entfernt haben, was es braucht. Das ist nur innerhalb von Expand/Contract garantiert, deshalb nie ein älteres Image auf eine neuere Sicherung setzen.
7. Valkey neu starten oder leeren (`docker compose exec valkey valkey-cli FLUSHDB`), denn die Versionsnummern der Rechte können zurückfallen, während noch Berechtigungen im Cache liegen.
8. Mit `MIGRATE_ON_START=false` und einem neueren Image als beim Sichern jetzt einmal migrieren: `docker compose --profile scale run --rm migrate`. Sonst bleibt `/health/ready` auf `503`.
9. Die App starten und `/health/ready` prüfen, anmelden und eine Stimme öffnen. `docker compose exec tutti sh scripts/start.sh check` zählt die wichtigsten Tabellen und prüft den Schlüssel.
10. Ist alles da, die alte Datenbank löschen: `docker compose exec -T db dropdb -U <POSTGRES_USER> <POSTGRES_DB>_alt`.

### Mit WAL-G auf einen Zeitpunkt

Mit der laufenden Sicherung lässt sich die Datenbank auf einen Zeitpunkt zurückspielen, etwa auf kurz vor einem versehentlichen Löschen. Die Dateien bleiben, wie sie sind: Stimmen, die nach dem Zeitpunkt hochgeladen wurden, haben dann keine Zeile mehr und stören nicht, gelöschte Dateien kommen aus der Sicherung der Dateien.

1. Den Stack stoppen (`dc down`).
2. Das Datenverzeichnis zur Seite schieben, nicht löschen. Es gehört dem Benutzer der Datenbank, deshalb unter Linux mit `sudo`: `sudo mv <TUTTI_DB_DIR>/<major>/docker <TUTTI_DB_DIR>/<major>/docker.alt`. `<major>` ist das Major von `POSTGRES_VERSION` (Standard 19) und muss zu `WALG_RESTORE_PG_MAJOR` passen. Mit Docker Desktop auf dem Mac gehören die Dateien dem eigenen Benutzer, dort geht `mv` ohne `sudo` (geprüft mit Docker Desktop auf Apple Silicon). Das Skript schreibt nur in ein leeres Verzeichnis, legt es neu an und übergibt es `WALG_PG_USER`.
3. In der `.env` den Zeitpunkt setzen, etwa `WALG_RESTORE_TARGET_TIME=2026-11-30 14:05:00+01`. Leer spielt alles Archivierte ein. `WALG_RESTORE_BACKUP` bleibt `LATEST`, außer der Zeitpunkt liegt vor der neuesten Vollsicherung: Dann den Namen der passenden Vollsicherung aus `wal-g backup-list` eintragen (im Log von `walg-backup`).
4. Die Vollsicherung holen:

   ```bash
   dc --profile restore run --rm walg-restore
   ```

5. Nur die Datenbank starten (`dc up -d db`). Sie spielt das WAL bis zum Zeitpunkt ein und nimmt danach wieder Schreibzugriffe an. Das Log nennt `recovery stopping before …` und `database system is ready to accept connections`. Liegt der Zeitpunkt nach dem letzten archivierten WAL, bricht Postgres mit `recovery ended before configured recovery target was reached` ab und startet immer wieder neu: dann `dc stop db`, den Zeitpunkt früher setzen oder leeren, `recovery_target_time` in `<TUTTI_DB_DIR>/<major>/docker/postgresql.auto.conf` entsprechend ändern (unter Linux mit `sudo`) und `db` wieder starten.
6. `WALG_RESTORE_TARGET_TIME` in der `.env` wieder leeren und sofort eine neue Vollsicherung anlegen, denn die Datenbank läuft jetzt auf einer neuen Zeitlinie: `dc run --rm -e WALG_BACKUP_ONCE=true walg-backup`. Dann weiter wie oben ab Schritt 7 (Valkey leeren, `dc up -d`, prüfen). Liegt der Zeitpunkt vor einem Wechsel von `DATA_ENCRYPTION_KEY`, gilt auch Schritt 4.
7. `docker.alt` erst löschen, wenn alles geprüft ist.

## Updates

### Tutti

Releases heißen `YYYY.MM.N` (siehe [Image und Releases](betrieb.md#image-und-releases)), die Image-Tags `:YYYY.MM.N`, `:v1` und `:latest`:

| Tag | Was ein Pull bringt | Für wen |
|---|---|---|
| `YYYY.MM.N` | immer dieses eine Release | wer jedes Update selbst auslöst, empfohlen für den Betrieb |
| `v1` | jedes neue Release, bis eines mit einem Bruch kommt | wer automatisch aktualisiert |
| `latest` | jedes neue Release, auch mit einem Bruch | zum Ausprobieren |

`v1` ist die Versionslinie. Ein Bruch ist eine Änderung, nach der vor oder nach dem Update jemand etwas tun muss: eine entfernte oder umbenannte Einstellung, eine Funktion, die sich anders verhält, oder eine API, die nicht mehr zu vorhandenen Programmen passt. Ein Release mit einem Bruch beginnt eine neue Linie (`v2`), und `v1` bleibt beim letzten Release davor stehen. Die Nummer der Linie sagt nichts über den Umfang eines Releases.

- **Nur die neueste Linie bekommt Updates**, auch Sicherheitsupdates. Wer auf `v1` steht, wechselt also bald, nachdem `v2` erschienen ist. Dass es so weit ist, zeigen die Releases auf GitHub: Bei jedem steht, zu welcher Linie es gehört.
- **Der Wechsel der Linie ist ein bewusstes Update:** Hinweise des Releases lesen, sichern, dann den Tag ändern. Zurück auf die alte Linie geht es wie bei jedem Update nur mit der Sicherung.
- **Auch `v1` ändert die Datenbank.** Die Migrationen laufen beim Start, deshalb gehört vor jedes automatische Update eine Sicherung.

1. Die Änderungen lesen („Was ist neu“ in der Sidebar oder das GitHub-Release), vor allem Hinweise zu Variablen und Migrationen. Tutti ist eine Beta: Updates übernehmen die Daten, Einstellungen können sich aber noch ändern.
2. Direkt vorher sichern.
3. Den Tag in der Compose ändern, `docker compose pull` und `docker compose up -d`.
4. Log und `/health/ready` prüfen, anmelden.

Releases dürfen übersprungen werden, die Migrationen laufen nacheinander. Ein Downgrade wird nicht unterstützt: Zurück geht es nur mit der Sicherung von direkt vor dem Update und dem alten Tag, und zwar in eine leere Datenbank wie unter [Zurückspielen](#zurückspielen). Bei mehreren Instanzen läuft die Migration vor dem Rollout über den Dienst `migrate`, siehe [Mehrere Instanzen](betrieb.md#mehrere-instanzen) (`MIGRATE_ON_START=false`).

### Postgres

Patches kommen mit dem nächsten Pull des Major-Tags (`POSTGRES_VERSION=19-alpine`). Der Standard ist Postgres 19, die Variante bleibt die, mit der die Datenbank angelegt wurde.

#### Major-Update, etwa von 18 auf 19

Für ein neues Major reicht ein höherer Wert in `POSTGRES_VERSION`. Beim Start führt pgautoupgrade `pg_upgrade` aus und indiziert danach alle Datenbanken neu. Das Volume liegt unter `/var/lib/postgresql`, die Daten selbst in `<TUTTI_DB_DIR>/<major>/docker`. Weil pgautoupgrade mit `--link` arbeitet und den alten Stand löscht, gibt es ohne Kopie keinen Rückweg. Das Update läuft deshalb nie unbemerkt beim Deploy, sondern einmal von Hand und pro Instanz einzeln.

1. **Vorbereiten.** Die Release-Notes der neuen Version lesen (bei übersprungenen Majors alle) und prüfen, ob etwas davon die Installation betrifft, etwa entfernte Einstellungen oder ein geändertes Verhalten. **Vor dem Einspielen des Tutti-Releases, das den Standard auf 19 hebt,** `POSTGRES_VERSION` in der `.env` auf die bisherige Version pinnen (`18-alpine` bzw. `18-debian`, je nach Variante). Sonst startet der neue Standard der Compose das Upgrade beim nächsten `docker compose up` unbemerkt. Das betrifft vor allem Installationen nach dem Schnellstart, die `POSTGRES_VERSION` nie in die `.env` eingetragen haben. Erst danach das Release einspielen, das alte Major läuft weiter. Vorher zählen, was nach dem Update gleich bleiben muss, etwa Gruppen, Noten und Mitglieder (Zahlen notieren).

2. **Dump.** `pg_dumpall` bei laufender Datenbank, die Datei bekommt Rechte nur für den Besitzer, denn sie enthält Passwort-Hashes:

   ```bash
   umask 077
   docker compose exec -T db pg_dumpall -U <POSTGRES_USER> > tutti-all.sql
   ```

   Den Dump gleich prüfen, damit er als Rückweg taugt: in eine Wegwerf-Instanz mit der neuen Version einspielen (`<variante>` ist `alpine` oder `debian`, siehe unten):

   ```bash
   docker run --rm -d --name pg-restore-test -e POSTGRES_PASSWORD=test pgautoupgrade/pgautoupgrade:19-<variante>
   until docker exec pg-restore-test pg_isready -h 127.0.0.1 -U postgres; do sleep 1; done
   docker exec -i pg-restore-test psql -U postgres < tutti-all.sql
   docker exec pg-restore-test psql -U postgres -d <POSTGRES_DB> -c "SELECT count(*) FROM alembic_version"
   docker rm -fv pg-restore-test
   ```

   Fehler wegen Rollen, die der Dump anlegen will und die es schon gibt (`postgres`), sind erwartbar. `rm -fv` entfernt auch das anonyme Volume, in dem die Passwort-Hashes liegen.

3. **Kopie.** Den Stack stoppen (`docker compose down`) und `TUTTI_DB_DIR` mit `cp -a` kopieren, etwa nach `<TUTTI_DB_DIR>.bak-18`. Die Kopie bleibt unverändert liegen.

4. **Upgrade von Hand.** Einmal mit dem neuen Tag und `PGAUTO_ONESHOT=yes` starten. Der Container führt `pg_upgrade` und die Neuindizierung aus und beendet sich danach. `<POSTGRES_USER>` ist derselbe Wert wie im Stack, `<variante>` die Variante der Datenbank (siehe unten). Das Volume braucht einen absoluten Pfad: Steht in der `.env` ein relativer Wert, ihn aus dem Ordner der Compose mit `realpath` auflösen. Ein Passwort braucht der Lauf nicht, der Entrypoint liest es bei vorhandenem Cluster nicht.

   ```bash
   docker run --rm \
     -e PGAUTO_ONESHOT=yes \
     -e POSTGRES_USER=<POSTGRES_USER> \
     -v "$(realpath <TUTTI_DB_DIR>):/var/lib/postgresql" \
     pgautoupgrade/pgautoupgrade:19-<variante>
   ```

   Der Stack ist während des Laufs gestoppt, die Dauer hängt von der Größe der Datenbank ab.

5. **Starten.** `POSTGRES_VERSION=19-<variante>` in der `.env` setzen (oder den Standard nutzen) und `docker compose up -d`. Mit der laufenden Sicherung vorher auch `WALG_S3_PREFIX` auf einen neuen Pfad setzen (siehe [Laufende Sicherung mit WAL-G](#laufende-sicherung-mit-wal-g)).

6. **Prüfen.**
   - Alle Dienste laufen, `/health/ready` antwortet, die Anmeldung geht, das Log der Dienste `db` und `tutti` hat keine Fehler.
   - `docker compose exec tutti alembic current` zeigt `(head)`.
   - Die Zahlen aus Schritt 1 stimmen.
   - Die Collation-Version jeder Datenbank passt zur Bibliothek:

     ```bash
     docker compose exec -T db psql -U <POSTGRES_USER> -d postgres -c \
       "SELECT datname, datcollversion, pg_database_collation_actual_version(oid) AS actual FROM pg_database"
     ```

     Weichen `datcollversion` und `actual` ab, nach der Neuindizierung (sie ist mit dem Upgrade schon gelaufen) für die betroffene Datenbank `ALTER DATABASE <db> REFRESH COLLATION VERSION;` ausführen.

7. **Aufräumen.** Die Kopie des alten Datenverzeichnisses erst nach einigen Tagen löschen, den Dump nach der nächsten regulären Sicherung.

**Rückweg.** Der Stack wird gestoppt, `TUTTI_DB_DIR` durch die Kopie aus Schritt 3 ersetzt (das neue Verzeichnis vorher wegsichern, nicht löschen), `POSTGRES_VERSION` wieder auf die alte Version (`18-<variante>`) gesetzt und der Stack gestartet. Daten, die nach dem Upgrade geschrieben wurden, fehlen dann. Sie lassen sich nur aus einer Sicherung nach dem Upgrade holen.

Die Variante (`-debian` oder `-alpine`) bleibt die, mit der die Datenbank angelegt wurde. Alpine nutzt musl statt glibc und sortiert Text anders, nach einem Wechsel stimmen die Text-Indizes nicht mehr.

**Werkzeuge.** Dump und Wiederherstellung laufen mit den Programmen im Dienst `db` und passen so immer zur Version des Servers. Wer `pg_dump` auf einem anderen Rechner oder in einem Sicherungs-Container ausführt, braucht dieselbe oder eine neuere Version als der Server: Ein `pg_dump` 18 kann einen Server 19 nicht sichern.

### Valkey

Patches kommen mit dem Pull des Tags (`VALKEY_VERSION=9-alpine`). Es gibt nichts zu migrieren und nichts zu sichern.

### Anmeldedienst

Nach der Anleitung des Anbieters aktualisieren, vorher seine Datenbank sichern. Danach die Anmeldung im Browser und in der App prüfen.

### Reverse-Proxy, Host und Docker

Regelmäßig aktualisieren. Nach einem Update von Docker prüfen, dass alle Dienste wieder laufen.

## Zeitplan

| Wann | Was |
|---|---|
| täglich | Sicherung (automatisch) |
| wöchentlich | Meldungen der Sicherung ansehen |
| monatlich | nach Updates sehen, Sicherheitsupdates sofort |
| vor jedem Update | frische Sicherung |
| monatlich, mit WAL-G | Wiederherstellung prüfen (`restore-check`) |
| vierteljährlich | Probe-Zurückspielen |
