# Entwicklung

Voraussetzungen: [uv](https://docs.astral.sh/uv/) und Docker.

```bash
cp .env.example .env
make dev
```

`make dev` startet Postgres und Dex in Docker, führt die Migrationen aus und startet die App auf <http://localhost:8000>. Dex ersetzt lokal PocketID, die Testnutzer und ihre Gruppen stehen in [dev/dex.yaml](../dev/dex.yaml). `admin@tutti.test` ist App-Admin und nach `make seed` in beiden Demo-Gruppen Mitglied, `editor@tutti.test` ist Notenwart in der Stadtkapelle Beispielstadt.

| Befehl | Zweck |
|---|---|
| `make seed` | Demo-Daten anlegen (nur für Entwicklung und Demo): zwei erfundene Gruppen mit Mitgliedern und Instrumenten, Notensätzen mit Besetzung und synthetischen Stimmen, Setlists, Ausleihen, Kaufdaten mit Beleg, Inventar mit Fotos, Wartung, Inventur, Uniformsatz und Freigabe, einem Import zur Prüfung und acht Wochen Statistik |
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
