# MCP-Server für KI-Assistenten

Der MCP-Server lässt KI-Assistenten mit Tutti arbeiten: Noten und Setlists suchen, Ausleihen verbuchen, das Inventar abfragen, Wartungen eintragen. Er spricht das [Model Context Protocol](https://modelcontextprotocol.io) und ist **optional**. Ohne ihn ändert sich nichts an der Installation.

Er läuft im selben Image wie die App, in einem eigenen Container (`sh scripts/start.sh mcp`, gestartet wird `python -m tutti.mcp_server`). Er braucht dieselbe Umgebung wie die App (Datenbank, Speicher, `SECRET_KEY` und so weiter), führt aber keine Migrationen aus und startet keinen Import-Worker. Nur `OIDC_CLIENT_SECRET` braucht er nicht: Er meldet niemanden beim Anbieter an, die Variable darf fehlen, und ein gesetzter Wert wird verworfen. Der Dienst `mcp` der `compose.yaml` setzt sie deshalb leer, damit das Secret gar nicht erst in seinem Container steht. `OIDC_ISSUER` und `OIDC_CLIENT_ID` bleiben Pflicht, sie sind kein Geheimnis.

Der Server meldet **nicht** über den Anmeldeanbieter an. Der Betreiber legt in der Umgebung fest, wer ihn mit welchen Rechten nutzt (siehe [Rechte](#rechte)). Ein Gateway wie LiteLLM kann ein Token an viele Benutzer verteilen. Lesen und Schreiben sind möglich.

## Einrichten

1. `.env.mcp.example` nach `.env.mcp` kopieren und die Clients eintragen (Namen, Gruppen, Rechte). Hier steht kein Geheimnis.
2. Pro Client ein Token erzeugen (`openssl rand -hex 32`) und in `.env.mcp.local` als `MCP_<NAME>_TOKEN=…` eintragen. Die Datei landet nicht in Git.
3. Den Dienst über das Profil `mcp` starten:

   ```bash
   docker compose --profile mcp up -d
   ```

4. Einen Reverse-Proxy mit TLS davorsetzen, zum Beispiel unter `https://mcp.example.org`. Der Container hört auf Port `8000` und veröffentlicht keinen Port. Der Proxy muss nur zwei Pfade weitergeben:

   | Pfad | Zweck |
   |---|---|
   | `/mcp` | MCP über Streamable HTTP (zustandslos, Antworten als JSON), verlangt `Authorization: Bearer <token>` |
   | `/health` | Gesundheitsprüfung ohne Token, prüft die Datenbank (`200`, sonst `503`) |

Jede andere Anfrage ohne gültiges Token bekommt `401`. Ist die Konfiguration falsch, beendet sich der Container mit Exit-Code `78` und nennt in der Meldung die Variable, nie das Token.

## Variablen

`MCP_CLIENTS` nennt die Clients, jeder hat vier Variablen. `<NAME>` ist der Name in Großbuchstaben, `-` wird `_` (Client `kasse-assistent` hat `MCP_KASSE_ASSISTENT_TOKEN`).

| Variable | Bedeutung |
|---|---|
| `MCP_CLIENTS` | Namen der Clients, kommagetrennt. Erlaubt sind `a-z`, `0-9` und `-`, höchstens 32 Zeichen. Pflicht |
| `MCP_<NAME>_TOKEN` | Bearer-Token des Clients. **Secret**, nur in `.env.mcp.local`. Mindestens 32 Zeichen, pro Client ein eigenes, erzeugen mit `openssl rand -hex 32` |
| `MCP_<NAME>_GROUPS` | Gruppen, die der Client erreicht: Slugs kommagetrennt oder `*` für alle Gruppen |
| `MCP_<NAME>_RIGHTS` | Rechte des Clients: Standardrollen (`member`, `editor`, `inventar`, `board`) und einzelne Berechtigungen wie `noten.lesen`, kommagetrennt. Sie addieren sich wie die Rollen eines Mitglieds |
| `MCP_<NAME>_DISPLAY_NAME` | Optional: Name im Protokoll der Objekte, die der Client ändert. Standard `KI-Assistent <name>` |

`.env.mcp.example` ist die Vorlage für `.env.mcp`. Auch in der [Konfiguration](konfiguration.md#mcp-server) aufgeführt.

## Rechte

Die Tools rufen die [API](api/README.md) (`/api/v1/g/<slug>/…`) im eigenen Prozess mit den Gruppen und Berechtigungen des Clients auf. Alle Prüfungen der API gelten unverändert:

- Eine Gruppe, die der Client nicht erreicht, antwortet wie eine unbekannte Gruppe mit `404`.
- Ohne die nötige Berechtigung antwortet die API mit `403`.
- Ein Konto im Zustand „nur lesen“ lehnt Schreiben ab, ein Konto „zur Löschung“ antwortet mit `404`.
- Routen außerhalb einer Gruppe (`/me`, Konten, Kurzlinks) sind geschlossen.

Jeder Client hat einen Dienstbenutzer (`oidc_subject` `mcp:<name>`), der im Protokoll als Akteur steht. Er ist kein Mitglied, wird nie bei „Mitglied aufnehmen“ angeboten, und ein Login des Anbieters mit so einem Subject wird abgelehnt.

Empfehlung: so wenig Rechte wie nötig. Die Standardrolle `board` enthält `gruppe.rollen` und `gruppe.verwalten`, der Client könnte über `call_api` Mitglieder aufnehmen und Rollen vergeben. Für Fragen und Ausleihen reichen meist `member` oder einzelne Berechtigungen wie `noten.lesen`. Besonders `board` zusammen mit `GROUPS=*` gibt dem Token die Verwaltung aller Gruppen der Instanz. Mehr zu den Rollen unter [Rollen und Rechte](rollen-und-rechte.md).

`GROUPS` legt fest, in welchen Gruppen der Client handelt. Was eine dieser Gruppen über Partnergruppen desselben Kontos weiß, sieht er wie ein Mitglied mit denselben Rechten: den Namen der Gruppe, die einen Gegenstand freigegeben hat, die Freigaben und mit `board` die Personen, die zur Aufnahme bereitstehen.

## Tools

Wo ein Tool ein `group` erwartet, darf es fehlen, wenn der Client genau eine Gruppe erreicht.

| Tool | Zweck |
|---|---|
| `list_groups` | Gruppen des Clients mit eingeschalteten Modulen und seinen Berechtigungen, der Einstieg |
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

Der Assistent soll nicht raten: Passen die Quellen nicht eindeutig zur Ausgabe, lässt er das Feld leer. Eine Bearbeitung kann trotzdem falsch sein, im Protokoll des Notensatzes steht jede Änderung unter dem Namen des Clients.

Neue Routen der API erreicht `call_api` ohne weitere Änderung. Dateien werden nicht übertragen: Uploads sind nicht möglich, Downloads liefern keine Datei.

## Beispiele

### Gateway (Beispiel mit LiteLLM)

Ein MCP-Gateway nimmt die Anfragen vieler Benutzer entgegen und reicht sie mit einem festen Token an Tutti weiter. Die Rechte des Tokens gelten dann für alle, die über das Gateway kommen. Sinngemäß braucht das Gateway zwei Angaben:

- die Adresse des MCP-Servers: `https://mcp.example.org/mcp` (Transport Streamable HTTP)
- den Header `Authorization: Bearer <token>` mit dem Token des Clients

Wie das Gateway sie nennt und wo sie eingetragen werden, steht in seiner Dokumentation. Das ist nur eine Skizze, nichts davon ist für eine bestimmte Version geprüft.

### Claude Code

```bash
claude mcp add --transport http tutti https://mcp.example.org/mcp \
  --header "Authorization: Bearer <token>"
```

Danach kann der Assistent zum Beispiel fragen, welche Notensätze der Gruppe `beispielstadt` ausgeliehen sind. Er beginnt mit `list_groups`.

## Token rotieren

1. Neues Token erzeugen (`openssl rand -hex 32`) und in `.env.mcp.local` unter `MCP_<NAME>_TOKEN` eintragen.
2. Den Container `mcp` neu starten (`docker compose --profile mcp up -d`).
3. Gateway oder Clients mit dem neuen Token versorgen.
4. Prüfen: Eine Anfrage mit dem neuen Token klappt, mit dem alten kommt `401`.

Das alte Token gilt ab dem Neustart nicht mehr. Mehrere Tokens gleichzeitig gibt es nur als getrennte Clients: Für einen Wechsel ohne Unterbrechung einen neuen Client anlegen, umstellen und den alten entfernen.

## Sicherheit und Grenzen

- Ein Token gibt alle Rechte seines Clients. Es gehört in `.env.mcp.local` oder ein Secret-System, nie in Git, einen Chat oder ein Log. Pro Client ein eigenes Token, damit sich eins einzeln widerrufen lässt.
- Den Server nur hinter TLS betreiben, sonst ist das Token im Netz lesbar.
- Der MCP-Server umgeht die Anmeldung über den Anbieter bewusst. Ein im Anbieter entzogenes Recht wirkt hier nicht, nur eine Änderung der Umgebung mit Neustart.
- Schreibende Tools ändern Daten sofort. Alles erscheint im Protokoll unter dem Namen des Clients.
- Nicht möglich: Dateien hoch- oder herunterladen, Konten und Routen außerhalb einer Gruppe.
