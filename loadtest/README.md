# Lasttest

Der Lasttest prüft, wie Tutti mit vielen Gruppen und mehreren Instanzen umgeht. Er startet einen
eigenen Stack mit erfundenen Daten und misst ihn mit Locust. Er läuft nur
lokal auf einem Rechner mit Docker, auf amd64 (Linux) wie auf arm64 (Mac mit Apple-Chip). Er läuft
weder in der CI noch gegen eine echte Installation.

## Aufbau

`run.sh` startet mit `compose.yaml` und dem Overlay `loadtest/compose.yaml` das Projekt
`tutti-loadtest`:

| Dienst | Aufgabe |
|---|---|
| `db`, `valkey` | Datenbank und Cache wie im Betrieb, die Datenbank in einem eigenen Volume |
| `migrate` | bringt das Schema einmal auf Stand, die Instanzen migrieren nicht selbst |
| `tutti` | die App, mit `--scale` als 1, 2, 4 … Instanzen |
| `worker` | verarbeitet die Importe der Notenwarte |
| `lb` | Caddy als Load-Balancer, verteilt reihum auf alle Instanzen (`Caddyfile`) |
| `dex` | Anmeldeanbieter mit allen Testbenutzern |
| `seed` | erzeugt die Konfiguration von Dex und füllt die Datenbank (`python -m tutti.loadtest.*`) |
| `locust-master`, `locust-worker` | erzeugen die Last nach `locustfile.py` |

Nach außen ist kein Port offen. Alles läuft im Netz des Projekts, auch Locust.

## Daten

Der Seed legt standardmäßig 300 Gruppen an, jede mit eigenem Konto und allen Modulen:

| Was | je Gruppe | insgesamt |
|---|---|---|
| Mitglieder, jedes mit einem Instrument | 40 | 12.000 Benutzer |
| Notensätze mit eigenem Stück | 100 | 30.000 |
| Stimmen (PDF, 8 je Notensatz) | 800 | 240.000 |
| Setlists mit je 12 Stücken | 5 | 1.500 |
| Gegenstände im Inventar aus allen Bereichen | 150 | 45.000 |
| Ältere Einträge im Änderungsprotokoll über drei Jahre (#1458) | 3.000 | 900.000 |
| Gruppe des Fördervereins mit eigenen Büchern (`lastfoerderverein-…`), ein Viertel der Buchungen | 1 | 300 |

Mitglied 0 jeder Gruppe ist Notenwart und Besitzer des Kontos, Mitglied 1 Inventarwart. Etwa ein
Viertel der Instrumente und Bekleidungsteile ist an Mitglieder ausgegeben. Alle Namen und Titel sind
erfunden, die PDFs sind kleine synthetische Dateien mit dem Instrument als Text in der Kopfzeile.
Die Mengen ändern `--groups`, `--members`, `--score-sets`, `--parts`, `--items` und `--bookings` (Buchungen je Gruppe, sonst 800). `SeedSize.changes` bestimmt die älteren Einträge im Änderungsprotokoll. Für die Suche im Ausschuss (#600) gibt es `--meetings` und `--meeting-interval-days`: `--meetings 200 --meeting-interval-days 18` sind rund 20 Sitzungen im Jahr über zehn Jahre.

Die Testbenutzer heißen `musiker-00000@loadtest.invalid` bis `musiker-11999@loadtest.invalid` und
haben alle dasselbe Passwort. Der Seed weigert sich, wenn die Datenbank eine Gruppe enthält, die
weder mit `lastgruppe-` noch mit `lastfoerderverein-` beginnt.

## Szenarien

| Szenario | Benutzer in Locust | Was sie tun |
|---|---|---|
| `mixed` | `Musician` (10), `AppClient` (3), `Editor` (1), `InventoryKeeper` (1), `CommitteeMember` (1) | Anmeldung über das Formular von Dex, Notenliste, Suche, Detailseite, Stimmen mit `Range` laden, Setlists, „Meine Mappe“ als PDF; die App mit Token, `/api/v1/me`, Abgleich mit Cursor und Downloads; Notenwarte laden PDFs in den Import und öffnen als Vorstand ab und zu die Statistik mit den Diagrammen und das Änderungsprotokoll der Gruppe, auch gefiltert und über die API; Inventarwarte öffnen Startseite, Listen mit Suche, Gegenstände und Wartung, „Nach Person“ mit der Seite eines Mitglieds oder eines Empfängers ohne Konto, dessen Gesamtschein und den eigenen Gesamtschein (Web und API) und gleichen das Inventar für den Scanner ab; Ausschussmitglieder öffnen die Startseite des Ausschusses, Kartei, Ehrungen und Qualifikationen und gleichen beides ab |
| `login` | `LoginStorm` | meldet sich immer wieder an, etwa 60 Anmeldungen pro Minute und Benutzer (Login unter Last) |

Die Zahlen in Klammern sind die Gewichte, also das Verhältnis der Benutzerarten. Für 300
Anmeldungen pro Minute reicht `--scenario login --users 5`. Den Abstand zwischen zwei Anmeldungen
eines Benutzers in Sekunden ändert `LOADTEST_LOGIN_PACING=0.5 sh loadtest/run.sh …`, mehr CPUs für
die Datenbank (Standard 2) `DB_CPUS=4 sh loadtest/run.sh …`.

Scheitert die Anmeldung eines Locust-Benutzers, zählen seine Seitenaufrufe als Fehler und nicht als
schnelle Antworten der Anmeldeseite.

## Starten

```sh
# Standard: 300 Gruppen, Runden mit 1, 2 und 4 Instanzen, je 10 Minuten mit 300 Benutzern
sh loadtest/run.sh

# Klein zum Ausprobieren
sh loadtest/run.sh --groups 10 --instances 1,2 --users 50 --duration 2m

# Login-Spitze
sh loadtest/run.sh --scenario login --users 5 --instances 1,2

# Das Image der anderen Architektur testen (emuliert, deutlich langsamer; unter Linux nur mit binfmt/QEMU)
sh loadtest/run.sh --platform linux/amd64

# Ein veröffentlichtes Image statt eines lokalen Builds
sh loadtest/run.sh --image <registry>/<image>:<tag> --platform linux/arm64
```

`sh loadtest/run.sh --help` zeigt alle Optionen. Ohne `--image` baut das Skript das Image aus dem
Checkout für die eigene Architektur (`tutti:loadtest`). Seed und Dex laufen einmal, danach folgt
für jede Zahl in `--instances` eine Runde. Am Ende räumt das Skript den Stack samt Volumes ab,
`--keep` lässt ihn stehen. Danach entfernt `sh loadtest/run.sh --clean` ihn, spätestens der nächste
Lauf räumt ihn ebenfalls ab, auch nach einem Abbruch. `--platform` gilt für Build, Pull und Start
der Container.

Der Seed braucht etwa 4 Sekunden je Gruppe, mit 300 Gruppen also rund 20 Minuten, und etwa 1 bis
2 GB Platz im Docker-Volume. Zum Ausprobieren reichen 10 Gruppen. Docker sollte mindestens 8 GB
Arbeitsspeicher und 6 CPUs haben: Jede Instanz darf 2 CPUs und 1 GB nutzen (Grenzen aus
`compose.yaml`), dazu kommen Datenbank, Dex und Locust. Der Seed verlangt mindestens 2 Mitglieder
je Gruppe, weil Notenwart und Inventarwart eigene Benutzer in Locust sind.

## Ergebnisse

Jeder Lauf schreibt nach `loadtest/out/<zeitpunkt>-<szenario>/` (von Git ausgeschlossen):

| Datei | Inhalt |
|---|---|
| `summary.md` | Anfragen pro Sekunde, Median, p95, p99 und Fehlerquote je Runde, die Aufrufe beim Anmeldeanbieter je Runde und Instanz (`tutti_idp_calls_total`, Differenz zur vorigen Runde, weil eine Instanz in die nächste Runde weiterläuft) und die langsamsten Anfragen (`report.py`) |
| `n<instanzen>_stats.csv`, `n<instanzen>.html` | Statistiken und Bericht von Locust |
| `n<instanzen>-metrics-<i>.txt` | `/metrics` jeder Instanz am Ende der Runde |
| `n<instanzen>-docker-stats.tsv` | CPU und Speicher jedes Containers am Ende der Runde |
| `n<instanzen>-locust.log` | Ausgabe von Locust |
| `data.json`, `dex.json`, `.env`, `secrets.env` | Daten des Seeds, Konfiguration von Dex und die Zugangsdaten dieses Laufs |

Die Zugangsdaten entstehen bei jedem Lauf neu und gelten nur für den Stack dieses Laufs. Der
Ordner kann danach gelöscht werden.

Die Messlatte steht in `docs/architektur/skalierung.md`: Die Notenübersicht antwortet im 95.
Perzentil unter 500 ms. Downloads messen hier den Weg durch App und Speicher, nicht die Bandbreite,
dafür sind die Test-PDFs zu klein.

## Suche im Ausschuss unter vielen Gruppen (#793)

Gemessen mit dem Seed allein (ohne Locust), 100 Gruppen mit je 200 Sitzungen (`--meetings 200
--meeting-interval-days 18`, 202.000 Punkte, 80.000 Beschlüsse), Postgres 19 auf demselben Rechner,
Aufruf von `search()` mit allen Rechten für die erste Gruppe, Median von 7 Aufrufen nach
`VACUUM ANALYZE`. Die Texte des Seeds sind in allen Gruppen gleich, jeder Begriff kommt also in
allen 100 Gruppen vor. Mit `--groups 300` (alle Gruppen) dauert der Seed rund anderthalb Stunden, deshalb 100.

Die GIN-Indizes der Suche (Migration `0100`, `0104`) hatten keine `group_id`: Ein Begriff, den die
Gruppe nur selten hat, lieferte aus dem Index die Zeilen aller Gruppen (Beispiel „Dachsanierung“:
10.100 Zeilen im Volltext- und im Trigramm-Index für 302 Treffer der Gruppe), erst danach filterte
Postgres. Migration `0111` ersetzt sie durch `(group_id, <Ausdruck>)` (Erweiterung `btree_gin`).

| Suchbegriff | Treffer | vorher | nachher |
|---|---|---|---|
| „Dachsanierung“ (Thema in 15 % der Punkte) | 302 | 28 ms | 18 ms |
| „Dachsanirung“ (Tippfehler, Trigramme) | 302 | 24,5 ms | 21 ms |
| „Uniform“ | 204 | 16 ms | 13,5 ms |
| „121“ (selten, 15 Treffer) | 15 | 8 ms | 7 ms |
| „Beschluss“ (in fast jedem Punkt der Gruppe) | 2.780 | 92 ms | 92 ms |
| „Kassier“ (ebenso) | 1.980 | 122 ms | 117 ms |

Das ist ein Gewinn für Begriffe, die in der Gruppe selten, auf der Instanz aber häufig sind, und er
wächst mit der Zahl der Gruppen (der Index liefert nur noch die Zeilen der eigenen Gruppe). Ein Begriff
in fast jedem Punkt der Gruppe bleibt gleich teuer: Dort wählt Postgres schon vorher den Index auf
`group_id` und rechnet dann Rang, `count() over ()` und Auszüge für alle rund 2.000 Treffer der Gruppe;
die Zeit hängt an der Zahl der Treffer der Gruppe, nicht an der Zahl der Gruppen. Plan vorher
(„Dachsanierung“, gekürzt): `Bitmap Index Scan on ix_committee_items_search_vector … rows=10100`
und `… search_trigrams … rows=10100`, danach `Recheck Cond` mit `group_id`; nachher liefern beide
Scans nur die Zeilen der Gruppe.

## Grenzen

- Ratenbegrenzung und der nächtliche Abgleich sind abgeschaltet. Tausende Benutzer kommen von
  wenigen Adressen, die Grenzen würden sich sonst selbst messen.
- Alle Instanzen und die Datenbank teilen sich einen Rechner. Ergebnisse zeigen, ob mehr
  Instanzen helfen und wo es eng wird, keine Werte für einen bestimmten Server.
- Die Gewichte der Szenarien sind Annahmen, keine gemessene Nutzung.
