# Aufbau und optionale Komponenten

Diese Seite zeigt auf einen Blick, was Tutti zum Laufen braucht und was sich bei Bedarf dazuschalten lässt. Sie ist eine Übersicht mit Beispielen, die Einzelheiten stehen auf den verlinkten Seiten. Secrets gehören in allen Beispielen in `.env.local`, nie in die `.env`.

## Pflicht

- **App** (Dienst `tutti` der [compose.yaml](../compose.yaml)): die Anwendung selbst, ein Container im Image `tutti`. Siehe [Betrieb mit Docker](betrieb.md).
- **PostgreSQL** (Dienst `db`, Image pgautoupgrade): speichert alle Daten außer den Dateien. Siehe [Betrieb mit Docker](betrieb.md) und [Sicherung und Updates](sicherung-und-updates.md).
- **OIDC-Anbieter** (PocketID, Authentik, Authelia oder Microsoft Entra ID): Tutti speichert keine Passwörter. Siehe [Anmeldung einrichten](anmeldung.md).
- **Reverse-Proxy mit HTTPS**: Die Compose veröffentlicht keinen Port, der Proxy liefert die App unter `BASE_URL` aus. Siehe [Betrieb mit Docker](betrieb.md).

## Optionale Komponenten

| Komponente | Wofür | Ohne sie | Einschalten |
|---|---|---|---|
| Valkey | gemeinsamer Cache und Rate-Limits | Speicher des Prozesses, jede Instanz zählt für sich | in der Compose schon dabei, Abschalten durch Herausnehmen |
| MCP-Server | KI-Assistenten arbeiten mit Tutti | nichts ändert sich | `docker compose --profile mcp up -d` |
| Mehrere Instanzen | Lastverteilung, Ausfallsicherheit | eine Instanz genügt für einen Verein | Profil `scale`, S3-Speicher |
| Metriken | Prometheus-Endpunkt `/metrics` | `/metrics` antwortet `404` | `METRICS_ENABLED=true` |
| KI-Bilderkennung beim Import | Vorschläge für Seiten, die die Texterkennung nicht zuordnet | solche Seiten bleiben „unsicher“ und werden von Hand zugeordnet | `IMPORT_VISION_ENDPOINT` und `IMPORT_VISION_MODEL` |
| Gravatar-Fallback | Profilbild, wenn der Anbieter keines liefert | Initialen | `GRAVATAR_FALLBACK=true` |
| Kalender-Abo | Aufgaben, Schichten, Veranstaltungstage und Sitzungen per geheimem Link im Kalender | ist standardmäßig eingeschaltet, abschaltbar | `CALENDAR_FEEDS_ENABLED=false` schaltet es aus |
| E-Mail-Versand (SMTP-Relay) | E-Mails über einen Relay eurer Wahl, Grundlage für Benachrichtigungen | keine E-Mails, *Verwaltung → Allgemein* erklärt die Variablen | `SMTP_HOST` und `SMTP_FROM_ADDRESS` |

## Valkey

**Wann:** bei mehreren Instanzen, damit Rate-Limits, Schlüssel des Anmeldeanbieters und Berechtigungen gemeinsam gelten. Bei einer Instanz ist er nützlich, aber nicht nötig.

**Ohne:** Jede Instanz zählt und speichert für sich. Auch bei Valkey gilt: Fällt er aus, arbeitet die App mit dem Speicher des Prozesses weiter, nichts Wichtiges liegt darin.

**Einschalten:** Der Dienst `valkey` ist in der Beispiel-Compose enthalten und braucht nichts weiter: `VALKEY_URL` ist dort `valkey://valkey:6379/0`, der Dienst hängt nur im internen Netz des Stacks und hat kein Passwort. Ein eigener Valkey außerhalb des Stacks wird so eingetragen:

```bash
# .env
VALKEY_URL=valkey://valkey.example.org:6379/0
# .env.local
VALKEY_PASSWORD=<passwort>
```

**Weglassen:** Ein leerer Wert in der `.env` genügt in der Compose nicht, denn dort greift dann der Standard `valkey://valkey:6379/0`. Den Dienst `valkey` und die Zeile `VALKEY_URL` unter `environment` der `compose.yaml` herausnehmen, dann bleibt `VALKEY_URL` im Container leer. Außerhalb der Compose reicht eine leere Variable.

Mehr: [Konfiguration](konfiguration.md), [Mehrere Instanzen](betrieb.md#mehrere-instanzen), [Updates von Valkey](sicherung-und-updates.md#valkey).

## MCP-Server

**Wann:** wenn ein KI-Assistent Noten und Setlists suchen, Ausleihen verbuchen oder Angaben eines Notensatzes recherchieren und eintragen soll (Tool `update_score_set`, Prompt `research_score_set`).

**Ohne:** Nichts ändert sich. Der Server braucht kein `OIDC_CLIENT_SECRET`, er prüft nur die Access-Tokens der Mitglieder. Jeder meldet sich beim Anbieter an und handelt mit seinen eigenen Rechten, im Protokoll steht das Mitglied.

**Einschalten:**

```bash
# Beim Anbieter einen eigenen Client für den MCP-Server anlegen (öffentlich, PKCE), dann in der .env:
#   MCP_OIDC_AUDIENCE=<aud seiner Tokens, z. B. die Adresse des Servers bei PocketID mit API>
#   MCP_OIDC_CLIENT_ID=<Client-ID von „Tutti MCP“, schaltet den Abschnitt im Profil ein>
docker compose --profile mcp up -d
```

Dahinter gehört ein Reverse-Proxy mit TLS, der `/mcp` und `/.well-known/oauth-protected-resource/mcp` an den Container gibt (bei Entra ID [zwei Pfade mehr](mcp.md#einrichten)). Im [Helm-Chart](../deploy/helm/README.md#mcp-server-für-ki-assistenten) schaltet ihn `mcp.enabled` ein, samt den Pfaden im Ingress. Mehr: [MCP-Server](mcp.md).

## Mehrere Instanzen

**Wann:** für Betrieb hinter einem Lastverteiler oder wenn keine Instanz an einem Server hängen soll. Für einen Verein auf einem eigenen Server nicht nötig.

**Ohne:** Eine Instanz führt Migrationen und Import-Worker selbst aus und legt Dateien unter `/data` ab.

**Einschalten:** Die Dateien liegen dann in einem S3-Bucket, die Migrationen laufen einmal vor dem Rollout, Import, Erinnerungen, Mails und Kartei-Abgleich in eigenen Workern. Ein Valkey ist dabei empfohlen.

```bash
# .env
STORAGE_BACKEND=s3
S3_BUCKET=tutti
S3_ENDPOINT_URL=https://s3.example.org
S3_ACCESS_KEY_ID=<zugangs-id>
MIGRATE_ON_START=false
IMPORT_WORKER=false
# .env.local
S3_SECRET_ACCESS_KEY=<geheimer-schluessel>
```

```bash
docker compose --profile scale run --rm migrate
docker compose --profile scale up -d --scale tutti=3 --scale worker=2
```

Mehr: [Mehrere Instanzen](betrieb.md#mehrere-instanzen).

## Metriken

**Wann:** wenn Prometheus die App überwachen soll (Anfragen, Datenbank-Pool, Import-Warteschlange).

**Ohne:** `/metrics` antwortet `404`.

**Einschalten:** Der Pfad gehört nicht ins Internet, der Reverse-Proxy beantwortet ihn von außen mit `404`.

```bash
# .env
METRICS_ENABLED=true
# .env.local, optional
METRICS_TOKEN=<token>
```

Mehr: [Metriken und Logs](metriken-und-logs.md).

## KI-Bilderkennung beim Import

**Wann:** wenn der Import-Assistent Seiten, die er per Textebene und Tesseract nicht zuordnen kann, zusätzlich einem Modell zeigen soll.

**Ohne:** Solche Seiten bleiben „unsicher“ und werden in der Prüfmaske von Hand zugeordnet. Mit Bilderkennung ist das Ergebnis nur ein Vorschlag, den die Prüfmaske weiter als unsicher markiert.

**Datenschutz:** Der obere Seitenbereich dieser Seiten verlässt den Server und geht an den eingetragenen Endpunkt. Am besten ein Endpunkt, den ihr selbst betreibt; Tutti bringt keinen Anbieter mit.

**Einschalten:** Ein OpenAI-kompatibler Chat-Endpunkt:

```bash
# .env
IMPORT_VISION_ENDPOINT=https://llm.example.org/v1
IMPORT_VISION_MODEL=<modellname>
# .env.local
IMPORT_VISION_API_KEY=<schluessel>
```

Mehr: [Datenschutz beim Bild-Fallback](profilbilder.md#datenschutz-beim-bild-fallback), [Konfiguration](konfiguration.md).

## E-Mail-Versand (SMTP-Relay)

**Wann:** wenn Tutti E-Mails verschicken soll. Damit verschickt der Ausschuss Tagesordnungen, Protokolle und Erinnerungen, bei Auslagen (#699) bekommen Kassier und Mitglied Bescheid, und Spender ihre Zuwendungsbestätigung (#700).

**Ohne:** Tutti verschickt keine E-Mails, der Stand einer Auslage steht nur auf den Seiten, Zuwendungsbestätigungen lädt der Kassier herunter. Der Abschnitt „E-Mail“ unter *Verwaltung → Allgemein* erklärt dann die Variablen. Tutti bringt keinen Mailserver mit.

**Einschalten:** Ein Relay eurer Wahl (eigener Mailserver, Mailanbieter oder Versanddienst):

```bash
# .env
SMTP_HOST=smtp.example.org
SMTP_USER=tutti@example.org
SMTP_FROM_ADDRESS=tutti@example.org
# .env.local
SMTP_PASSWORD=<passwort>
```

Danach unter *Verwaltung → Allgemein* eine Test-E-Mail senden oder `docker compose exec tutti python -m tutti.mail test <adresse>` aufrufen.

Mehr: [E-Mail-Versand](konfiguration.md#e-mail-versand).

## Gravatar-Fallback

**Wann:** wenn der Anmeldeanbieter keine Profilbilder liefert (Microsoft Entra ID nie).

**Ohne:** Mitglieder ohne Bild des Anbieters zeigen ihre Initialen.

**Datenschutz:** Gravatar erfährt bei jedem Login den Hash der E-Mail-Adresse und die Adresse des Servers, das gehört in die Datenschutzerklärung.

**Einschalten:**

```bash
# .env
GRAVATAR_FALLBACK=true
```

Mehr: [Profilbilder von Gravatar](profilbilder.md#profilbilder-von-gravatar).

## Kalender-Abo

**Wann:** Mitglieder wollen ihre Aufgaben, Schichten, Veranstaltungstage und Ausschusssitzungen im Kalender ihres Telefons sehen.

**Ohne:** Der Abschnitt im Profil und die Seite *Mein Profil → Kalender-Abo* verschwinden, der Feed `/calendar/<token>.ics` und die API `/api/v1/me/calendar` antworten `404`. Gespeicherte Links bleiben und gehen wieder, wenn die Funktion eingeschaltet wird.

**Hinweis:** Das Token steht im Zugriffslog des Reverse-Proxys, siehe [Kalender-Abo](betrieb.md#kalender-abo).

**Ausschalten:**

```bash
# .env
CALENDAR_FEEDS_ENABLED=false
```
