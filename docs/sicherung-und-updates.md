# Sicherung und Updates

Wie eine Installation gesichert, zurückgespielt und aktualisiert wird. Die Namen von Diensten und Variablen stammen aus der [compose.yaml](../compose.yaml) und der [Konfiguration](konfiguration.md), der Stack selbst steht unter [Betrieb mit Docker](betrieb.md).

## Was gesichert wird

| Bestandteil | Wo | Wie |
|---|---|---|
| Datenbank | Dienst `db`, Volume `TUTTI_DB_DIR` | `pg_dump -Fc` bei laufender Datenbank, nie das Verzeichnis kopieren |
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

**Secrets.** Das Original jedes Secrets liegt im Passwortmanager (siehe [Secrets rotieren](betrieb.md#secrets-rotieren)). Geht `SECRET_KEY` verloren, gehen keine Daten verloren, alle melden sich neu an. `POSTGRES_PASSWORD` steckt nicht im Dump: Nach dem Zurückspielen in eine neue Datenbank setzt man es neu.

**Anmeldedienst.** Tutti erkennt Benutzer nur an ihrer Kennung beim Anbieter (`sub`, bei Entra `oid`). Ein selbst betriebener Anbieter (etwa PocketID, Authentik oder Authelia) gehört mit seiner Datenbank in dieselbe Sicherung. Wird er neu aufgesetzt, bekommen alle neue Kennungen, und Tutti hält sie für neue Benutzer ohne Gruppen. Bei Entra liegen die Konten bei Microsoft, dort genügen Client-ID und Secret.

**Nicht nötig:** Valkey (nur Cache), die Zertifikate des Reverse-Proxys (entstehen neu) und alle Caches.

Der Kontoexport (ZIP auf der Kontoseite) hilft bei einem Umzug von Gruppen, ist aber keine Sicherung.

## Ablauf und Aufbewahrung

Die Empfehlung:

- **Täglich nachts:** erst der Dump, dann die Dateien. Dateien, die zwischen beiden entstehen, haben keine Zeile in der Datenbank und stören nicht. Wer es ganz konsistent will, stoppt dafür kurz die Dienste `tutti` und `worker`, die Datenbank läuft weiter.
- **Eine Kopie außer Haus** mit einem Werkzeug, das versioniert, verschlüsselt und nur Änderungen überträgt, etwa restic oder Borg (3-2-1: drei Kopien, zwei Medien, eine an einem anderen Ort). Verschlüsselt, weil Namen, Ausgaben, Rechnungen und Profilbilder darin stehen.
- **Aufbewahrung** zum Beispiel 7 tägliche, 4 wöchentliche und 12 monatliche Stände.

Ein Beispiel mit restic. Das Passwort des Repositorys liegt in einer Datei mit Rechten nur für den Besitzer oder kommt aus dem Passwortmanager, nie ins Skript:

```sh
#!/bin/sh
# Nightly backup of Tutti: database dump first, then the files.
set -eu
umask 077

cd <compose-verzeichnis>
export RESTIC_REPOSITORY=<ziel>
export RESTIC_PASSWORD_FILE=<passwortdatei>

dump=<arbeitsverzeichnis>/tutti.dump
docker compose exec -T db pg_dump -U <POSTGRES_USER> -Fc <POSTGRES_DB> > "$dump"

restic backup "$dump" <TUTTI_DATA_DIR> compose.yaml .env \
  --exclude '<TUTTI_DATA_DIR>/*/cache' \
  --exclude '<TUTTI_DATA_DIR>/.staging' \
  --exclude '<TUTTI_DATA_DIR>/.s3-cache'
restic forget --keep-daily 7 --keep-weekly 4 --keep-monthly 12 --prune
```

Mit `STORAGE_BACKEND=s3` entfällt `<TUTTI_DATA_DIR>`, der Bucket wird mit einem eigenen Werkzeug (etwa `rclone`) an einen anderen Ort kopiert, ohne die Schlüssel unter `<gruppe>/cache/` (etwa `rclone copy --exclude '*/cache/**'`).

Prüfen:

- Das Werkzeug meldet Fehler per Mail oder Benachrichtigung, ein stiller Fehlschlag fällt sonst erst im Ernstfall auf.
- Mindestens einmal im Quartal ein Probe-Zurückspielen in eine getrennte Installation mit eigener Datenbank, eigenem Datenverzeichnis und eigener Adresse, nie über die echten Daten.

## Zurückspielen

1. Dienste `tutti` und `worker` stoppen, die Datenbank läuft.
2. Eine leere Datenbank anlegen oder den Dump über den bestehenden Stand einspielen. Das Postgres-Major muss gleich oder neuer sein als beim Sichern:

   ```bash
   docker compose exec -T db pg_restore --clean --if-exists -U <POSTGRES_USER> -d <POSTGRES_DB> < tutti.dump
   ```

3. Die Dateien nach `TUTTI_DATA_DIR` zurückkopieren, Besitzer `PUID:PGID`.
4. Dasselbe oder ein neueres Image verwenden als beim Sichern. Die Migrationen laufen beim Start nur vorwärts. Ein älteres Image kennt die neueren Migrationen der Sicherung nicht und bricht beim Start ab (`MIGRATE_ON_START=true`, Standard). Mit `MIGRATE_ON_START=false` startet es und meldet sich unter `/health/ready` bereit, verlässt sich aber darauf, dass die neueren Migrationen nichts entfernt haben, was es braucht. Das ist nur innerhalb von Expand/Contract garantiert, deshalb nie ein älteres Image auf eine neuere Sicherung setzen.
5. Valkey neu starten oder leeren (`docker compose exec valkey valkey-cli FLUSHDB`), denn die Versionsnummern der Rechte können zurückfallen, während noch Berechtigungen im Cache liegen.
6. Die App starten und `/health/ready` prüfen, anmelden und eine Stimme öffnen.

## Updates

### Tutti

Releases heißen `YYYY.MM.N` (siehe [Image und Releases](betrieb.md#image-und-releases)), die Image-Tags `:YYYY.MM.N` und `:latest`. Für den Betrieb empfiehlt sich der feste Release-Tag, der bewusst angehoben wird. `latest` bringt jedes Release mit dem nächsten Pull ungeprüft.

1. Die Änderungen lesen („Was ist neu“ in der Sidebar oder das GitHub-Release), vor allem Hinweise zu Variablen und Migrationen. Tutti ist noch Alpha.
2. Direkt vorher sichern.
3. Den Tag in der Compose ändern, `docker compose pull` und `docker compose up -d`.
4. Log und `/health/ready` prüfen, anmelden.

Releases dürfen übersprungen werden, die Migrationen laufen nacheinander. Ein Downgrade wird nicht unterstützt: Zurück geht es nur mit der Sicherung von direkt vor dem Update und dem alten Tag. Bei mehreren Instanzen läuft die Migration vor dem Rollout über den Dienst `migrate`, siehe [Mehrere Instanzen](betrieb.md#mehrere-instanzen) (`MIGRATE_ON_START=false`).

### Postgres

Patches kommen mit dem nächsten Pull des Major-Tags (`POSTGRES_VERSION=18-alpine`).

Für ein neues Major reicht ein höherer Wert in `POSTGRES_VERSION`, etwa `19-alpine`. Beim nächsten Start führt pgautoupgrade `pg_upgrade` aus und indiziert danach alle Datenbanken neu. Das Volume liegt unter `/var/lib/postgresql`, die Daten selbst in `<TUTTI_DB_DIR>/<major>/docker`. Weil pgautoupgrade mit `--link` arbeitet und den alten Stand löscht, gibt es ohne Kopie keinen Rückweg:

1. `pg_dumpall` bei laufender Datenbank (`umask 077`, die Datei enthält Passwort-Hashes):

   ```bash
   umask 077
   docker compose exec -T db pg_dumpall -U <POSTGRES_USER> > tutti-all.sql
   ```

2. Den Stack stoppen und `TUTTI_DB_DIR` mit `cp -a` kopieren.
3. `POSTGRES_VERSION` erhöhen und starten. Dabei läuft das Upgrade.
4. Prüfen: Dienste laufen, `/health/ready`, anmelden.
5. Die Kopie erst nach einigen Tagen löschen.

Die Variante (`-debian` oder `-alpine`) bleibt die, mit der die Datenbank angelegt wurde. Alpine nutzt musl statt glibc und sortiert Text anders, nach einem Wechsel stimmen die Text-Indizes nicht mehr.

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
| vierteljährlich | Probe-Zurückspielen |
