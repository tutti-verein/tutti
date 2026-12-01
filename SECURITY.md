# Sicherheit

## Lücke melden

Bitte Sicherheitslücken **nicht** als öffentliches Issue melden. Der Weg ist die vertrauliche Meldung über GitHub:
Reiter „Security“ → „Report a vulnerability“
([direkt zum Formular](https://github.com/tutti-verein/tutti/security/advisories/new)).

Hilfreich sind:

- betroffene Version (Seitenleiste → „Was ist neu“, oder `GET /api/v1/server`),
- Schritte zum Nachstellen, gern als kurzes Skript oder `curl`-Aufruf,
- was ein Angreifer damit erreicht (fremde Gruppe lesen, Rechte erweitern, Dateien lesen …),
- ob die Lücke schon anderswo bekannt ist.

Bitte keine echten Daten von Mitgliedern oder echte Noten anhängen, eine Testinstallation mit erfundenen Daten reicht
(`make seed` legt welche an).

## Was passiert danach

Tutti ist ein Projekt einer Privatperson ohne feste Bereitschaft. Eine Eingangsbestätigung kommt in der Regel
innerhalb einer Woche. Die Behebung erscheint als normales Release (`YYYY.MM.N`), die Meldung wird danach
veröffentlicht, auf Wunsch mit Nennung.

## Unterstützte Versionen

Nur das jeweils neueste Release bekommt Korrekturen. Ein Update ist ein Pull des neuen Images, die Migrationen
laufen beim Start (siehe [Betrieb mit Docker](docs/betrieb.md)).

## Was nicht dazugehört

- Konfiguration einer einzelnen Installation (Reverse-Proxy, IdP, offene Ports). Hinweise dazu stehen in der [Dokumentation](docs/README.md).
- Die Demo unter `demo.tutti-verein.app`: Sie setzt sich jede Nacht zurück und hat bewusst Grenzen für Uploads und
  Speicher. Lücken, die auch eine normale Installation betreffen, bitte trotzdem melden.
