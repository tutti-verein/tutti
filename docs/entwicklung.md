# Entwicklung

Voraussetzungen: [uv](https://docs.astral.sh/uv/) und Docker.

```bash
cp .env.example .env
make dev
```

`make dev` startet Postgres und Dex in Docker, führt die Migrationen aus und startet die App auf <http://localhost:8000> (ist der Port belegt, nimmt es den nächsten freien bis 8019 und nennt ihn beim Start, siehe [Mehrere Umgebungen](#mehrere-umgebungen-je-worktree)). Dex ersetzt lokal PocketID, die Testnutzer und ihre Gruppen stehen in [dev/dex.yaml](../dev/dex.yaml). `admin@tutti.test` ist App-Admin und nach `make seed` in allen Demo-Gruppen Mitglied (Beispielstadt, Musterhausen und die englische Exampleton Community Band), `editor@tutti.test` ist Notenwart in der Stadtkapelle Beispielstadt.

| Befehl | Zweck |
|---|---|
| `make seed` | Demo-Daten anlegen (nur für Entwicklung und Demo): zwei erfundene Gruppen (dazu der Förderverein der Stadtkapelle mit eigener Buchhaltung) mit Mitgliedern und Instrumenten, Notensätzen mit Besetzung und synthetischen Stimmen, Setlists, Ausleihen, Kaufdaten mit Beleg, Inventar mit Fotos, Wartung, Inventur, Uniformsatz, Vereinskleidung und Freigabe, einem Import zur Prüfung und acht Wochen Statistik |
| `make test` | Tests gegen eine eigene Test-Datenbank (`uv run pytest -n <cpus>` parallel) |
| `make lint` | `uv.lock` aktuell, ruff, shellcheck (falls installiert) und Lizenzprüfung aller Abhängigkeiten |
| `make format` | Code formatieren |
| `sh scripts/verify.sh` | Vollständige Prüfung: Dienste starten, `make lint`, ganze Suite parallel |
| `sh scripts/verify.sh --quick` | Schnelle Prüfung: ruff auf den geänderten Python-Dateien und nur die dazugehörigen Tests; bei Änderungen an Test-Helfern, Modellen, Konfiguration oder Abhängigkeiten zusätzlich ein kleiner fester Rauchtest (`tests/test_app.py`, bei einem Modell auch die Tests seines Moduls), nie die ganze Suite (`--list` zeigt nur die Auswahl). Dienste startet das Skript nur ohne `TEST_DATABASE_URL` und mit Docker, die Worker-Zahl setzt `VERIFY_WORKERS` (Standard: bis 8, im Container höchstens 2) |
| `make api-schema` | OpenAPI-Schema der API neu erzeugen |
| `make api-freeze` | Vor einem Release: das Schema als veröffentlichten Stand übernehmen (`docs/api/openapi-v1-released.json`). Bricht eine Änderung installierte Apps, nennt der Befehl sie und schreibt nichts. Vorläufige Routen (`PRELIMINARY` in `src/tutti/api/contract.py`) bleiben draußen |
| `make down` / `make clean` | Postgres dieser Umgebung stoppen, Daten bleiben / dazu die Daten unter `.data/<umgebung>/` löschen (Dex läuft weiter) |

Die Tests legen ihre Datenbank aus `template0` an. Sie laufen deshalb auch auf einem alten lokalen Datenverzeichnis, das noch mit dem Debian-Image angelegt wurde und jetzt im Alpine-Image läuft. Die Dev-Datenbank selbst sortiert Text danach unter Umständen anders, `ALTER DATABASE … REFRESH COLLATION VERSION` beseitigt die Warnung. Ein frisches Datenverzeichnis mit `make seed` ist der sichere Weg.

Das Image lässt sich auch lokal bauen und starten, auf ARM64 wie auf x86. Dex ist im Container nicht unter `localhost` erreichbar, ein Login funktioniert dort also nicht:

```bash
docker compose -f compose.yaml -f compose.dev.yaml up -d --build --wait tutti
```

Danach antwortet die App auf <http://127.0.0.1:8001/health>.

Entwickelt wird in einem privaten Repository nach Git Flow (`feature/*` von `develop`, Squash-PR, ein Merge nach `main` ist ein Release). Auf GitHub erscheinen nur `main` und die Releases, jedes als ein Commit.

Die Release-Notes gruppiert `scripts/release_notes.sh` nach den Labels des Pull Requests (ersatzweise des verknüpften Issues): `Compat/Breaking`, `Kind/Security`, `Kind/Feature`, `Kind/Enhancement`, `Kind/Bug`, `Kind/Documentation`, `Kind/Testing`. Ohne Label landet eine Änderung unter „Other“. Setze deshalb `Kind/*` und bei nicht rückwärtskompatiblen Änderungen `Compat/Breaking`; bei Letzterem nennen die Release-Notes des privaten Repositorys zusätzlich den ersten Absatz der PR-Beschreibung (unter „Warum“), auf GitHub steht nur der Titel.

Jedes Release trägt neben `YYYY.MM.N` den Image-Tag seiner Versionslinie (`v1`, siehe [Updates](sicherung-und-updates.md#updates)). Enthält das nächste Release eine Änderung mit `Compat/Breaking` (am Pull Request oder an einem Issue, das er mit `Fixes` oder `Refs` nennt), beginnt es eine neue Linie: `RELEASE_LINE` in `src/tutti/build_info.py` um eins erhöhen, einmal je Release. [scripts/release_line.py](../scripts/release_line.py) prüft das vor jedem Release.

Echte Noten gehören nicht in dieses Repository, sie sind urheberrechtlich geschützt. Tests arbeiten mit synthetischen PDFs, Beispiele mit erfundenen Vereinen. Neue Abhängigkeiten müssen AGPL-kompatibel sein, `make lint` prüft das gegen [scripts/lint.sh](../scripts/lint.sh).

## Mehrere Umgebungen je Worktree

Jeder Worktree ist eine eigene Umgebung (#768), so stören sich parallele Läufe nicht (mehrere Agents, `make dev`, `make test` und `make screenshots` gleichzeitig). Den Namen liefert `TUTTI_ENV`, sonst der Ordnername des Worktrees (`sh scripts/dev-env.sh name` zeigt ihn). `make dev`, `seed`, `migrate`, `test` und `screenshots` rufen dafür `scripts/dev-env.sh run` auf, das fehlende Teile startet und die Werte setzt:

- **Postgres je Umgebung:** eigenes Compose-Projekt `tutti-<umgebung>` mit eigenem Netz, eigene Daten unter `.data/<umgebung>/pgdata` (Uploads unter `.data/<umgebung>/pdfs`). Der Host-Port wird von Docker frei vergeben (`127.0.0.1::5432`) und mit `docker compose port db 5432` gelesen, `DATABASE_URL` zeigt darauf. Das Netz ist ein eigenes Bridge-Netz und nicht `internal`, weil ein veröffentlichter Port an einem internen Netz nicht vom Host erreichbar wäre; erreichbar ist der Port nur über 127.0.0.1.
- **Test-Datenbank mit dem Namen der Umgebung:** `TEST_DATABASE_URL` endet auf `<POSTGRES_DB>_test_<umgebung>` (die xdist-Worker hängen `_gw0` … an), zwei Läufe gegen denselben Postgres löschen sich nicht.
- **App je Umgebung:** der erste freie Port von 8000 bis 8019 (`APP_PORT`, `BASE_URL`), er bleibt in `.data/<umgebung>/app-port` stehen.
- **Dex geteilt:** ein Stack `tutti-dex` (`compose.dex.yaml`, Port 5556), von der ersten Umgebung gestartet und von allen genutzt. `dev/dex.yaml` führt für jeden App-Port von 8000 bis 8019 eine Callback-URL auf, ein Login geht in jeder Umgebung. `make dex` startet ihn allein, `sh scripts/dev-env.sh dex-down` beendet ihn für alle. Ein laufender Dex wird nie neu erzeugt (er hält Sitzungen im Speicher); nach einer Änderung an `dev/dex.yaml` oder wenn der Worktree gelöscht wurde, der ihn gestartet hat, hilft `dex-down` und ein neuer Start.
- **Aufräumen:** `make down` stoppt nur den Postgres dieser Umgebung, `make clean` löscht zusätzlich ihre Daten. Die Werte der Umgebung stehen in `.data/<umgebung>/env` und gehen einer `.env` vor.

**Mehrere Umgebungen im selben Browser:** Cookies gelten je Host und nicht je Port, alle Umgebungen laufen auf `localhost`. Ein Login in einer zweiten Umgebung ersetzt die Sitzung der ersten. Wer in zwei Umgebungen gleichzeitig angemeldet sein will, nimmt je Umgebung ein eigenes Browser-Profil oder ein privates Fenster.

**Umstieg von der alten Einrichtung:** Ein noch laufender alter Stack (Projekt `tutti`, Port 5433, Dex auf 5556) hält Ports belegt: vorher `docker compose -f compose.yaml -f compose.dev.yaml down`. Die alten Daten unter `.data/pgdata` nutzt keine Umgebung mehr (ein frisches `make seed` legt sie neu an, oder das Verzeichnis nach `.data/<umgebung>/pgdata` verschieben). Auf Port 5433 lauscht nichts mehr: `uv run pytest` ohne `make test` braucht `TEST_DATABASE_URL`, etwa aus `.data/<umgebung>/env`.

`sh scripts/verify.sh` startet die Umgebung des Worktrees ebenfalls (nur ohne gesetzte `TEST_DATABASE_URL`). Die CI bleibt unverändert, sie hat ihren eigenen Postgres.

## Trefferquote der Stimmenerkennung messen

Mit echten Archiv-PDFs (Textebene und Scan) misst `scripts/measure_import.py`, wie gut die Stimmenerkennung trifft:

```sh
uv run python scripts/measure_import.py /pfad/zu/den/pdfs /pfad/zu/soll.csv
```

Die Soll-Tabelle ist eine CSV mit Semikolon und den Spalten `datei;seiten;instrument;nummer`, eine Zeile je erwarteter Stimme (`seiten` wie `1-3` oder `1,2,5`, leer heißt alle Seiten, `instrument` als Name oder Synonym, `nummer` leer ohne Nummer). Das Skript braucht die Datenbank und für Scans Tesseract. Es gibt die Trefferquote je Stimme und je Dateityp aus und trennt sichere von unsicheren Ergebnissen: Ein falsches, aber als unsicher gemeldetes Ergebnis fängt die Prüfmaske ab, ein falsches, das sicher aussah, muss nachgebessert werden. **PDFs und Tabelle gehören nie ins Repo.**

## Übersetzen

Tutti läuft auf Deutsch und Englisch (#559). Deutsch ist die Ausgangssprache: Texte stehen deutsch im Code und in den Templates und sind die Schlüssel (msgid) von gettext. Die englischen Texte liegen in `src/tutti/locale/en/<bereich>.po`, eine Datei je Bereich (`core`, `admin`, `noten`, `inventar`, `organisation` …), damit gleichzeitige Änderungen nicht dieselbe Datei treffen. `tutti.i18n` liest beim Start alle Dateien einer Sprache, einen Build-Schritt gibt es nicht. Welche Sprache eine Anfrage bekommt, entscheiden in dieser Reihenfolge die Wahl im Benutzermenü (Cookie), der Browser (`Accept-Language`) und `DEFAULT_LANGUAGE`.

Texte markieren:

- Templates: `{{ _("Speichern") }}`, mit Werten `{{ _("%(count)s Stimmen", count=n) }}`, Mehrzahl mit `{{ ngettext("%(num)s Stimme", "%(num)s Stimmen", n) }}`, längere Absätze mit `{% trans name=x %}…{{ name }}…{% endtrans %}`. Ein Prozentzeichen im Text steht als `%%`, weil Jinja jede Übersetzung mit `%` formatiert.
- Python: `from tutti.i18n import _, ngettext` und `_("Text {name}").format(name=…)` zur Laufzeit, also in Funktionen, Routen und beim Auslösen von Fehlern. f-Strings lassen sich nicht übersetzen. Texte, die beim Import entstehen (Beschriftungen in Konstanten, Modulbeschreibungen), bekommen `_l("…")` (wird beim Anzeigen übersetzt) oder `N_("…")` und an der Stelle der Anzeige `_()`. Ein `_l`-Wert ist kein `str`: Als Schlüssel, zum Vergleichen, Sortieren, Speichern oder in JSON und Pydantic vorher `str()` nehmen.
- Nicht übersetzt werden: gespeicherte Werte (Datenbank, Protokoll, Aufzählungswerte), Log-Meldungen, Spaltennamen von Import und Export (CSV, Excel, JSON), Namen, die Nutzer selbst vergeben, und Texte, die nur Entwickler sehen.
- Gespeichert werden Schlüssel und Rohwerte, keine Anzeigetexte (#581): ein Status als `done`, ein Betrag als Dezimaltext (`180.00`), eine Rolle oder ein Bereich als Schlüssel. Die Anzeige übersetzt sie in die Sprache des Betrachters, im Verlauf über `HistoryKind.present` und, wenn ein Ereignis Änderungen direkt als `{Feld: [alt, neu]}` statt unter `changes` speichert, über `HistoryKind.change_text` für die Ereignisse in `change_events` (#1258, gemeinsame Helfer in `tutti.history.change_text`), sonstige Einzelheiten eines Ereignisses über `HistoryKind.event_text` und Schlüssel, die in der API Schlüssel bleiben, über `HistoryKind.labels` (#1265); Namen von Personen zeigt die Seite nur nach `tutti.history.people`, Beträge über `tutti.stored_text.amount_text`. Muss ein Text mit festem Rahmen gespeichert werden (Hinweiszeilen in Setlists), steht er deutsch mit einer `N_`-Vorlage und die Anzeige erkennt die Vorlage wieder (`translated_template`). Das Änderungsprotokoll der Rollen speichert Rollennamen und Rechte-Schlüssel als Liste in `role_audit_log.detail_data` (#586), `log_detail` schreibt den Text in der Sprache des Betrachters, die API den deutschen Text; Einträge davor behalten ihren deutschen Text in `detail`. Weitere Schlüssel statt Texte (#586): die Stufe einer Inventar-Freigabe als `read`/`issue`/`write` und der ganze Bestand als fehlende Kategorie, ein anonymisierter Empfänger als `anonymised`, eine aus der Kartei gelöschte Person als `deleted_person` (`tutti.history.anonymous`), der Grund einer Inventur als `inventory-count:<Tag als ISO-Datum>` (`inventar/retire_reason.py`), die Einheit „Stück“ in der Inventur weiter als „Stück“, die Anzeige übersetzt sie (`shown_unit`). Ältere Einträge mit deutschen Bezeichnungen werden nicht migriert, die Anzeige bildet bekannte deutsche Bezeichnungen auf ihren Schlüssel ab (`stored_label`) und zeigt Unbekanntes unverändert. Die API liefert in `data` des Verlaufs weiter wie bisher die deutschen Bezeichnungen; wo neue Ereignisse Rohwerte speichern, kommen diese als zusätzliche Felder hinzu (Inventur `counted`: `area`, `location`, `counted`, `expected`, `unit`, `single`).
- Texte im JavaScript kommen über `data-`-Attribute aus dem Template, das sie übersetzt.

Englisch eintragen: `uv run python -m tutti.i18n_tools` gibt die fehlenden Texte als `.po`-Einträge aus (mit `--path src/tutti/<ordner>` nur einen Bereich), sie kommen mit Übersetzung in die Datei des Bereichs. `tests/test_i18n.py` schlägt fehl, solange ein markierter Text kein Englisch hat, eine Übersetzung keinen Text mehr im Code hat (`--unused`) oder zwei Dateien denselben Text verschieden übersetzen. Platzhalter (`%(name)s`, `{name}`) und Markup bleiben in der Übersetzung gleich.

Englisch: amerikanische Schreibweise, kurz und sachlich wie die deutsche Oberfläche, Anrede ohne „please“ in Knöpfen. Feste Begriffe:

| Deutsch | Englisch |
|---|---|
| Gruppe, Konto | group, account |
| Mitglied, Mitgliedschaft | member, membership |
| Vorstand | board |
| Rolle, Recht | role, permission |
| Notenwart (Rolle) | music librarian |
| Noten, Notensatz, Stimme | sheet music, score set, part |
| Setlist, Mappe, Meine Mappe | setlist, folder, my folder |
| Instrument, Besetzung | instrument, instrumentation |
| Inventar, Gegenstand, Inventur | inventory, item, stocktaking |
| Ausleihe, ausleihen, Rückgabe, Leihschein | loan, lend, return, loan slip |
| Ausgeben (Inventar), Wartung, Prüftermin | issue, maintenance, inspection date |
| Etikett, Kurzlink | label, short link |
| Organisation, Projekt, Veranstaltung | organization, project, event |
| Arbeitspaket, Aufgabe, Meilenstein, Zeitplan | work package, task, milestone, schedule |
| Checkliste, Vorlage | checklist, template |
| Schichtplan, Schicht, Helfer, Helferkartei, Anfrage | shift plan, shift, helper, helper directory, request |
| Mitbringliste | bring list |
| Verwaltung, Allgemein, Einstellungen | administration, general, settings |
| Protokoll (Verlauf) | history |
| Kontingent | quota |

## Startseite „Für mich“: Blöcke eines Moduls

Die Startseite einer Gruppe zeigt dem Mitglied seine eigenen Punkte in Blöcken (#1365, `src/tutti/home_blocks/`). Ein Modul nennt seine Blöcke in `ModuleSpec.home_blocks` als `HomeBlock`:

- `key`: stabile, über alle Module eindeutige Kennung. Sie steht in der gespeicherten Anordnung und in der API und ändert sich nie.
- `label`, `icon`: Überschrift (mit `_l`) und Name eines Bootstrap-Icons ohne Präfix.
- `position`: Platz in der Standardreihenfolge (kleiner zuerst, bisher 10 bis 60 in Zehnerschritten).
- `permission`: das Recht, das der Block braucht. Ohne das Recht oder bei ausgeschaltetem Modul fehlt er.
- `build(db, ctx)`: liefert höchstens `LIMIT` (5) Einträge `HomeEntry` und die Zahl aller. Fest viele Abfragen, nie eine je Eintrag (`tests/test_home_module_blocks.py` zählt sie).
- `more_path`: Seite unter `/g/<slug>` mit der ganzen Liste.
- `counted`: `False`, wenn der Block nur etwas anbietet und die Überschrift keine Zahl zeigen soll (Mappe).

Aufgaben brauchen keinen eigenen Block: Der Kern sammelt sie aus `ModuleSpec.personal_tasks` im Block `tasks`. Zeigt ein Modul eine Aufgabe schon in einem eigenen Block (Unterschriften), setzt es `PersonalTask.own_block`, dann steht sie dort nicht doppelt.

Die Anordnung je Mitglied steht in `Membership.home_prefs` (JSONB, `NULL` ist der Standard, Format in `home_blocks/layout.py`), geändert wird sie nur über `home_blocks/service.py`. Die API liefert dieselben Blöcke mit `GET /api/v1/g/{slug}/mine/blocks`, siehe [API](api/endpunkte.md).

## Kacheln eines Moduls (für die Apps)

`GET /api/v1/g/{slug}/overview` nennt den Apps alle Seiten, die ein Mitglied öffnen darf, als Kacheln nach Bereichen. Im Web war das bis #1365 die Startseite. Ein Modul trägt sich in seiner `ModuleSpec` ein (`src/tutti/modules/`):

- `overview_areas`: die Überschriften des Moduls als `OverviewArea(key, title, icon, order)`. `key` ist stabil und eindeutig, `icon` der Name eines Bootstrap-Icons ohne Präfix, `order` die Position (kleiner zuerst). Der Kern bringt die Bereiche „Für mich“, „Ausleihe“, „Adressbuch“ und „Weiteres“ mit.
- `tiles`: die Kacheln als `OverviewTile(label, path, permission, icon, description, area, key)`. `path` liegt unter `/g/<slug>`, `area` nennt den `key` des Bereichs, `key` ist die stabile Kennung der Kachel (die Apps erkennen Kacheln daran, sie ändert sich nie). Ohne `permission` sieht jedes Mitglied die Kachel, solange es das Modul lesen darf.
- `personal_tiles`: Kacheln, die von den Daten des Mitglieds abhängen (zum Beispiel ausgegebene Ausrüstung). Ohne `area` erscheinen sie unter „Für mich“.

Angezeigt werden nur Kacheln eingeschalteter Module, für die das Mitglied das Recht hat. Bereiche ohne sichtbare Kachel entfallen. Die Titel kommen in der Sprache der Anfrage, die Icons als Namen, die die Apps auf eigene Symbole abbilden, siehe [API](api/endpunkte.md). Texte der Kacheln stehen auf Deutsch im Code und werden über die `.po`-Dateien übersetzt.

**Einstellung je Person (#672).** Jedes Mitglied kann über die API Kacheln umordnen und ausblenden. Die Anordnung steht als Listen der stabilen Schlüssel in `Membership.overview_prefs` (JSONB, `NULL` ist der Standard, Format und Prüfung in `src/tutti/overview_prefs.py`), geändert wird sie nur über `src/tutti/overview_edit.py` (`save_layout`, `reset_layout`); `overview_sections(db, ctx, include_hidden=False)` wendet sie an, mit `include_hidden=True` (Bearbeitungsmodus, API) bleiben ausgeblendete Kacheln als `OverviewLink.hidden`. Einfügeregel (`merge_order`): Schlüssel der gespeicherten Liste stehen zuerst in ihrer Reihenfolge, unbekannte fallen weg; jeder fehlende Schlüssel (neues Modul, neue Kachel) kommt direkt hinter seinen Vorgänger in der Standardreihenfolge, oder ganz nach vorn, wenn er dort der erste ist. Deshalb ist das Schlüsselversprechen der Kacheln wichtig: Wer einen `key` ändert, verliert die Anordnung. Rechte sind nie Teil der Anordnung, geprüft wird vor dem Ordnen. Die API schreibt mit `PUT` und `DELETE /api/v1/g/{slug}/overview/preferences` (404 ohne Mitgliedschaft, 422 bei fehlerhaften Schlüsseln).

## Lasttest

`loadtest/run.sh` (oder `make loadtest`) startet einen eigenen Stack mit erfundenen Gruppen, mehreren Instanzen hinter einem Load-Balancer, Dex und Locust und misst ihn in Runden mit 1, 2 und 4 Instanzen. Er braucht Docker und läuft auf amd64 und arm64, nie gegen eine echte Installation. Aufbau, Optionen und Ergebnisse stehen in [loadtest/README.md](../loadtest/README.md).

## Screenshots

Die Bilder unter `docs/screenshots/` (README und Website) entstehen aus dem Demo-Seed, nie von Hand:

```sh
make screenshots                      # alle Motive
make screenshots ARGS="--only noten"  # einzelne Motive
```

Das Skript `scripts/screenshots.py` legt eine Wegwerf-Datenbank auf dem Postgres aus `TEST_DATABASE_URL` an (oder `--database-url`, `DATABASE_URL` wird nie benutzt), seedet die erfundenen Gruppen, startet die App und nimmt jedes Motiv hell und dunkel auf. Voraussetzungen: uv und ein vorhandenes Chromium (Pfad in `CHROMIUM`, sonst auf dem `PATH` oder unter `PLAYWRIGHT_BROWSERS_PATH`), Playwright selbst kommt über die Gruppe `screenshots`. Die Motive stehen in `MOTIFS`, ein neues Motiv braucht dort einen Eintrag und das Bild. Wer eine abgebildete Seite oder die Seitenleiste ändert, nimmt die Bilder im selben PR neu auf.

Den Speicher eines Browser-Tabs (JS-Heap, DOM-Knoten, Listener, Wachstum über viele Seitenwechsel und htmx-Tausche) misst `scripts/measure_browser_memory.py`, dieselbe Messung mit Grenzen ist `tests/test_browser_memory.py` (`uv run --group screenshots pytest tests/test_browser_memory.py`, ohne Playwright übersprungen). Verfahren, Messwerte und Grenzen: [Speicher eines Browser-Tabs](architektur/browser-speicher.md).

## Tests

Tests laufen gegen Postgres: `TEST_DATABASE_URL` (im Sitzungs-Container gesetzt), sonst die Datenbank der
Umgebung des Worktrees (`make test`, siehe [Mehrere Umgebungen](#mehrere-umgebungen-je-worktree)). Jeder xdist-Worker bekommt eine eigene Datenbank (`<name>_gw0` …), jeder Test eine Transaktion, die
zurückgerollt wird. Tesseract fehlt im Sitzungs-Container, dort prüft ein Ersatz-Leser die Logik, die Tests mit
dem echten Programm werden übersprungen.

**Browser-Tests laufen in einem eigenen CI-Job (#1106).** Die Tests mit Playwright und Chromium
(`tests/test_*_browser.py`, `tests/test_browser_memory.py`: Buttons auf dem Handy, Druckspalten, Protokoll,
Modal-Wiederholung, Fehler am Feld, Rückmeldungen, Speicher eines Tabs) laufen in der CI neben dem Testjob, damit er nicht länger dauert. Playwright
kommt in der Version aus `uv.lock` und installiert das Chromium, das dazugehört. Ein neuer Browser-Test braucht
`browser` im Dateinamen, der Testjob lässt genau diese Dateien aus. Wer die Oberfläche ändert, die diese Tests
prüfen, lässt sie vor dem PR auch lokal laufen:

```sh
uv run --group screenshots pytest -q tests/*browser*.py
```

Voraussetzung ist ein vorhandenes Chromium (Pfad in `CHROMIUM`, sonst auf dem `PATH` oder unter
`PLAYWRIGHT_BROWSERS_PATH`, wie bei den [Screenshots](#screenshots)). Ohne Chromium bleiben die Tests lokal
übersprungen und melden keinen Fehler.

**In der CI darf kein Test übersprungen werden (#1106).** Fehlt ein Programm (Chromium, git, jq, BusyBox, Tesseract),
überspringen sich die Tests, die es brauchen. Lokal ist das richtig, in der CI liefen so 96 Tests nirgends. Beide
Testjobs setzen deshalb `FAIL_ON_SKIP=1`: Ein übersprungener Test zählt dann als Fehler (`tests/skip_guard.py`). Wer
einen Test mit neuer Voraussetzung schreibt, installiert sie im Job. Ausnahmen stehen mit Grund in `ALLOWED`, heute
nur der HEIF-Test, weil `pi_heif` nicht kodieren kann.

**Was wo läuft:**

| Prüfung | lokal | CI |
|---|---|---|
| Lint (`uv.lock` passt zu `pyproject.toml`, ruff, shellcheck, Lizenzen) | `make lint`, ohne shellcheck mit Hinweis | jeder PR |
| Tests ohne Browser | `make test` | jeder PR |
| Browser-Tests | Befehl oben | jeder PR, eigener Job |
| Gebautes Image starten: Migration, `/health`, Anmeldeseite, Demo-Daten | `docker build -t tutti:check . && sh scripts/check_image.sh tutti:check` | jeder PR, nach dem Image-Build |
| Datenbank des letzten Releases mit Demo-Daten migrieren, Zeilen je Tabelle vergleichen | `scripts/check_migration.py`, siehe unten | jeder PR nach `main`, also vor jedem Release |
| Bekannte Lücken in den Abhängigkeiten (pip-audit über `uv.lock`) | `uv run python scripts/audit_dependencies.py` | täglich und wenn sich `uv.lock` auf `develop` ändert, nicht im PR |

Das Image-Skript startet das Image mit einem Postgres zum Wegwerfen in einem eigenen Docker-Netz und räumt danach auf,
auch nach einem Fehlschlag. Eine gemeldete Lücke behebt `uv lock --upgrade-package <name>`. Gibt es noch
keine Behebung und betrifft sie Tutti nicht, kommt sie mit Grund in `IGNORED` in `scripts/audit_dependencies.py`. Die
Ausnahme gilt nur, bis eine behobene Version erscheint.

**Migration mit Daten (#1215).** Die Tests migrieren nur eine leere Datenbank. `scripts/check_migration.py` legt mit dem
Code des letzten Releases eine Datenbank mit Demo-Daten an und migriert sie mit dem Code des Worktrees. Danach darf keine
Tabelle weniger Zeilen haben, `alembic check` keinen Unterschied melden, und die App muss auf `/health/ready` antworten.
Wer eine Migration schreibt, die vorhandene Zeilen ändert, prüft das am besten schon vor dem PR:

```sh
old=$(git tag | uv run python scripts/check_migration.py --newest-release)
dir=$(mktemp -d) && git archive "$old" | tar -x -C "$dir"
(cd "$dir" && uv sync --frozen --no-dev)
uv run python scripts/check_migration.py "$dir"
```

Die Datenbank entsteht auf dem Postgres aus `TEST_DATABASE_URL` (oder `--database-url`) und wird danach gelöscht, das
Verzeichnis mit dem alten Stand nicht. Benennt eine Migration eine Tabelle absichtlich um, kommt sie in `RENAMED` im
Skript, verliert sie absichtlich Zeilen oder fällt weg, mit Grund in `MAY_LOSE_ROWS`. Nach dem Release kommen die
Einträge wieder heraus, daran erinnert die Ausgabe. Geänderte Werte und Tabellen, die der Demo-Seed des alten Releases
leer lässt, prüft das Skript nicht, dafür braucht die Migration einen eigenen Test.

Helfer für Tests: Fixtures `db_session`, `settings`, `app`, `client` in `tests/conftest.py`; Fabriken
`make_user`, `make_group`, `add_member(…, Role.EDITOR)` (gibt standardmäßig alle Standardrollen, `extra_roles=()` nur Notenwart, `extra_roles=("board",)` Vorstand), `make_score_set`, `make_setlist`, `add_piece_entry`, `make_inventory_item(db, group, name, area=…, number=…, quantity=…, details=…)` in
`tests/factories.py`; `log_in(client, user, settings)` und `sign_session` in `tests/helpers.py`; `FakeIdp`,
`use_fake_idp`, `bearer`, `anonymous` für die API in `tests/api_helpers.py`. PDFs in Tests werden mit pypdf oder
PyMuPDF erzeugt. Routen in einer Gruppe testen immer auch Nicht-Mitglied (404) und Mitglied ohne Berechtigung (403).

Zwei Personen im selben Moment: `race(factory, erste, zweite)` in `tests/race_helpers.py` lässt die zweite Anfrage auf
einer eigenen Verbindung in die offene Transaktion der ersten laufen und gibt zurück, was beide bekamen (#1107). Wartet
die zweite nicht, schlägt der Test fehl: Dann fehlt eine Sperre. Vorbilder stehen in `tests/test_races.py`, dort auch die
Fixture `factory` mit einer eigenen Datenbank je Test. Wer eine Regel mit einer Sperre schützt, ergänzt dort einen Test.
In welcher Reihenfolge Zeilen gesperrt werden, steht im Kopf von `src/tutti/change_seq.py`; mit `then` prüft `race`,
dass zwei Anfragen sich daran halten.

Die Fixture `app` baut die App nicht neu, sondern setzt eine pro Worker gebaute App zurück (#348): Zustand
(`app.state`), Routen und `dependency_overrides` wie nach `create_app`, dann die `settings` des Tests über
`apply_settings`. Ein Test darf `app.state.settings` ersetzen oder eine Route ergänzen, der nächste sieht davon
nichts (`tests/test_shared_app.py`). Middleware behält die Werte des Builds (Upload-Grenze, Session-Cookie,
IdP-Herkunft). Wer dort andere Werte braucht, baut seine eigene App mit `create_app(settings)`, wie
`tests/test_api_server.py`. Dann gilt: Metriken und Logging sind global, die zuletzt gebaute App setzt sie.

Daten, deren Aufbau teuer ist, baut ein Modul einmal statt für jeden Test (#564): die Welt des Routen-Sweeps
(`module_world` in `tests/test_tenant_isolation.py`, auch für `tests/test_api_isolation.py`), den Demo-Seed
(`tests/test_seed.py`) und den Lasttest-Seed in den Größen `SMALL` (`tests/test_loadtest_small_seed.py`) und `KEEPER` (`tests/test_loadtest_keeper_seed.py`). Solche
Module tragen die Markierung `module_data`. Ihre Daten liegen in einer Transaktion pro Modul
(`module_db_connection`), jeder Test läuft darin in einem Savepoint, der danach zurückgerollt wird. Auch ein
erfolgreicher POST oder DELETE ist für den nächsten Test also weg. Was nicht in der Datenbank liegt, ist pro Test
ohnehin frisch: `app.state.shared` (Caches, Rate-Limits) baut `apply_settings` neu, Dateien liegen im
Verzeichnis des Tests, bei den Seeds als Kopie der einmal geschriebenen Dateien (`settings_with_copied_files`).
Daraus folgen drei Regeln:

- Neue Routen und neue Objekttypen kommen in `build_world` bzw. `tests/isolation_samples.py`, die Welt bleibt pro
  Modul gebaut. Ein Sweep-Test darf Daten ändern, er sieht aber nur die Welt, nicht die Änderungen eines anderen.
- Modul-Fixtures bauen ihre Daten mit `module_data_session`, nie mit `db_session`, sonst wären sie nach dem ersten
  Test zurückgerollt.
- Ein Test, der eine leere Datenbank braucht, den Seed selbst mehrmals oder kaputt aufruft oder eine andere Größe
  seedet, gehört nicht in ein Modul mit `module_data` (`tests/test_seed_runs.py`, `tests/test_loadtest.py`). Mehrere Tests einer Größe teilen sich besser einen Seed in einem eigenen Modul wie `tests/test_loadtest_keeper_seed.py`. Die
  noch nicht festgeschriebenen Zeilen der Modul-Transaktion sperren ihre eindeutigen Schlüssel, eine zweite
  Verbindung im selben Modul würde auf sie warten.

**Verteilung auf die Worker (#781).** `pyproject.toml` setzt `--dist loadgroup` (wirkt nur mit `-n`, die CI-Zeile bleibt
unverändert). Ohne Gruppen verteilt xdist die Tests einer Datei auf alle Worker, jeder baut dann die Modul-Daten
selbst: der Demo-Seed etwa bis zu achtmal. Mit `loadgroup` läuft alles mit `xdist_group` auf einem Worker, die Daten
entstehen einmal pro Gruppe. xdist ordnet die Arbeitseinheiten nach Größe, die größten Gruppen starten zuerst, das
verkürzt den Schwanz am Ende. Regeln:

- Jedes Modul mit `module_data` bekommt `pytest.mark.xdist_group("<modulname>")` in `pytestmark` (heute `test_seed`,
  `test_loadtest_small_seed`, `test_loadtest_keeper_seed`, `test_module_export`, `test_module_export_rights`,
  `test_table_export_ausschuss`, `test_table_export_organisation`).
- Zu große Module (Routen-Sweep: `test_api_isolation`, `test_tenant_isolation`, über 2.000 Tests je Datei) verteilt
  `pytest_collection_modifyitems` in `tests/conftest.py` per Hash der Test-ID auf `SPLIT_MODULE_GROUPS` Gruppen
  (4): die Welt entsteht je Datei viermal statt achtmal, die Arbeit bleibt verteilt. Ein neues riesiges Modul kommt dort
  hinein, statt als Ganzes gruppiert zu werden.
- Eine Zeitgrenze im Test misst die eigene Rechenzeit (`time.process_time()`), nicht die Uhr: Unter Last wartet der Prozess, und die Grenze reißt ohne Grund (#1121).
- Gruppen brauchen pytest-xdist ab 3.9. Mit 3.8 hängte xdist die Gruppe an ein Attribut, das pytest 9 nicht mehr liest,
  und verteilte jede Gruppe wieder auf alle Worker.

Jeder Test hat ein Zeitlimit von 240 Sekunden (`pytest-timeout`, `addopts` in `pyproject.toml`). Ein hängender
Test endet so als Fehlschlag mit seinem Namen und Stacktrace, statt dass die CI den ganzen Job abbricht (#564).
Braucht ein Test zu Recht länger, bekommt er `@pytest.mark.timeout(<sekunden>)` mit dem Grund im Kommentar
darüber; zuerst lohnt aber der Blick, warum er so lange braucht (so #567).

## Laufzeit der Testsuite

Die Suite wächst mit jedem Modul, und die CI wartet auf sie (der CI-Job `test`). Damit die Laufzeit nicht unbemerkt aus dem Ruder läuft, gilt eine feste Schwelle (#663).

**Auslöser.** Eine Analyse ist fällig, wenn eines von beidem eintritt, je nachdem, was zuerst kommt:

- seit der letzten Analyse sind 250 oder mehr Testfunktionen dazugekommen, oder
- der pytest-Schritt im Job `test` läuft länger als 15 Minuten (900 s). Das ist die eigene Grenze dieses Repos seit #891: Auch nach der Analyse liegt die Suite über den allgemeinen 10 Minuten. Die CI warnt ab dieser Grenze mit `pytest took … s`, der Lauf bleibt grün.

**Zählen.** Die Zahl der Testfunktionen ermittelt dieser Befehl im Repo-Stamm, er zählt synchrone und asynchrone Funktionen:

```bash
grep -rEh '^\s*(async )?def test_' tests --include='*.py' | wc -l
```

**Wer löst aus.** Die Sitzung vergleicht die Zahl mit dem Wert „Stand der letzten Analyse“ in der Tabelle unten, wenn sie einen PR anlegt. Ist die Schwelle erreicht, legt sie das Issue „Testsuite: Laufzeit analysieren“ an (`Kind/Testing`, `Priority/Medium`). Das Issue wird wie jedes andere erst nach Freigabe durch den Menschen bearbeitet. Wer die Analyse abschließt, trägt die neuen Werte in die Tabelle ein.

| Wert | Stand der letzten Analyse |
|---|---|
| Datum | 25.12.2026 (Analyse #1017, Stand nach #1289) |
| Testfunktionen | 9.438 in 569 Dateien unter `tests/` |
| Gesammelte Tests (mit Parametrisierung) | 29.404 im Job `test` (29.403 bestanden, 1 übersprungen). Die Browser-Tests laufen seit #1106 im eigenen Job `browser` |
| Laufzeit des Jobs `test` | pytest 363 s (6:03 Minuten) mit 12 Workern in der CI, Job 7:51 Minuten (Lauf auf PR #1289 ohne parallele Last); vor der Analyse 1.024 bis 1.133 s. Laufen zwei Jobs gleichzeitig, dauert der Job über 11 Minuten |
| Langsamste Tests | `test_demo.py::test_reset_deletes_everything_and_seeds_again` 33 s; Aufbau des Demo-Seeds in `test_seed.py` 30 s (einmal je Lauf); `test_seed.py::test_the_demo_books_travel_with_the_account` 15 s; `test_register_import.py::test_a_club_of_350_people_is_imported_in_one_go` 14 s; `test_seed_runs.py::test_seed_leaves_the_books_of_a_real_club_alone`, `test_date_limits.py::test_every_day_of_the_api_is_limited` und der Aufbau in `test_loadtest_small_seed.py` je rund 11 s; Aufbau der Welt der Routen-Sweeps 8 bis 9 s je Gruppe |

**Ergebnis der Analyse #781.** Die Laufzeit sank durch fünf Änderungen: Der Seed entsteht in den Tests nur noch einmal (#876), die Routen-Sweeps teilen sich eine App mit zwischengespeichertem Schlüssel statt je Test eine neue (#877), PDFs nutzen gemessene Schriftbreiten (#878), die Testdatenbanken laufen mit `synchronous_commit = off` (#879), und xdist-Gruppen verteilen die Arbeit mit `--dist loadgroup` (#880). Gruppen brauchen pytest-xdist ab 3.9: Mit 3.8 hängte xdist die Gruppe an ein Attribut, das pytest 9 nicht mehr liest, und verteilte jede Gruppe wieder auf alle Worker.

**Ergebnis der Analyse #891.** Die Messung (21.033 Tests, `--durations=80`) zeigt keinen einzelnen Ausreißer: Die 80 langsamsten Aufrufe machen rund 700 s von rund 4.000 CPU-Sekunden aus. Die Zeit verteilt sich auf 21.000 Tests, deshalb wächst die Laufzeit mit der Zahl der Tests (rund 0,04 s je Test bei 8 Workern). Gefunden und behoben wurden vier Wiederholungen derselben Arbeit. Der Gewinn in der CI ist klein (699 s statt mindestens 733 s) und liegt unter der Schwankung durch parallele Läufe:

- **Migrationstests.** Jeder der rund 50 Tests in `test_migration_*.py` migrierte eine leere Datenbank bis zur Revision davor (5 bis 6 s). Jetzt baut der erste Test einer Datei diesen Stand einmal als Vorlage-Datenbank, alle weiteren kopieren sie (unter 1 s). Die Tests einer Datei laufen dazu in einer xdist-Gruppe auf einem Worker (`cached_migration_start` in `tests/conftest.py`).
- **Tests mit eigener Datenbank.** `test_factory_reset.py` migrierte für fünf Tests je eine neue Datenbank auf den neuesten Stand (6 s). Jetzt kopiert `recreate_migrated_database` eine einmal gebaute Vorlage, die fünf Tests laufen dazu in einer xdist-Gruppe. Jede Datei löscht ihre Vorlagen am Ende (`drop_migration_templates`).
- **OpenAPI-Schema.** Fünf Tests in drei Dateien erzeugten je das Schema der App (6 bis 8 s), weil der Cache der App vor jedem Test zurückgesetzt wird. `openapi_paths` in `tests/test_mcp_api_coverage.py` baut es einmal, die fünf Tests laufen dazu in einer xdist-Gruppe.
- **Übersetzungen.** Die zwei Katalog-Tests in `test_i18n.py` lasen je das ganze Paket (8 s), jetzt teilen sie das Ergebnis, auch sie in einer xdist-Gruppe.

Nicht geändert: Die langsamsten Einzeltests (`test_demo`, Aufbau des Seeds, Neuaufbau in `test_factory_reset`) prüfen genau den teuren Weg, ein Ersatz würde Abdeckung kosten. Die CI braucht außerdem rund zwei Minuten zwischen Lint und der ersten pytest-Ausgabe, die das Log nicht zuordnet (Forgejo markiert keine Schritte). Vermutlich sind es der Start der 8 Worker mit je eigener Sammlung der 21.000 Tests (lokal rund 11 s je Worker) und der Aufbau je einer Datenbank; ob das stimmt, lässt sich nur mit Zeitstempeln im Workflow prüfen. Der größere Hebel ist vermutlich die Zahl der Worker: Die 8 stammen aus einer Messung mit 1.433 Tests, der Runner hat 32 CPUs (beides #1002).

**Ergebnis der Analyse #1017.** Die Suite war auf 26.080 Tests gewachsen, pytest brauchte 1.024 bis 1.133 s. Wieder gab es keinen einzelnen Bremser: Die 25 langsamsten Tests machten 7 % aus. Geholfen haben vier Änderungen an der Umgebung und am Aufbau, weggefallen ist kein Test:

- **Mehr Worker.** 12 statt 8 (#1002). Die Repo-Variable `PYTEST_WORKERS` kann den Wert überschreiben, nötig ist sie nicht.
- **Bytecode vorab.** Der Job übersetzt Abhängigkeiten, App und Migrationen einmal mit allen CPUs. Vorher tat das jeder Worker für sich, bis zum ersten Test vergingen rund zwei Minuten. Damit ist auch die Lücke im Log erklärt, die bei #891 offen blieb.
- **Standardrollen in einer Anweisung.** Eine neue Gruppe legte jede Zeile ihrer Rechte einzeln an, je mit einem Trigger. Jetzt ist es eine Anweisung (#1115), 35 statt 83 ms je Gruppe. Das spüren rund 3.400 Tests und jede echte neue Gruppe.
- **Eigene Runner.** Die Tests laufen auf Runnern mit dem Label `tutti-test` (#1162), andere Jobs nehmen ihnen seltener CPUs weg.

Noch möglich, aber bei dieser Laufzeit nicht nötig: die Bücher der Buchhaltung je Modul statt je Test aufbauen (geschätzt 30 bis 35 s) und die Buchungen im Seed des Lasttests in Tests weglassen (rund 12 s). Die Schwelle bleibt bei 15 Minuten, weil zwei gleichzeitige Jobs über 10 Minuten kommen.

**Inhalt der Analyse.**

- `pytest --durations=50` auswerten (in der CI-Ausgabe oder mit einer eigenen Datenbank lokal für einzelne Dateien).
- Fixtures mit großem Aufbau prüfen: Seeds, die Datenbank-Welt des Routen-Sweeps, Fabriken, die viele Objekte anlegen.
- Doppelte Tests und teure Wege finden (PDF-Erzeugung, Seed, Passwort-Hashes, viele Anfragen pro Test).
- Die Verteilung auf die Worker ansehen (`-n "${PYTEST_WORKERS:-12}"`): Ein sehr langes Modul bremst einen Worker, während die anderen warten.

**Verbessern.** Fixture-Scope vergrößern (wie bei `module_data`), Tests mit gleichem Aufbau zusammenfassen, günstigere Wege nehmen (etwa direkt über die Datenbank statt über die Oberfläche aufbauen). Die Abdeckung bleibt gleich: Kein Test wird ohne gleichwertigen Ersatz gelöscht.
