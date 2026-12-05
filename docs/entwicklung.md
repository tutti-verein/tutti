# Entwicklung

Voraussetzungen: [uv](https://docs.astral.sh/uv/) und Docker.

```bash
cp .env.example .env
make dev
```

`make dev` startet Postgres und Dex in Docker, führt die Migrationen aus und startet die App auf <http://localhost:8000>. Dex ersetzt lokal PocketID, die Testnutzer und ihre Gruppen stehen in [dev/dex.yaml](../dev/dex.yaml). `admin@tutti.test` ist App-Admin und nach `make seed` in beiden Demo-Gruppen Mitglied, `editor@tutti.test` ist Notenwart in der Stadtkapelle Beispielstadt.

| Befehl | Zweck |
|---|---|
| `make seed` | Demo-Daten anlegen (nur für Entwicklung und Demo): zwei erfundene Gruppen mit Mitgliedern und Instrumenten, Notensätzen mit Besetzung und synthetischen Stimmen, Setlists, Ausleihen, Kaufdaten mit Beleg, Inventar mit Fotos, Wartung, Inventur, Uniformsatz, Vereinskleidung und Freigabe, einem Import zur Prüfung und acht Wochen Statistik |
| `make test` | Tests gegen eine eigene Test-Datenbank (`uv run pytest -n <cpus>` parallel) |
| `make lint` | ruff und Lizenzprüfung aller Abhängigkeiten |
| `make format` | Code formatieren |
| `make api-schema` | OpenAPI-Schema der API neu erzeugen |

Die Tests legen ihre Datenbank aus `template0` an. Sie laufen deshalb auch auf einem alten lokalen Datenverzeichnis, das noch mit dem Debian-Image angelegt wurde und jetzt im Alpine-Image läuft. Die Dev-Datenbank selbst sortiert Text danach unter Umständen anders, `ALTER DATABASE … REFRESH COLLATION VERSION` beseitigt die Warnung. Ein frisches Datenverzeichnis mit `make seed` ist der sichere Weg.

Das Image lässt sich auch lokal bauen und starten, auf ARM64 wie auf x86. Dex ist im Container nicht unter `localhost` erreichbar, ein Login funktioniert dort also nicht:

```bash
docker compose -f compose.yaml -f compose.dev.yaml up -d --build --wait tutti
```

Danach antwortet die App auf <http://127.0.0.1:8001/health>.

Entwickelt wird in einem privaten Repository nach Git Flow (`feature/*` von `develop`, Squash-PR, ein Merge nach `main` ist ein Release). Auf GitHub erscheinen nur `main` und die Releases, jedes als ein Commit.

Echte Noten gehören nicht in dieses Repository, sie sind urheberrechtlich geschützt. Tests arbeiten mit synthetischen PDFs, Beispiele mit erfundenen Vereinen. Neue Abhängigkeiten müssen AGPL-kompatibel sein, `make lint` prüft das gegen [scripts/lint.sh](../scripts/lint.sh).

## Trefferquote der Stimmenerkennung messen

Mit echten Archiv-PDFs (Textebene und Scan) misst `scripts/measure_import.py`, wie gut die Stimmenerkennung trifft:

```sh
uv run python scripts/measure_import.py /pfad/zu/den/pdfs /pfad/zu/soll.csv
```

Die Soll-Tabelle ist eine CSV mit Semikolon und den Spalten `datei;seiten;instrument;nummer`, eine Zeile je erwarteter Stimme (`seiten` wie `1-3` oder `1,2,5`, leer heißt alle Seiten, `instrument` als Name oder Synonym, `nummer` leer ohne Nummer). Das Skript braucht die Datenbank und für Scans Tesseract. Es gibt die Trefferquote je Stimme und je Dateityp aus und trennt sichere von unsicheren Ergebnissen: Ein falsches, aber als unsicher gemeldetes Ergebnis fängt die Prüfmaske ab, ein falsches, das sicher aussah, muss nachgebessert werden. **PDFs und Tabelle gehören nie ins Repo.**

## Lasttest

`loadtest/run.sh` (oder `make loadtest`) startet einen eigenen Stack mit erfundenen Gruppen, mehreren Instanzen hinter einem Load-Balancer, Dex und Locust und misst ihn in Runden mit 1, 2 und 4 Instanzen. Er braucht Docker und läuft auf amd64 und arm64, nie gegen eine echte Installation. Aufbau, Optionen und Ergebnisse stehen in [loadtest/README.md](../loadtest/README.md).

## Screenshots

Die Bilder unter `docs/screenshots/` (README und Website) entstehen aus dem Demo-Seed, nie von Hand:

```sh
make screenshots                      # alle Motive
make screenshots ARGS="--only noten"  # einzelne Motive
```

Das Skript `scripts/screenshots.py` legt eine Wegwerf-Datenbank auf dem Postgres aus `TEST_DATABASE_URL` an (oder `--database-url`, `DATABASE_URL` wird nie benutzt), seedet die erfundenen Gruppen, startet die App und nimmt jedes Motiv hell und dunkel auf. Voraussetzungen: uv und ein vorhandenes Chromium (Pfad in `CHROMIUM`, sonst auf dem `PATH` oder unter `PLAYWRIGHT_BROWSERS_PATH`), Playwright selbst kommt über die Gruppe `screenshots`. Die Motive stehen in `MOTIFS`, ein neues Motiv braucht dort einen Eintrag und das Bild. Wer eine abgebildete Seite oder die Seitenleiste ändert, nimmt die Bilder im selben PR neu auf.

## Tests

Tests laufen gegen Postgres: `TEST_DATABASE_URL` (im Sitzungs-Container gesetzt), sonst die Datenbank aus
`make dev`. Jeder xdist-Worker bekommt eine eigene Datenbank (`<name>_gw0` …), jeder Test eine Transaktion, die
zurückgerollt wird. Tesseract fehlt im Sitzungs-Container, dort prüft ein Ersatz-Leser die Logik, die Tests mit
dem echten Programm werden übersprungen.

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
