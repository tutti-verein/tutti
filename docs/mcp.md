# MCP-Server für KI-Assistenten

Der MCP-Server lässt KI-Assistenten mit Tutti arbeiten: Noten und Setlists suchen, Ausleihen verbuchen, das Inventar abfragen, Wartungen eintragen. Er spricht das [Model Context Protocol](https://modelcontextprotocol.io) und ist **optional**. Ohne ihn ändert sich nichts an der Installation.

Er läuft im selben Image wie die App, in einem eigenen Container (`sh scripts/start.sh mcp`, gestartet wird `python -m tutti.mcp_server`). Er braucht dieselbe Umgebung wie die App (Datenbank, Speicher, `SECRET_KEY` und so weiter), führt aber keine Migrationen aus und startet keinen Import-Worker. Nur `OIDC_CLIENT_SECRET` braucht er nicht: Er prüft nur Access-Tokens und meldet niemanden selbst an, die Variable darf fehlen, und ein gesetzter Wert wird verworfen. Der Dienst `mcp` der `compose.yaml` setzt sie deshalb leer, damit das Secret gar nicht erst in seinem Container steht.

**Jeder handelt als er selbst.** Wer einen Assistenten mit Tutti verbindet, meldet sich beim Anmeldeanbieter der Installation an (OAuth 2 mit PKCE, wie in der App). Der Server prüft das Access-Token wie die [API](api-anmelden.md) und arbeitet mit den Gruppen und Rechten dieses Mitglieds. Im Protokoll steht immer das Mitglied, das etwas geändert hat. Ein gemeinsames Token für viele Benutzer gibt es nicht (#457).

## Einrichten

1. Beim Anbieter einen eigenen Client für den MCP-Server anlegen, siehe [Anbieter](#anbieter). Sein Access-Token trägt in `aud` einen eigenen Wert, nicht den der App (`OIDC_API_AUDIENCE`): So öffnet ein Token der App den MCP-Server nicht und umgekehrt.
2. In der `.env` eintragen (kein Geheimnis):

   ```
   MCP_OIDC_AUDIENCE=<aud der Tokens für den MCP-Server>
   # nur wenn nötig:
   # MCP_OIDC_ISSUER=<Aussteller, falls nicht OIDC_ISSUER (Authentik)>
   # MCP_OIDC_SCOPES=openid profile email groups
   # MCP_PUBLIC_URL=https://mcp.example.org/mcp
   ```

3. Den Dienst über das Profil `mcp` starten:

   ```bash
   docker compose --profile mcp up -d
   ```

4. Einen Reverse-Proxy mit TLS davorsetzen. Der Container hört auf Port `8000` und veröffentlicht keinen Port. Ohne `MCP_PUBLIC_URL` gilt `<BASE_URL>/mcp`, der Proxy gibt dann auf dem Host der App diese Pfade an den Container `mcp` weiter:

   | Pfad | Zweck |
   |---|---|
   | `/mcp` | MCP über Streamable HTTP (zustandslos, Antworten als JSON), verlangt `Authorization: Bearer <access-token>` |
   | `/.well-known/oauth-protected-resource/mcp` | Metadaten nach RFC 9728 ohne Token: Adresse des Servers, Anbieter, Scopes. Daraus finden Clients den Weg zur Anmeldung |
   | `/health` | Gesundheitsprüfung ohne Token, prüft die Datenbank (`200`, sonst `503`) |

   Läuft der Server auf einem eigenen Host oder Pfad, steht seine öffentliche Adresse in `MCP_PUBLIC_URL`. Der Pfad der Metadaten folgt ihr (`https://mcp.example.org/mcp` → `https://mcp.example.org/.well-known/oauth-protected-resource/mcp`).

   Der Proxy darf Antworten mit `401` nicht durch eine eigene Fehlerseite ersetzen: Der Header `WWW-Authenticate` der Antwort zeigt dem Client die Metadaten, ohne ihn findet er die Anmeldung nicht.

Eine Anfrage ohne Token bekommt `401` mit `WWW-Authenticate: Bearer resource_metadata="…"`, ein ungültiges, abgelaufenes oder für eine andere Audience ausgestelltes Token zusätzlich `error="invalid_token"`. Ist der Anbieter nicht erreichbar, antwortet der Server mit `503` und `Retry-After` wie die API. Kann die Datenbank den Benutzer gerade nicht nachschlagen, kommt ebenfalls `503`. Fehlt `MCP_OIDC_AUDIENCE`, ist sie dieselbe wie `OIDC_API_AUDIENCE` oder `OIDC_CLIENT_ID` oder passt die Konfiguration nicht zum Anbieter, beendet sich der Container mit Exit-Code `78` und nennt die Variable, nie ihren Wert. `MCP_CLIENTS` und die Tokens `MCP_<NAME>_TOKEN` früherer Versionen werden nicht mehr gelesen, der Start schreibt dazu eine Warnung.

## Variablen

| Variable | Bedeutung |
|---|---|
| `MCP_OIDC_AUDIENCE` | `aud` der Access-Tokens für den MCP-Server (bei PocketID in der Regel die Client-ID des MCP-Clients). Pflicht für den Dienst `mcp`, ein anderer Wert als `OIDC_API_AUDIENCE` |
| `MCP_OIDC_ISSUER` | Aussteller dieser Tokens, falls nicht `OIDC_ISSUER`. Nur bei Authentik (eigene Anwendung auf demselben Host, wie `OIDC_API_ISSUER`) |
| `MCP_OIDC_SCOPES` | Scopes, die die Metadaten den Clients nennen, leer gilt `OIDC_SCOPES`. Bei Entra Pflicht mit einem Scope der eigenen API (`api://…/…`) |
| `MCP_PUBLIC_URL` | Öffentliche Adresse von `/mcp`, falls nicht `<BASE_URL>/mcp` |

Auch in der [Konfiguration](konfiguration.md#mcp-server) aufgeführt. Alle anderen Regeln der Anmeldung gelten wie bei der API: `OIDC_REQUIRED_GROUPS` lässt nur Mitglieder bestimmter Gruppen hinein, `OIDC_ADMIN_GROUPS` macht zum App-Admin, die Kennung kommt aus `sub` (Entra `oid`).

## Anbieter

Die Schritte entsprechen denen der nativen App in [API anmelden](api-anmelden.md), nur mit einem eigenen Client und den Redirect-URIs der MCP-Clients statt `tutti://oauth`. Welche Redirect-URI ein Client braucht, steht in seiner Dokumentation (Claude Code: `http://localhost:<port>/callback` mit festem Port, siehe [Claude Code](#claude-code); ein Gateway nennt seine eigene).

- **PocketID:** einen OIDC-Client `Tutti MCP` anlegen (öffentlich, PKCE), die Redirect-URIs der Clients eintragen und dieselben Gruppen erlauben wie für die App. `MCP_OIDC_AUDIENCE` ist seine Client-ID.
- **Entra ID:** eine eigene App-Registrierung `Tutti MCP`, unter *Eine API verfügbar machen* den Anwendungs-ID-URI `api://<client-id>` und einen Scope (zum Beispiel `mcp`) anlegen. Die Clients bekommen diesen Scope unter *API-Berechtigungen*, die Redirect-URIs stehen an der Plattform *Mobil- und Desktopanwendungen*. `MCP_OIDC_AUDIENCE` ist die Client-ID (GUID) dieser Registrierung, `MCP_OIDC_SCOPES` enthält `api://<client-id>/mcp`, sonst stellt Entra Tokens für Microsoft Graph aus und der Start bricht ab.
- **Authentik:** ein eigener Provider (öffentlich, PKCE, derselbe Signierschlüssel) mit eigener Anwendung, `MCP_OIDC_ISSUER` ist ihr Aussteller `https://<host>/application/o/<slug>/`, `MCP_OIDC_AUDIENCE` ihre Client-ID.
- **Authelia:** ein eigener Client in `identity_providers.oidc.clients` (`public: true`, `require_pkce: true`), `MCP_OIDC_AUDIENCE` ist seine `client_id`. Nicht abschließend geprüft.

Ob ein Client sich selbst beim Anbieter registrieren kann (Dynamic Client Registration), hängt vom Anbieter ab. Ohne diese Möglichkeit bekommt der Client die Client-ID des vorab angelegten Clients.

## Rechte

Die Tools rufen die [API](api/README.md) (`/api/v1/g/<slug>/…`) im eigenen Prozess als das angemeldete Mitglied auf. Alle Prüfungen der API gelten unverändert:

- Eine Gruppe, in der das Mitglied nicht ist, antwortet wie eine unbekannte Gruppe mit `404`. Der App-Admin erreicht wie in der App jede Gruppe.
- Ohne die nötige Berechtigung antwortet die API mit `403`.
- Ein Konto im Zustand „nur lesen“ lehnt Schreiben ab, ein Konto „zur Löschung“ antwortet mit `404`.
- Routen außerhalb einer Gruppe (Konten, Kurzlinks) sind geschlossen, `list_groups` liest nur die eigenen Gruppen.

Rechte kommen aus der Datenbank der App. Ein in der App entzogenes Recht wirkt beim nächsten Aufruf, eine im Anbieter entzogene Zulassung (`OIDC_REQUIRED_GROUPS`) spätestens mit dem Ablauf des Access-Tokens. Wer sich zum ersten Mal über einen Assistenten anmeldet, wird wie beim ersten Login angelegt, ohne Gruppe.

Dienstbenutzer früherer Versionen (`oidc_subject` `mcp:<name>`) bleiben in der Datenbank, damit ältere Einträge im Protokoll ihren Namen behalten. Neue entstehen nicht mehr, und ein Login mit so einem Subject wird weiter abgelehnt.

## Tools

Wo ein Tool ein `group` erwartet, darf es fehlen, wenn das Mitglied genau eine Gruppe hat.

| Tool | Zweck |
|---|---|
| `list_groups` | Name des Mitglieds und seine Gruppen mit Rolle, eingeschalteten Modulen und Berechtigungen, der Einstieg |
| `search_score_sets` | Notensätze suchen (tippfehlertolerant) |
| `get_score_set` | Ein Notensatz mit Stimmen, Kommentaren, Besetzung und Ausleihe |
| `update_score_set` | Angaben eines Notensatzes eintragen oder korrigieren: Titel, Komponist, Arrangeur, Verlag, Genre, GEMA-Werknummer, Dauer, Tempo, Taktart, Tonart, Schwierigkeit, Tags, Archivnummer, Lagerort. Nur übergebene Felder ändern sich, leerer Text löscht. Die Werkangaben gelten für alle Notensätze desselben Stücks im Konto, Kaufdaten bleiben unverändert (braucht `noten.schreiben`) |
| `list_setlists` | Setlists einer Gruppe |
| `get_setlist` | Eine Setlist mit ihren Stücken |
| `list_loans` | Offene (oder zurückgegebene) Ausleihen von Notensätzen und Inventar |
| `lend` | Notensatz oder Inventargegenstand ausleihen |
| `extend_loan` | Rückgabedatum einer offenen Ausleihe ändern |
| `return_loan` | Ausleihe zurücknehmen |
| `search_inventory` | Inventar durchsuchen, auch geteilte Gegenstände anderer Gruppen |
| `get_inventory_item` | Ein Gegenstand mit Zustand, Ausleihe, nächster Prüfung und Teilen eines Satzes |
| `list_maintenance` | Fällige und überfällige Prüfungen, Gegenstände in Reparatur, Kosten des Jahres |
| `record_maintenance` | Wartung, Reparatur oder Prüfung eintragen |
| `update_maintenance` | Einen Wartungseintrag ändern, etwa eine Reparatur abschließen |
| `get_statistics` | Statistik einer Gruppe (braucht `gruppe.verwalten`) |
| `describe_api` | Routen der API unterhalb einer Gruppe mit Methode, Pfad, Parametern und JSON-Schema |
| `call_api` | Jede JSON-Route unterhalb einer Gruppe aufrufen, der Weg zu allem, was kein eigenes Tool hat |

### Angaben recherchieren

Tutti selbst geht nicht ins Internet. Die Recherche macht der Assistent mit seiner eigenen Websuche (zum Beispiel Claude Code oder claude.ai), Tutti liefert Lesen, Eintragen und eine Anleitung:

- Der Prompt `research_score_set` (Argumente `score_set`: UUID oder Titel, optional `group`) gibt dem Assistenten die Schritte vor: Notensatz lesen, mit Titel, Komponist und Arrangeur suchen (Verlagsseite der Ausgabe für Dauer, Schwierigkeit und Genre, GEMA-Repertoiresuche für die Werknummer, Aufnahmen nur als letzter Hinweis auf die Dauer), Funde mit Quellen als Tabelle zeigen, nach Rückfrage mit `update_score_set` eintragen. In Claude Code heißt er `/mcp__<server>__research_score_set`.
- Clients ohne Prompts (etwa hinter einem Gateway) finden dieselbe Anleitung in der Beschreibung von `update_score_set`, es reicht dann eine Bitte wie „Recherchiere Dauer und GEMA-Nummer von …“.

Der Assistent soll nicht raten: Passen die Quellen nicht eindeutig zur Ausgabe, lässt er das Feld leer. Eine Bearbeitung kann trotzdem falsch sein, im Protokoll des Notensatzes steht jede Änderung unter dem Namen des Mitglieds.

Neue Routen der API erreicht `call_api` ohne weitere Änderung. Dateien werden nicht übertragen: Uploads sind nicht möglich, Downloads liefern keine Datei.

## Beispiele

### Claude Code

```bash
claude mcp add --transport http tutti https://noten.example.org/mcp
```

Danach in Claude Code `/mcp` aufrufen und bei `tutti` die Anmeldung starten, der Browser öffnet die Anmeldung des Anbieters. Kann der Anbieter Clients nicht selbst registrieren, bekommt Claude Code die Client-ID des MCP-Clients und einen festen Port für die Rückleitung, die als `http://localhost:<port>/callback` beim Anbieter eingetragen ist (je nach Version `--client-id <client-id> --callback-port <port>` beim `claude mcp add`). Der Assistent beginnt mit `list_groups`.

### Gateway (Beispiel mit LiteLLM)

Ein MCP-Gateway bündelt mehrere MCP-Server für viele Benutzer. Mit Tutti muss es OAuth je Benutzer durchreichen: Jeder meldet sich einmal über das Gateway beim Anbieter der Installation an, das Gateway speichert sein Token und sendet es bei jedem Aufruf mit. Ein festes Token im Gateway gibt es nicht. Sinngemäß braucht das Gateway:

- die Adresse des MCP-Servers, zum Beispiel `https://noten.example.org/mcp` (Transport Streamable HTTP)
- Anmeldung per OAuth 2 mit Authorization Code je Benutzer (bei LiteLLM `auth_type: oauth2` mit dem Ablauf `authorization_code`)
- die Client-ID des MCP-Clients beim Anbieter und die Scopes aus `MCP_OIDC_SCOPES`; die Redirect-URI des Gateways steht beim Anbieter am MCP-Client

Wie das Gateway die Angaben nennt und wo sie eingetragen werden, steht in seiner Dokumentation. Das ist nur eine Skizze, nichts davon ist für eine bestimmte Version geprüft. Ein Gateway, das nur feste Tokens kennt, kann Tutti nicht anbinden.

## Sicherheit und Grenzen

- Der Server nimmt nur Access-Tokens des Anbieters mit der eigenen Audience an, auch mit `DEMO_MODE` keine Demo-Tokens. Es gibt kein Token, das der Betreiber verteilt oder rotiert, und keine Rechte aus der Umgebung.
- Den Server nur hinter TLS betreiben, sonst ist das Token im Netz lesbar.
- Schreibende Tools ändern Daten sofort. Alles erscheint im Protokoll unter dem Namen des Mitglieds, das angemeldet ist.
- Nicht möglich: Dateien hoch- oder herunterladen, Konten und Routen außerhalb einer Gruppe.
