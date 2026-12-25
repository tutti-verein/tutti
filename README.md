<p align="center">
  <img src="src/tutti/static/icons/petrol/icon-512.png" alt="Tutti-Logo: drei aufgefächerte Notenblätter mit Violinschlüssel" width="160">
</p>

# Tutti: Vereinsverwaltung

> [!WARNING]
> **Beta:** Alle geplanten Module sind da und werden noch erprobt, die Apps für iPhone, iPad und Android folgen. Die API unter `/api/v1` wird nur noch erweitert, Updates übernehmen vorhandene Daten. Oberfläche und Einstellungen können sich noch ändern. Vor jedem Update [sichern](docs/sicherung-und-updates.md) und die Änderungen des Release lesen. Fehler und Wünsche bitte als Issue melden.

Tutti ist die selbst gehostete Vereinsverwaltung für Musikvereine. Noten, Setlists, Inventar, Mitglieder, Veranstaltungen, Sitzungen und Buchhaltung eines Vereins liegen an einer Stelle, auf dem eigenen Server und ohne Tracking. Mitglieder finden ihre Stimmen im Browser, Apps für iPhone, iPad und Android sind in Vorbereitung. Der Vorstand verwaltet Gruppen, Rollen und Bestand.

**[Website](https://tutti-verein.app/)** · **[Dokumentation](https://tutti-verein.app/docs/)** · **[Selbst hosten](https://tutti-verein.app/selbst-hosten/)** · **[Neuigkeiten](https://tutti-verein.app/neuigkeiten/)**

| Hell | Dunkel |
|---|---|
| ![Notenübersicht, hell](docs/screenshots/noten-desktop-hell.png) | ![Notenübersicht, dunkel](docs/screenshots/noten-desktop-dunkel.png) |

## Was Tutti kann

- **Noten:** Notensätze mit PDF-Stimmen und Besetzung, Suche mit Tippfehlertoleranz, Ausleihe, Etiketten mit QR-Code
- **Setlists:** Reihenfolge per Drag-and-Drop, A4-Druckansicht im Design der Gruppe, GEMA-Musikfolge und öffentlicher Link
- **Meine Mappe:** die Stimmen der eigenen Instrumente einer Setlist als ein PDF
- **Import:** PDFs hochladen, die Stimmen werden erkannt und zugeordnet, vorhandene Bestände kommen aus CSV oder Excel
- **Inventar:** Instrumente, Bekleidung und Technik mit Etiketten, Ausgabe und Rückgabe per Scan, Wartung und Inventur
- **Organisation:** Projekte und Veranstaltungen mit Aufgaben, Schichtplan, Helfern, Mitbringliste und Kassen
- **Ausschuss:** Sitzungen mit Tagesordnung, Protokoll, Beschlüssen und Unterschriften, dazu Satzung und Wahlen
- **Mitgliederverwaltung:** Stammblätter, Zeiträume, Beiträge mit SEPA-Lastschrift, Ehrungen und Jubiläen, Import vorhandener Listen, Auskunft und Löschfristen
- **Buchhaltung:** Belege, Buchungen, Budgets, Auslagen, Spenden und Kassenprüfung nach Geschäftsjahren
- **Kalender-Abo:** eigene Aufgaben, Schichten und Veranstaltungstage per geheimem Link in Apple, Google oder Outlook Kalender, abschaltbar mit `CALENDAR_FEEDS_ENABLED`
- **Verein und Rechte:** mehrere Gruppen in einer Installation, Rollen wie Vorstand, Notenwart, Mitgliederwart und Kassier, Anmeldung über den eigenen OIDC-Anbieter
- **Apps:** eine dokumentierte JSON-API unter `/api/v1` für die nativen Apps, die in Vorbereitung sind

Alle Funktionen stehen auf der [Website](https://tutti-verein.app/funktionen/), im Einzelnen in [docs/funktionen.md](docs/funktionen.md).

## Selbst hosten

Eine Installation gehört zu einem Verein. Tutti läuft mit Docker Compose auf `linux/amd64` und `linux/arm64`, das Image heißt `ghcr.io/tutti-verein/tutti`. Gebraucht werden ein Server mit Docker, eine Domain mit HTTPS und ein OIDC-Anbieter wie PocketID, Authentik, Authelia oder Microsoft Entra ID.

Die Schritte stehen auf der Website unter [Selbst hosten](https://tutti-verein.app/selbst-hosten/). Die Anleitungen liegen auch in diesem Repository:

- [Betrieb mit Docker](docs/betrieb.md): Stack, Secrets, mehrere Instanzen
- [Aufbau und optionale Komponenten](docs/komponenten.md): Valkey, MCP-Server für KI-Assistenten, mehrere Instanzen mit S3, Metriken, Bilderkennung
- [Sicherung und Updates](docs/sicherung-und-updates.md): Sicherung, Zurückspielen, Updates
- [Konfiguration](docs/konfiguration.md): alle Umgebungsvariablen
- [Anmeldung einrichten](docs/anmeldung.md): PocketID, Microsoft Entra ID, Authentik, Authelia
- [Datenschutz für Betreiber](docs/datenschutz.md): Verschlüsselung, Maßnahmen, Löschfristen, Backups, Datenpannen
- [Rollen und Rechte](docs/rollen-und-rechte.md), [Metriken und Logs](docs/metriken-und-logs.md), [Profilbilder und Bild-Fallback](docs/profilbilder.md)
- [API](docs/api/README.md) für die nativen Apps und [API anmelden](docs/api-anmelden.md)

## Entwicklung

Voraussetzungen sind [uv](https://docs.astral.sh/uv/) und Docker:

```bash
cp .env.example .env
make dev
```

`make dev` startet Postgres und einen lokalen OIDC-Anbieter, führt die Migrationen aus und startet die App auf <http://localhost:8000>. `make seed` legt Demo-Daten an, `make test` und `make lint` prüfen den Stand. Alles Weitere steht in [docs/entwicklung.md](docs/entwicklung.md).

Entwickelt wird in einem privaten Repository. Auf GitHub erscheint jedes Release als ein Commit, die Änderungen stehen in den [Releases](https://github.com/tutti-verein/tutti/releases) und auf der Website unter [Neuigkeiten](https://tutti-verein.app/neuigkeiten/).

## Mitmachen

Fehler, Wünsche und Fragen sind als [Issue](https://github.com/tutti-verein/tutti/issues/new/choose) willkommen. Pull Requests werden zurzeit nicht angenommen, warum, steht in [CONTRIBUTING.md](CONTRIBUTING.md). Sicherheitslücken bitte vertraulich melden, siehe [SECURITY.md](SECURITY.md).

## Lizenz

Tutti steht unter der [AGPL-3.0-or-later](LICENSE). Die API-Beschreibung unter `docs/api/` steht zusätzlich unter CC0. Name und Logo sind geschützt, siehe [NOTICE](NOTICE).
