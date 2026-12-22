# Entwicklung

Voraussetzungen: [uv](https://docs.astral.sh/uv/) und Docker.

```bash
cp .env.example .env
make dev
```

`make dev` startet Postgres und Dex in Docker, führt die Migrationen aus und startet die App auf <http://localhost:8000> (ist der Port belegt, nimmt es den nächsten freien bis 8019 und nennt ihn beim Start, siehe [Mehrere Umgebungen](#mehrere-umgebungen-je-worktree)). Dex ersetzt lokal PocketID, die Testnutzer und ihre Gruppen stehen in [dev/dex.yaml](../dev/dex.yaml). `admin@tutti.test` ist App-Admin und nach `make seed` in allen Demo-Gruppen Mitglied (Beispielstadt, Musterhausen und die englische Exampleton Community Band), `editor@tutti.test` ist Notenwart in der Stadtkapelle Beispielstadt.

| Befehl | Zweck |
|---|---|
| `make seed` | Demo-Daten anlegen (nur für Entwicklung und Demo): zwei erfundene Gruppen mit Mitgliedern und Instrumenten, Notensätzen mit Besetzung und synthetischen Stimmen, Setlists, Ausleihen, Kaufdaten mit Beleg, Inventar mit Fotos, Wartung, Inventur, Uniformsatz, Vereinskleidung und Freigabe, einem Import zur Prüfung und acht Wochen Statistik |
| `make test` | Tests gegen eine eigene Test-Datenbank (`uv run pytest -n <cpus>` parallel) |
| `make lint` | ruff und Lizenzprüfung aller Abhängigkeiten |
| `make format` | Code formatieren |
| `sh scripts/verify.sh` | Vollständige Prüfung: Dienste starten, `make lint`, ganze Suite parallel |
| `sh scripts/verify.sh --quick` | Schnelle Prüfung: ruff auf den geänderten Python-Dateien und nur die dazugehörigen Tests; bei Änderungen an Test-Helfern, Modellen, Konfiguration oder Abhängigkeiten zusätzlich ein kleiner fester Rauchtest (`tests/test_app.py`, bei einem Modell auch die Tests seines Moduls), nie die ganze Suite (`--list` zeigt nur die Auswahl). Dienste startet das Skript nur ohne `TEST_DATABASE_URL` und mit Docker, die Worker-Zahl setzt `VERIFY_WORKERS` (Standard: bis 8, im Container höchstens 2) |
| `make api-schema` | OpenAPI-Schema der API neu erzeugen |
| `make down` / `make clean` | Postgres dieser Umgebung stoppen, Daten bleiben / dazu die Daten unter `.data/<umgebung>/` löschen (Dex läuft weiter) |

Die Tests legen ihre Datenbank aus `template0` an. Sie laufen deshalb auch auf einem alten lokalen Datenverzeichnis, das noch mit dem Debian-Image angelegt wurde und jetzt im Alpine-Image läuft. Die Dev-Datenbank selbst sortiert Text danach unter Umständen anders, `ALTER DATABASE … REFRESH COLLATION VERSION` beseitigt die Warnung. Ein frisches Datenverzeichnis mit `make seed` ist der sichere Weg.

Das Image lässt sich auch lokal bauen und starten, auf ARM64 wie auf x86. Dex ist im Container nicht unter `localhost` erreichbar, ein Login funktioniert dort also nicht:

```bash
docker compose -f compose.yaml -f compose.dev.yaml up -d --build --wait tutti
```

Danach antwortet die App auf <http://127.0.0.1:8001/health>.

Entwickelt wird in einem privaten Repository nach Git Flow (`feature/*` von `develop`, Squash-PR, ein Merge nach `main` ist ein Release). Auf GitHub erscheinen nur `main` und die Releases, jedes als ein Commit.

Die Release-Notes gruppiert `scripts/release_notes.sh` nach den Labels des Pull Requests (ersatzweise des verknüpften Issues): `Compat/Breaking`, `Kind/Security`, `Kind/Feature`, `Kind/Enhancement`, `Kind/Bug`, `Kind/Documentation`, `Kind/Testing`. Ohne Label landet eine Änderung unter „Other“. Setze deshalb `Kind/*` und bei nicht rückwärtskompatiblen Änderungen `Compat/Breaking`; bei Letzterem nennen die Release-Notes des privaten Repositorys zusätzlich den ersten Absatz der PR-Beschreibung (unter „Warum“), auf GitHub steht nur der Titel.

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
- Gespeichert werden Schlüssel und Rohwerte, keine Anzeigetexte (#581): ein Status als `done`, ein Betrag als Dezimaltext (`180.00`), eine Rolle oder ein Bereich als Schlüssel. Die Anzeige übersetzt sie in die Sprache des Betrachters, im Verlauf über `HistoryKind.present`, Beträge über `tutti.stored_text.amount_text`. Muss ein Text mit festem Rahmen gespeichert werden (Hinweiszeilen in Setlists), steht er deutsch mit einer `N_`-Vorlage und die Anzeige erkennt die Vorlage wieder (`translated_template`). Das Änderungsprotokoll der Rollen speichert Rollennamen und Rechte-Schlüssel als Liste in `role_audit_log.detail_data` (#586), `log_detail` schreibt den Text in der Sprache des Betrachters, die API den deutschen Text; Einträge davor behalten ihren deutschen Text in `detail`. Weitere Schlüssel statt Texte (#586): die Stufe einer Inventar-Freigabe als `read`/`issue`/`write` und der ganze Bestand als fehlende Kategorie, ein anonymisierter Empfänger als `anonymised` (`tutti.history.anonymous`), der Grund einer Inventur als `inventory-count:<Tag als ISO-Datum>` (`inventar/retire_reason.py`), die Einheit „Stück“ in der Inventur weiter als „Stück“, die Anzeige übersetzt sie (`shown_unit`). Ältere Einträge mit deutschen Bezeichnungen werden nicht migriert, die Anzeige bildet bekannte deutsche Bezeichnungen auf ihren Schlüssel ab (`stored_label`) und zeigt Unbekanntes unverändert. Die API liefert in `data` des Verlaufs weiter wie bisher die deutschen Bezeichnungen; wo neue Ereignisse Rohwerte speichern, kommen diese als zusätzliche Felder hinzu (Inventur `counted`: `area`, `location`, `counted`, `expected`, `unit`, `single`).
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

## Startseite: Kacheln eines Moduls

Die Übersicht einer Gruppe zeigt Kacheln, nach Bereichen geordnet. Ein Modul trägt sich in seiner `ModuleSpec` ein (`src/tutti/modules/`):

- `overview_areas`: die Überschriften des Moduls als `OverviewArea(key, title, icon, order)`. `key` ist stabil und eindeutig, `icon` der Name eines Bootstrap-Icons ohne Präfix, `order` die Position (kleiner zuerst). Der Kern bringt die Bereiche „Für mich“ und „Weiteres“ mit.
- `tiles`: die Kacheln als `OverviewTile(label, path, permission, icon, description, area, key)`. `path` liegt unter `/g/<slug>`, `area` nennt den `key` des Bereichs, `key` ist die stabile Kennung der Kachel (die Apps erkennen Kacheln daran, sie ändert sich nie). Ohne `permission` sieht jedes Mitglied die Kachel, solange es das Modul lesen darf.
- `personal_tiles`: Kacheln, die von den Daten des Mitglieds abhängen (zum Beispiel ausgegebene Ausrüstung). Ohne `area` erscheinen sie unter „Für mich“.

Angezeigt werden nur Kacheln eingeschalteter Module, für die das Mitglied das Recht hat. Bereiche ohne sichtbare Kachel entfallen. Die API liefert dieselbe Liste mit `GET /api/v1/g/{slug}/overview` (Titel in der Sprache der Anfrage, Icons als Namen, die die Apps auf eigene Symbole abbilden), siehe [API](api/endpunkte.md). Texte der Kacheln stehen auf Deutsch im Code und werden über die `.po`-Dateien übersetzt.

**Einstellung je Person (#672).** Jedes Mitglied kann Bereiche und Kacheln umordnen und Kacheln ausblenden. Die Anordnung steht als Listen der stabilen Schlüssel in `Membership.overview_prefs` (JSONB, `NULL` ist der Standard, Format und Prüfung in `src/tutti/overview_prefs.py`), geändert wird sie nur über `src/tutti/overview_edit.py` (`save_layout`, `reset_layout`, einzelne Schritte der Weboberfläche); `overview_sections(db, ctx, include_hidden=False)` wendet sie an, mit `include_hidden=True` (Bearbeitungsmodus, API) bleiben ausgeblendete Kacheln als `OverviewLink.hidden`. Einfügeregel (`merge_order`): Schlüssel der gespeicherten Liste stehen zuerst in ihrer Reihenfolge, unbekannte fallen weg; jeder fehlende Schlüssel (neues Modul, neue Kachel) kommt direkt hinter seinen Vorgänger in der Standardreihenfolge, oder ganz nach vorn, wenn er dort der erste ist. Deshalb ist das Schlüsselversprechen der Kacheln wichtig: Wer einen `key` ändert, verliert die Anordnung. Rechte sind nie Teil der Anordnung, geprüft wird vor dem Ordnen. Die API schreibt mit `PUT` und `DELETE /api/v1/g/{slug}/overview/preferences` (404 ohne Mitgliedschaft, 422 bei fehlerhaften Schlüsseln).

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

**Browser-Tests laufen nur lokal (#892).** Die Tests mit Playwright und Chromium (`tests/test_*_browser.py`,
`tests/test_browser_memory.py`: Buttons auf dem Handy, Druckspalten, Protokoll, Modal-Wiederholung, Speicher eines
Tabs) werden in der CI übersprungen, ihre Meldung lautet „Playwright is not installed (dependency group
screenshots)“. Das ist bewusst so entschieden: Der Testjob installiert die Gruppe `screenshots` nicht, und das
Job-Image hat kein Chromium. Ein eigener Job würde Image, Laufzeit und Last der Runner erhöhen. Wer die Oberfläche
ändert, die diese Tests prüfen, lässt sie deshalb vor dem PR lokal laufen und nennt das Ergebnis im PR:

```sh
uv run --group screenshots pytest -q tests/*_browser.py tests/test_browser_memory.py
```

Voraussetzung ist ein vorhandenes Chromium (Pfad in `CHROMIUM`, sonst auf dem `PATH` oder unter
`PLAYWRIGHT_BROWSERS_PATH`, wie bei den [Screenshots](#screenshots)). Im Sitzungs-Container ist es vorhanden. Ohne
Chromium bleiben die Tests übersprungen und melden keinen Fehler.

Helfer für Tests: Fixtures `db_session`, `settings`, `app`, `client` in `tests/conftest.py`; Fabriken
`make_user`, `make_group`, `add_member(…, Role.EDITOR)` (gibt standardmäßig alle Standardrollen, `extra_roles=()` nur Notenwart, `extra_roles=("board",)` Vorstand), `make_score_set`, `make_setlist`, `add_piece_entry`, `make_inventory_item(db, group, name, area=…, number=…, quantity=…, details=…)` in
`tests/factories.py`; `log_in(client, user, settings)` und `sign_session` in `tests/helpers.py`; `FakeIdp`,
`use_fake_idp`, `bearer`, `anonymous` für die API in `tests/api_helpers.py`. PDFs in Tests werden mit pypdf oder
PyMuPDF erzeugt. Routen in einer Gruppe testen immer auch Nicht-Mitglied (404) und Mitglied ohne Berechtigung (403).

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
- Gruppen brauchen pytest-xdist ab 3.9. Mit 3.8 hängte xdist die Gruppe an ein Attribut, das pytest 9 nicht mehr liest,
  und verteilte jede Gruppe wieder auf alle Worker.

Jeder Test hat ein Zeitlimit von 120 Sekunden (`pytest-timeout`, `addopts` in `pyproject.toml`). Ein hängender
Test endet so als Fehlschlag mit seinem Namen und Stacktrace, statt dass die CI den ganzen Job abbricht (#564).
Braucht ein Test zu Recht länger, bekommt er `@pytest.mark.timeout(<sekunden>)` mit dem Grund im Kommentar
darüber; zuerst lohnt aber der Blick, warum er so lange braucht (so #567).

## Laufzeit der Testsuite

Die Suite wächst mit jedem Modul, und die CI wartet auf sie (der CI-Job `test`). Damit die Laufzeit nicht unbemerkt aus dem Ruder läuft, gilt eine feste Schwelle (#663).

**Auslöser.** Eine Analyse ist fällig, wenn eines von beidem eintritt, je nachdem, was zuerst kommt:

- seit der letzten Analyse sind 250 oder mehr Testfunktionen dazugekommen, oder
- der pytest-Schritt im Job `test` läuft länger als 15 Minuten (900 s). Das ist die eigene Grenze dieses Repos seit #891: Auch nach der Analyse liegt die Suite über den allgemeinen 10 Minuten. Die CI warnt noch ab 600 s mit `pytest took … s` (#1002), der Lauf bleibt grün.

**Zählen.** Die Zahl der Testfunktionen ermittelt dieser Befehl im Repo-Stamm, er zählt synchrone und asynchrone Funktionen:

```bash
grep -rEh '^\s*(async )?def test_' tests --include='*.py' | wc -l
```

**Wer löst aus.** Die Sitzung vergleicht die Zahl mit dem Wert „Stand der letzten Analyse“ in der Tabelle unten, wenn sie einen PR anlegt. Ist die Schwelle erreicht, legt sie das Issue „Testsuite: Laufzeit analysieren“ an (`Kind/Testing`, `Priority/Medium`). Das Issue wird wie jedes andere erst nach Freigabe durch den Menschen bearbeitet. Wer die Analyse abschließt, trägt die neuen Werte in die Tabelle ein.

| Wert | Stand der letzten Analyse |
|---|---|
| Datum | 21.12.2026 (Analyse #891) |
| Testfunktionen | 7.316 in 414 Dateien unter `tests/` |
| Gesammelte Tests (mit Parametrisierung) | 21.160 (21.064 bestanden, 96 übersprungen) |
| Laufzeit des Jobs `test` | pytest 699 s (11:39 Minuten) mit 8 Workern in der CI, Job 13:32 Minuten (Lauf auf PR #1000 ohne parallele Last); vor der Analyse 733 bis 843 s. Laufen zwei Jobs gleichzeitig, dauert es auch danach über 800 s |
| Langsamste Tests | `test_demo.py::test_reset_deletes_everything_and_seeds_again` rund 44 s; Aufbau des Demo-Seeds in `test_seed.py` rund 34 s (einmal je Lauf); drei Tests in `test_factory_reset.py` je 10 bis 18 s (Neuaufbau des Schemas gehört zum Test); Aufbau der Welt der Routen-Sweeps rund 15 s je Gruppe; `test_seed_runs.py::test_failed_import_keeps_the_rest_of_the_demo` 16 s, `test_shift_pdf.py::test_a_day_too_full_for_a4_runs_on_with_the_note` 14 s; Aufbau in `test_loadtest_small_seed.py` 11 s (lokale Messung mit 2 Workern unter Last, Zeiten daher höher als in der CI) |

**Ergebnis der Analyse #781.** Die Laufzeit sank durch fünf Änderungen: Der Seed entsteht in den Tests nur noch einmal (#876), die Routen-Sweeps teilen sich eine App mit zwischengespeichertem Schlüssel statt je Test eine neue (#877), PDFs nutzen gemessene Schriftbreiten (#878), die Testdatenbanken laufen mit `synchronous_commit = off` (#879), und xdist-Gruppen verteilen die Arbeit mit `--dist loadgroup` (#880). Gruppen brauchen pytest-xdist ab 3.9: Mit 3.8 hängte xdist die Gruppe an ein Attribut, das pytest 9 nicht mehr liest, und verteilte jede Gruppe wieder auf alle Worker.

**Ergebnis der Analyse #891.** Die Messung (21.033 Tests, `--durations=80`) zeigt keinen einzelnen Ausreißer: Die 80 langsamsten Aufrufe machen rund 700 s von rund 4.000 CPU-Sekunden aus. Die Zeit verteilt sich auf 21.000 Tests, deshalb wächst die Laufzeit mit der Zahl der Tests (rund 0,04 s je Test bei 8 Workern). Gefunden und behoben wurden vier Wiederholungen derselben Arbeit. Der Gewinn in der CI ist klein (699 s statt mindestens 733 s) und liegt unter der Schwankung durch parallele Läufe:

- **Migrationstests.** Jeder der rund 50 Tests in `test_migration_*.py` migrierte eine leere Datenbank bis zur Revision davor (5 bis 6 s). Jetzt baut der erste Test einer Datei diesen Stand einmal als Vorlage-Datenbank, alle weiteren kopieren sie (unter 1 s). Die Tests einer Datei laufen dazu in einer xdist-Gruppe auf einem Worker (`cached_migration_start` in `tests/conftest.py`).
- **Tests mit eigener Datenbank.** `test_factory_reset.py` migrierte für fünf Tests je eine neue Datenbank auf den neuesten Stand (6 s). Jetzt kopiert `recreate_migrated_database` eine einmal gebaute Vorlage, die fünf Tests laufen dazu in einer xdist-Gruppe. Jede Datei löscht ihre Vorlagen am Ende (`drop_migration_templates`).
- **OpenAPI-Schema.** Fünf Tests in drei Dateien erzeugten je das Schema der App (6 bis 8 s), weil der Cache der App vor jedem Test zurückgesetzt wird. `openapi_paths` in `tests/test_mcp_api_coverage.py` baut es einmal, die fünf Tests laufen dazu in einer xdist-Gruppe.
- **Übersetzungen.** Die zwei Katalog-Tests in `test_i18n.py` lasen je das ganze Paket (8 s), jetzt teilen sie das Ergebnis, auch sie in einer xdist-Gruppe.

Nicht geändert: Die langsamsten Einzeltests (`test_demo`, Aufbau des Seeds, Neuaufbau in `test_factory_reset`) prüfen genau den teuren Weg, ein Ersatz würde Abdeckung kosten. Die CI braucht außerdem rund zwei Minuten zwischen Lint und der ersten pytest-Ausgabe, die das Log nicht zuordnet (Forgejo markiert keine Schritte). Vermutlich sind es der Start der 8 Worker mit je eigener Sammlung der 21.000 Tests (lokal rund 11 s je Worker) und der Aufbau je einer Datenbank; ob das stimmt, lässt sich nur mit Zeitstempeln im Workflow prüfen. Der größere Hebel ist vermutlich die Zahl der Worker: Die 8 stammen aus einer Messung mit 1.433 Tests, der Runner hat 32 CPUs (beides #1002).

**Inhalt der Analyse.**

- `pytest --durations=50` auswerten (in der CI-Ausgabe oder mit einer eigenen Datenbank lokal für einzelne Dateien).
- Fixtures mit großem Aufbau prüfen: Seeds, die Datenbank-Welt des Routen-Sweeps, Fabriken, die viele Objekte anlegen.
- Doppelte Tests und teure Wege finden (PDF-Erzeugung, Seed, Passwort-Hashes, viele Anfragen pro Test).
- Die Verteilung auf die Worker ansehen (`-n "${PYTEST_WORKERS:-8}"`): Ein sehr langes Modul bremst einen Worker, während die anderen warten.

**Verbessern.** Fixture-Scope vergrößern (wie bei `module_data`), Tests mit gleichem Aufbau zusammenfassen, günstigere Wege nehmen (etwa direkt über die Datenbank statt über die Oberfläche aufbauen). Die Abdeckung bleibt gleich: Kein Test wird ohne gleichwertigen Ersatz gelöscht.
