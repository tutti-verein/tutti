# MCP-Server für KI-Assistenten

Der MCP-Server lässt KI-Assistenten mit Tutti arbeiten: Noten und Setlists suchen, Ausleihen verbuchen, das Inventar abfragen, Wartungen eintragen, Veranstaltungen planen. Er spricht das [Model Context Protocol](https://modelcontextprotocol.io) und ist **optional**. Ohne ihn ändert sich nichts an der Installation.

Er läuft im selben Image wie die App, in einem eigenen Container (`sh scripts/start.sh mcp`, gestartet wird `python -m tutti.mcp_server`). Er braucht dieselbe Umgebung wie die App (Datenbank, Speicher, `SECRET_KEY` und so weiter), führt aber keine Migrationen aus und startet keinen Import-Worker. Nur `OIDC_CLIENT_SECRET` braucht er nicht: Er prüft nur Access-Tokens und meldet niemanden selbst an, die Variable darf fehlen, und ein gesetzter Wert wird verworfen. Der Dienst `mcp` der `compose.yaml` setzt sie deshalb leer, damit das Secret gar nicht erst in seinem Container steht.

**Jeder handelt als er selbst.** Wer einen Assistenten mit Tutti verbindet, meldet sich beim Anmeldeanbieter der Installation an (OAuth 2 mit PKCE, wie in der App). Der Server prüft das Access-Token wie die [API](api-anmelden.md) und arbeitet mit den Gruppen und Rechten dieses Mitglieds. Im Protokoll steht immer das Mitglied, das etwas geändert hat. Ein gemeinsames Token für viele Benutzer gibt es nicht (#457).

## Einrichten

1. Beim Anbieter einen eigenen Client für den MCP-Server anlegen, siehe [Anbieter](#anbieter). Sein Access-Token trägt in `aud` einen eigenen Wert, nicht den der App (`OIDC_API_AUDIENCE`): So öffnet ein Token der App den MCP-Server nicht und umgekehrt.
2. In der `.env` eintragen (kein Geheimnis):

   ```
   MCP_OIDC_AUDIENCE=<aud der Tokens für den MCP-Server>
   # nur wenn nötig:
   # MCP_OIDC_ISSUER=<Aussteller, falls nicht OIDC_ISSUER (Authentik)>
   # MCP_OIDC_SCOPES=<je Anbieter, siehe Anbieter>
   # MCP_PUBLIC_URL=https://mcp.example.org/mcp
   ```

   Damit Mitglieder sich selbst verbinden können, dazu `MCP_OIDC_CLIENT_ID` und `MCP_ASSISTANTS` setzen, siehe [Mitglieder verbinden](#mitglieder-verbinden). Diese beiden und `MCP_PUBLIC_URL` liest auch die App.

3. Den Dienst über das Profil `mcp` starten:

   ```bash
   docker compose --profile mcp up -d
   ```

4. Einen Reverse-Proxy mit TLS davorsetzen (Ausnahme: ein Gateway im internen Netz, siehe [Gateway](#gateway-beispiel-mit-litellm)). Der Container hört auf Port `8000` und veröffentlicht keinen Port. Ohne `MCP_PUBLIC_URL` gilt `<BASE_URL>/mcp`, der Proxy gibt dann auf dem Host der App diese Pfade an den Container `mcp` weiter:

   | Pfad | Zweck |
   |---|---|
   | `/mcp` | MCP über Streamable HTTP (zustandslos, Antworten als JSON), verlangt `Authorization: Bearer <access-token>` |
   | `/.well-known/oauth-protected-resource/mcp` | Metadaten nach RFC 9728 ohne Token: Adresse des Servers, Anbieter, Scopes. Daraus finden Clients den Weg zur Anmeldung |
   | `/health` | Gesundheitsprüfung ohne Token, prüft die Datenbank (`200`, sonst `503`) |

   Läuft der Server auf einem eigenen Host oder Pfad oder erreichen ihn die Clients nur über ein Gateway, steht die Adresse, unter der sie ihn aufrufen, in `MCP_PUBLIC_URL`. Der Pfad der Metadaten folgt ihr (`https://mcp.example.org/mcp` → `https://mcp.example.org/.well-known/oauth-protected-resource/mcp`).

   Der Proxy darf Antworten mit `401` nicht durch eine eigene Fehlerseite ersetzen: Der Header `WWW-Authenticate` der Antwort zeigt dem Client die Metadaten, ohne ihn findet er die Anmeldung nicht.

Eine Anfrage ohne Token bekommt `401` mit `WWW-Authenticate: Bearer resource_metadata="…"`, ein ungültiges, abgelaufenes oder für eine andere Audience ausgestelltes Token zusätzlich `error="invalid_token"`. Ist der Anbieter nicht erreichbar, antwortet der Server mit `503` und `Retry-After` wie die API. Kann die Datenbank den Benutzer gerade nicht nachschlagen, kommt ebenfalls `503`. Fehlt `MCP_OIDC_AUDIENCE`, ist sie dieselbe wie `OIDC_API_AUDIENCE` oder `OIDC_CLIENT_ID` oder passt die Konfiguration nicht zum Anbieter, beendet sich der Container mit Exit-Code `78` und nennt die Variable, nie ihren Wert. `MCP_CLIENTS` und die Tokens `MCP_<NAME>_TOKEN` früherer Versionen werden nicht mehr gelesen, der Start schreibt dazu eine Warnung.

## Variablen

| Variable | Bedeutung |
|---|---|
| `MCP_OIDC_AUDIENCE` | `aud` der Access-Tokens für den MCP-Server, je nach Anbieter und Weg die Adresse des Servers, eine Client- oder Anwendungs-ID (siehe [Anbieter](#anbieter)). Pflicht für den Dienst `mcp`, ein anderer Wert als `OIDC_API_AUDIENCE` und `OIDC_CLIENT_ID` |
| `MCP_OIDC_ISSUER` | Aussteller dieser Tokens, falls nicht `OIDC_ISSUER`. Nur bei Authentik (eigene Anwendung auf demselben Host, wie `OIDC_API_ISSUER`) |
| `MCP_OIDC_SCOPES` | Scopes, die die Metadaten den Clients nennen, leer gilt `OIDC_SCOPES`. Bei Entra Pflicht mit dem Scope der eigenen API (`https://<host>/mcp/access`; `api://…/…` nur für Clients, die kein `resource` senden, etwa ein Gateway ohne Resource Indicator), bei PocketID mit direkten Clients zusätzlich die Berechtigung der API (`access`) |
| `MCP_PUBLIC_URL` | Adresse, unter der die Clients `/mcp` erreichen, falls nicht `<BASE_URL>/mcp` (hinter einem Gateway im internen Netz dessen interne Adresse) |
| `MCP_OIDC_CLIENT_ID` | Client-ID des öffentlichen Clients „Tutti MCP“ (PocketID) bzw. Anwendungs-ID (Entra ID). Schaltet den Abschnitt der Profilseite ein |
| `MCP_GATEWAY_URL` | Adresse des Servers in einem Gateway, mit dem sich die Mitglieder verbinden (siehe [Gateway](#gateway-beispiel-mit-litellm)). Ersetzt auf der Profilseite Adresse und Client-ID |
| `MCP_ASSISTANTS` | Assistenten mit eingetragener Rücksprungadresse: `claude`, `chatgpt`, `gemini`, `copilot`, `mistral`, `perplexity` (Komma-Liste, unbekannte Schlüssel brechen den Start ab) |

Auch in der [Konfiguration](konfiguration.md#mcp-server) aufgeführt. Alle anderen Regeln der Anmeldung gelten wie bei der API: `OIDC_REQUIRED_GROUPS` lässt nur Mitglieder bestimmter Gruppen hinein, `OIDC_ADMIN_GROUPS` macht zum App-Admin, die Kennung kommt aus `sub` (Entra `oid`).

## Mitglieder verbinden

Die Profilseite hat den Abschnitt „KI-Assistent verbinden“, sobald `MCP_OIDC_CLIENT_ID` oder `MCP_GATEWAY_URL` gesetzt ist. Er zeigt die Serveradresse (`MCP_PUBLIC_URL`, leer: `<BASE_URL>/mcp`; hinter einem Gateway `MCP_GATEWAY_URL`) und die Client-ID (nicht hinter einem Gateway) zum Kopieren, unter „Eingerichtet für:“ die Assistenten aus `MCP_ASSISTANTS` mit Icon, einen kurzen Hinweis (der Assistent darf alles, was das Mitglied darf, das Protokoll nennt das Mitglied) und einen Link auf die [Anleitung auf der Website](https://tutti-verein.app/docs/apps/ki-assistent/) (`GUIDE_URL` in `mcp_setup.py`). Die Schritte je Assistent stehen nur dort, sie ändern sich mit den Assistenten und nicht mit Tutti. Dieselben Angaben liefert `GET /api/v1/server` im Feld `mcp` (`null` ohne Client-ID und ohne Gateway).

Der Betreiber legt dafür beim Anbieter den Client „Tutti MCP“ an, trägt Client-ID und Assistenten ein und registriert je Assistent die Rücksprungadresse: für Claude `https://claude.ai/api/mcp/auth_callback` (Tabelle unter [Anbieter](#anbieter)), für alle anderen die Adresse aus der Doku des Assistenten. Ein Assistent gehört nur in `MCP_ASSISTANTS`, wenn seine Adresse eingetragen ist. Hinter einem Gateway nennt `MCP_GATEWAY_URL` die Adresse, mit der sich die Mitglieder verbinden (siehe [Gateway](#gateway-beispiel-mit-litellm)). `MCP_PUBLIC_URL` ist dann die interne Adresse, die das Gateway aufruft und die Mitglieder nicht erreichen.

## Anbieter

Der MCP-Server bekommt beim Anbieter immer einen eigenen, öffentlichen Client (PKCE, kein Secret), getrennt von der App und der nativen App. Die Assistenten sind öffentliche Clients: Jedes Mitglied trägt die Client-ID in seinem Assistenten ein, sie ist kein Geheimnis. Dynamic Client Registration unterstützen PocketID und Entra nicht.

**Der Parameter `resource`:** MCP-Clients wie Claude senden bei der Anmeldung die Adresse des Servers als `resource` (RFC 8707), also `MCP_PUBLIC_URL` bzw. `<BASE_URL>/mcp`. Wie der Anbieter damit umgeht, bestimmt den Wert von `MCP_OIDC_AUDIENCE`. Ein Gateway wie LiteLLM sendet `resource` nur, wenn dort ein Resource Indicator eingetragen ist. Eine Installation hat genau eine Audience: Direkte Clients und ein Gateway ohne Resource Indicator brauchen bei PocketID verschiedene Werte und lassen sich nicht zugleich an denselben Server anbinden.

Welche Redirect-URI ein Client braucht:

| Client | Redirect-URI |
|---|---|
| Claude im Browser und als Desktop-App | `https://claude.ai/api/mcp/auth_callback` |
| Claude Code | `http://localhost:<port>/callback` mit festem Port (`--callback-port`, siehe [Claude Code](#claude-code)) |
| LiteLLM | `<PROXY_BASE_URL>/callback` |
| andere | steht in der Dokumentation des Clients |

### PocketID

Mit direkten Clients (Claude) und mit PocketID 2.19 geprüft. PocketID nimmt `resource` nur für eine registrierte API an, die dem Client freigegeben ist. Fehlt sie, bricht die Anmeldung mit `invalid_request` („The 'resource' or 'scope' parameter is invalid“) ab.

1. *Administration → OIDC Clients → Add OIDC Client* `Tutti MCP`: *Public Client* und *PKCE* an, die Redirect-URIs der Clients als Callback-URLs, unter *Allowed User Groups* dieselben Gruppen wie bei der App (auch die Admin-Gruppe).
2. *Administration → APIs → Add API*: Name `Tutti MCP`, Resource genau die Adresse des Servers (`https://noten.example.org/mcp`, später nicht änderbar), eine Berechtigung (Permission) `access`.
3. Im Client `Tutti MCP` unter *Access → API access → Add API* die API `Tutti MCP` mit *User-delegated access* und der Berechtigung `access` freigeben.
4. In der `.env`:

   ```
   MCP_OIDC_AUDIENCE=https://noten.example.org/mcp
   MCP_OIDC_SCOPES=openid profile email groups access
   ```

Das Token trägt dann die Resource als `aud`. Der Userinfo-Endpunkt von PocketID nimmt es an, Tutti bekommt darüber Gruppen und E-Mail wie bei der API: Admin-Gruppen und `OIDC_REQUIRED_GROUPS` gelten auch über den Assistenten. `offline_access` braucht es nicht, PocketID gibt Refresh-Tokens immer aus.

**Hinter einem Gateway ohne Resource Indicator** (geprüft mit LiteLLM, siehe [Gateway](#gateway-beispiel-mit-litellm)) fallen Schritt 2 und 3 weg: Das Token trägt die Client-ID als `aud`, `MCP_OIDC_AUDIENCE` ist die Client-ID von `Tutti MCP`, die Berechtigung `access` gehört nicht in die Scopes.

### Microsoft Entra ID

Mit Claude im Browser geprüft. Eine eigene App-Registrierung `Tutti MCP` im Tenant der Installation, dafür braucht es die Rolle *Anwendungsadministrator* (für die Zustimmung *Globaler Administrator*):

1. *App-Registrierungen → Neue Registrierung* `Tutti MCP`, Kontotyp *Nur Konten in diesem Organisationsverzeichnis*. Redirect-URIs an der Plattform *Öffentlicher Client/nativ (mobil und Desktop)*: `https://claude.ai/api/mcp/auth_callback` und für Claude Code `http://localhost/callback` (Entra vergleicht bei `localhost` den Port nicht, der Pfad muss stimmen). Kein Client-Secret.
2. *Eine API verfügbar machen*: Anwendungs-ID-URI genau die Adresse des Servers, `https://noten.example.org/mcp`. Entra lehnt die Anmeldung ab, wenn `resource` nicht zur Anwendungs-ID-URI des angefragten Scopes passt (`AADSTS9010010`). Eine `https`-URI setzt voraus, dass die Domain unter *Benutzerdefinierte Domänennamen* des Tenants bestätigt ist. Dann einen Scope `access` anlegen, Zustimmung durch *Administratoren und Benutzer*.
3. *API-Berechtigungen*: *Meine APIs → Tutti MCP → Delegierte Berechtigungen* `access`, dazu bei Microsoft Graph `openid`, `profile`, `email` und `offline_access`. Danach *Administratorzustimmung erteilen*, sonst fragt Entra jedes Mitglied einzeln.
4. *Manifest*: `requestedAccessTokenVersion` (im neuen Manifest unter `api`) auf `2`. Sonst stellt Entra Tokens v1 aus, deren Aussteller nicht zu `OIDC_ISSUER` passt.
5. *App-Rollen*: die Admin-Rolle wie bei der App (`tutti-admins`). Unter *Unternehmensanwendungen → Tutti MCP* *Zuweisung erforderlich* auf *Ja* und dieselben Personen oder Gruppen zuweisen wie bei `Tutti`, App-Admins mit der Rolle. Wer hier fehlt, kann keinen Assistenten verbinden.
6. In der `.env`:

   ```
   MCP_OIDC_AUDIENCE=<Anwendungs-ID von Tutti MCP>
   MCP_OIDC_SCOPES=openid profile email offline_access https://noten.example.org/mcp/access
   ```

Mit Tokens v2 trägt `aud` die Anwendungs-ID (GUID), nicht die URI. Ohne den Scope der eigenen API stellt Entra Tokens für Microsoft Graph aus, der Start bricht dann ab. Entra gibt Refresh-Tokens nur mit `offline_access` aus, ohne fragt der Assistent nach etwa einer Stunde neu nach der Anmeldung. Gruppen und Rollen stehen bei Entra im Token, den Userinfo-Endpunkt fragt Tutti nicht.

Wie lange eine Anmeldung hält (Plattformtyp der Umleitungs-URI, `offline_access`, Lebensdauer der Tokens, Richtlinien des Tenants) und warum eine neue Anmeldung bei Entra erwartbar ist, steht in [Besonderheiten von Microsoft Entra ID](anmeldung.md#besonderheiten-von-microsoft-entra-id).

### Authentik und Authelia

Mit MCP-Clients nicht geprüft.

- **Authentik:** ein eigener Provider (öffentlich, PKCE, derselbe Signierschlüssel) mit eigener Anwendung, `MCP_OIDC_ISSUER` ist ihr Aussteller `https://<host>/application/o/<slug>/`, `MCP_OIDC_AUDIENCE` ihre Client-ID.
- **Authelia:** ein eigener Client in `identity_providers.oidc.clients` (`public: true`, `require_pkce: true`), `MCP_OIDC_AUDIENCE` ist seine `client_id`.

Ob sie `resource` annehmen und welchen Wert `aud` dann trägt, zeigt die erste Anmeldung (siehe [Fehlersuche](#fehlersuche)).

## Geprüfte Einrichtungen

Stand Dezember 2026, jeweils angemeldet und `list_groups` mit dem eigenen Konto aufgerufen:

| Client | Anbieter | `MCP_OIDC_AUDIENCE` | `MCP_OIDC_SCOPES` |
|---|---|---|---|
| Claude im Browser und als Desktop-App | Microsoft Entra ID | Anwendungs-ID von `Tutti MCP` | `openid profile email offline_access https://<host>/mcp/access` |
| Claude im Browser und als Desktop-App | PocketID 2.19 mit API | Adresse des Servers (`https://<host>/mcp`) | `openid profile email groups access` |
| LiteLLM als Gateway, ohne Resource Indicator | PocketID | Client-ID von `Tutti MCP` | leer (`OIDC_SCOPES`) |

Claude Code, Open WebUI und die Erneuerung über Refresh-Tokens hinter LiteLLM sind noch nicht geprüft.

## Rechte

Die Tools rufen die [API](api/README.md) (`/api/v1/g/<slug>/…`) im eigenen Prozess als das angemeldete Mitglied auf. Alle Prüfungen der API gelten unverändert:

- Eine Gruppe, in der das Mitglied nicht ist, antwortet wie eine unbekannte Gruppe mit `404`. Der App-Admin erreicht wie in der App jede Gruppe.
- Ohne die nötige Berechtigung antwortet die API mit `403`.
- Ein Konto im Zustand „nur lesen“ lehnt Schreiben ab, ein Konto „zur Löschung“ antwortet mit `404`.
- Routen außerhalb einer Gruppe (Konten, Kurzlinks) sind geschlossen, `list_groups` liest nur die eigenen Gruppen.

Welche Rolle was braucht, steht unter [Rollen und Rechte](rollen-und-rechte.md). Für die Tools der Organisation (#455): Lesen (`list_projects`, `get_project`, `list_open_tasks`) dürfen mit `organisation.lesen` auch einfache Mitglieder; `create_tasks`, `update_task` und `check_items` brauchen `organisation.schreiben`, `plan_from_template` zusätzlich `organisation.vorlagen`. `create_checklist` und `update_checklist_item` brauchen `organisation.schreiben`. Den Schichtplan liest `get_shift_plan` mit `organisation.lesen` (nur Namen, keine Telefonnummern); `create_shifts` und `assign_helpers` brauchen `organisation.schichten`, `create_helpers` und Namen in `assign_helpers` (die Kartei wird gelesen) `organisation.helfer` (#588). Feedback (#620) erfassen und die eigenen Einträge lesen (`add_feedback`, `get_feedback`) darf, wer `organisation.lesen` hat oder mit `organisation.eigene` im Projekt eingeteilt ist; alle Einträge sieht und auswertet (`evaluate_feedback`, Vorschau von `apply_feedback_to_template`), wer `organisation.feedback` hat oder das Projekt leitet, die Vorlage ändert zusätzlich nur, wer `organisation.vorlagen` hat. Alle diese Rechte haben die Standardrollen „Organisation“ und „Vorstand“. Ohne das Recht antwortet die API mit `403`, auch beim Probelauf, ist das Modul ausgeschaltet, mit `404`. Für den Ausschuss gilt `ausschuss.lesen`, die Tools zum Planen und Schreiben brauchen `ausschuss.schreiben`; vertrauliche Punkte bekommt ein Assistent nie, auch mit `ausschuss.vertraulich` (siehe [Ausschuss und der Schalter „Vertraulich“](#ausschuss-und-der-schalter-vertraulich)).

Rechte kommen aus der Datenbank der App. Ein in der App entzogenes Recht wirkt beim nächsten Aufruf, eine im Anbieter entzogene Zulassung (`OIDC_REQUIRED_GROUPS`) spätestens mit dem Ablauf des Access-Tokens. Wer sich zum ersten Mal über einen Assistenten anmeldet, wird wie beim ersten Login angelegt, ohne Gruppe.

Dienstbenutzer früherer Versionen (`oidc_subject` `mcp:<name>`) bleiben in der Datenbank, damit ältere Einträge im Protokoll ihren Namen behalten. Neue entstehen nicht mehr, und ein Login mit so einem Subject wird weiter abgelehnt.

## Tools

Wo ein Tool ein `group` erwartet, darf es fehlen, wenn das Mitglied genau eine Gruppe hat.

| Tool | Zweck |
|---|---|
| `list_groups` | Name des Mitglieds und seine Gruppen mit Rollen (`role_names`), eingeschalteten Modulen und Berechtigungen, der Einstieg |
| `search_score_sets` | Notensätze suchen (tippfehlertolerant) |
| `get_score_set` | Ein Notensatz mit Stimmen, Kommentaren, Besetzung, Ausleihe und den Links zu Verlagsseite und Aufnahme |
| `update_score_set` | Angaben eines Notensatzes eintragen oder korrigieren: Titel, Komponist, Arrangeur, Verlag, Genre, GEMA-Werknummer, Dauer, Tempo, Taktart, Tonart, Schwierigkeit, Tags, Archivnummer, Lagerort, Verlagsseite, Aufnahme (Links mit `http` oder `https`). Nur übergebene Felder ändern sich, leerer Text löscht. Die Werkangaben gelten für alle Notensätze desselben Stücks im Konto (Archivnummer, Lagerort und die Links nur für diesen Notensatz), Kaufdaten bleiben unverändert (braucht `noten.schreiben`) |
| `list_setlists` | Setlists einer Gruppe |
| `get_setlist` | Eine Setlist mit ihren Stücken |
| `set_setlist_recordings` | Die eigenen Aufnahmen einer Setlist setzen, ändern oder löschen (z. B. das Konzertvideo, je Webadresse mit `http` oder `https` und optionaler Bezeichnung, höchstens 10). Ersetzt die ganze Liste über den schmalen Endpunkt `PUT …/recordings` (überschreibt keine Angaben), funktioniert auch bei einer gespielten Setlist, nicht bei einer Mappe; `get_setlist` zeigt sie (braucht `noten.schreiben`) |
| `list_loans` | Offene (oder zurückgegebene) Ausleihen von Notensätzen und Inventar |
| `lend` | Notensatz oder Inventargegenstand ausleihen |
| `extend_loan` | Rückgabedatum einer offenen Ausleihe ändern |
| `return_loan` | Ausleihe zurücknehmen |
| `search_inventory` | Inventar durchsuchen, auch geteilte Gegenstände anderer Gruppen |
| `get_inventory_item` | Ein Gegenstand mit Zustand, Ausleihe, nächster Prüfung und Teilen eines Satzes |
| `list_maintenance` | Fällige und überfällige Prüfungen, Gegenstände in Reparatur, Kosten des Jahres |
| `record_maintenance` | Wartung, Reparatur oder Prüfung eintragen |
| `update_maintenance` | Einen Wartungseintrag ändern, etwa eine Reparatur abschließen |
| `list_projects` | Projekte und Veranstaltungen der Organisation mit Status, Veranstaltungstagen, Fortschritt und nächstem Meilenstein (Suche, Art, Status) |
| `get_project` | Ein Projekt kompakt: Arbeitspakete mit ihren Aufgaben, Aufgaben ohne Paket, Meilensteine, Checklisten mit Punkten und Stand |
| `list_open_tasks` | Offene Aufgaben aller laufenden Projekte, Filter nach zuständiger Person (Teil des Namens, Mitgliedschaft oder `-` für niemanden), Projekt und „überfällig“ |
| `create_tasks` | Mehrere Aufgaben auf einmal in ein Projekt eintragen, etwa aus einem Protokoll; fehlende Arbeitspakete werden angelegt. Standardmäßig ein Probelauf (`dry_run`), geschrieben wird erst mit `dry_run=false` (braucht `organisation.schreiben`) |
| `update_task` | Eine Aufgabe direkt ändern: Status (abhaken mit `done`), Zuständige, Tage, Titel, Beschreibung, Priorität, Notiz (braucht `organisation.schreiben`) |
| `check_items` | Punkte von Checklisten direkt abhaken oder den Haken entfernen (braucht `organisation.schreiben`) |
| `plan_from_template` | Projekt aus einer Vorlage auf einen Ankertag planen, Personen aus dem letzten Projekt der Vorlage oder wie angegeben. Schichtplan (ohne Personen), Checklisten und Mitbringliste der Vorlage kommen mit, die Vorschau zählt sie unter `parts`. Standardmäßig eine Vorschau, angelegt wird erst mit `dry_run=false` (braucht `organisation.vorlagen` und `organisation.schreiben`) |
| `create_checklist` | Eine Checkliste mit ihren Punkten (Uhrzeit, Zuständige per Name) in ein Projekt eintragen, etwa ein Blatt der Checkliste vom Vorjahr; hat das Projekt schon eine Liste dieses Namens, kommen die Punkte an ihr Ende. Standardmäßig ein Probelauf (braucht `organisation.schreiben`) |
| `update_checklist_item` | Einen Checklistenpunkt direkt ändern: Titel, Uhrzeit, Zuständige oder Platz in der Liste (umsortieren) (braucht `organisation.schreiben`) |
| `get_shift_plan` | Schichtplan eines Projekts: Tage, Bereiche, Schichten mit Zeit, Personen („?“ = vorläufig) und offenen Plätzen, Dienste (Verantwortliche, Erster, Letzter) und Zahlen gesamt, je Tag und je Bereich; optional nur Schichten mit offenen Plätzen |
| `create_shifts` | Tage, Bereiche und Schichten gesammelt eintragen, etwa aus dem Schichtplan des Vorjahres; fehlende Tage und Bereiche werden angelegt. Standardmäßig ein Probelauf (braucht `organisation.schichten`) |
| `create_helpers` | Personen in die Helferkartei aufnehmen, vorhandene Namen werden nicht doppelt angelegt. Standardmäßig ein Probelauf (braucht `organisation.helfer`) |
| `assign_helpers` | Plätze von Schichten mit Personen der Kartei oder Platzhaltern besetzen und Dienste eines Tages vergeben (Verantwortliche eines Bereichs, Erster, Letzter). Standardmäßig ein Probelauf, warnt bei Überschneidungen (braucht `organisation.schichten`) |
| `get_feedback` | Feedback eines Projekts mit Kategorie, Wichtigkeit, Status, Phase, Verfasser, zusammengeführten Einträgen und der Änderung einer Vorlage; Filter nach Kategorie, Status, Verfasser (Name) und Text. `scope` sagt, ob alle Einträge oder nur die eigenen in der Liste stehen |
| `add_feedback` | Einen oder mehrere Punkte als Feedback zu einem Projekt erfassen, mit Kategorie und Wichtigkeit, etwa nach dem Fest diktiert. Standardmäßig ein Probelauf; ein Punkt, den das Mitglied mit demselben Text schon erfasst hat, steht unter `existing` und wird nicht doppelt angelegt |
| `evaluate_feedback` | Feedback auswerten: Status (`adopt` = in die Vorlage übernehmen, `later`, `rejected`, `done`), Kategorie und Wichtigkeit mehrerer Einträge setzen und Einträge zusammenführen, die dasselbe sagen. Standardmäßig ein Probelauf (braucht `organisation.feedback` oder die Projektleitung) |
| `apply_feedback_to_template` | Einen Eintrag mit Status `adopt` in eine Vorlage übernehmen: neue Aufgabe, neuer Checklistenpunkt oder Aufgabe auf andere Tage legen. Standardmäßig nur die Vorschau (braucht `organisation.feedback` oder die Projektleitung), mit `dry_run=false` wird die Vorlage geändert und der Eintrag `done` (braucht zusätzlich `organisation.vorlagen`) |
| `list_meetings` | Sitzungen des Ausschusses mit Tag, Ort, Status, Zahl der Punkte und der offenen Aufgaben, Filter Jahr und Status (braucht `ausschuss.lesen`) |
| `get_meeting` | Eine Sitzung des Ausschusses: Besetzung des Tages, Tagesordnung nach Rubriken mit Vorbereitung und Ergebnis je Punkt, dazu Beschlüsse und Aufgaben je Punkt |
| `search_minutes` | Suche über alle Protokolle: Punkte, Ergebnisse, Beschlüsse, Aufgaben und Themen, mit Auszug und Treffern in `**` (die Suche aus #600) |
| `list_committee_tasks` | Aufgaben aus Sitzungen, standardmäßig offene, Filter Person (Name, Rufname oder Funktion der Besetzung), Sitzung, überfällig, Status |
| `list_decisions` | Beschlussbuch mit Nummer, Text, Ergebnis, Stimmen, Betrag, Bedingung und was einen Beschluss ersetzt, Filter Text, Jahr, Rubrik, Betrag, Sitzung |
| `plan_meeting` | Sitzung aus einer Vorlage planen, mit den eingereichten Themen (Themenvorschläge) und den offenen Punkten der letzten Sitzung; zeigt auch deren offene Aufgaben. Standardmäßig ein Probelauf (braucht `ausschuss.schreiben`) |
| `write_minutes` | Viele Ergebnisse, Beschlüsse und Aufgaben auf einmal in das Protokoll einer Sitzung eintragen, Punkte per Nummer oder Id, Personen per Namen. Standardmäßig ein Probelauf; ändert nie abgeschlossene Protokolle, ersetzt kein vorhandenes Ergebnis ohne `overwrite` (ein angegebenes `outcome` setzt es trotzdem, solange der Punkt noch `open` ist, etwa `deferred`; steht der Punkt schon anders, bleibt auch das und der Grund steht unter `skipped`), schließt nie ab (braucht `ausschuss.schreiben`) |
| `add_topic` | Ein Thema für eine künftige Sitzung einreichen, schreibt sofort (vertraulich nicht möglich) |
| `update_committee_task` | Status, Personen oder Frist einer Aufgabe aus einer Sitzung ändern, schreibt sofort |
| `get_statistics` | Statistik einer Gruppe (braucht `gruppe.verwalten` oder ein Schreibrecht in einem eingeschalteten Modul, liefert dann nur die Zahlen dieser Module) |
| `describe_api` | Routen der API unterhalb einer Gruppe mit Methode, Pfad, Parametern und JSON-Schema |
| `call_api` | Jede JSON-Route unterhalb einer Gruppe aufrufen, der Weg zu allem, was kein eigenes Tool hat |

### Angaben recherchieren

Tutti selbst geht nicht ins Internet. Die Recherche macht der Assistent mit seiner eigenen Websuche (zum Beispiel Claude Code oder claude.ai), Tutti liefert Lesen, Eintragen und eine Anleitung:

- Der Prompt `research_score_set` (Argumente `score_set`: UUID oder Titel, optional `group`) gibt dem Assistenten die Schritte vor: Notensatz lesen, mit Titel, Komponist und Arrangeur suchen (Verlagsseite der Ausgabe für Dauer, Schwierigkeit und Genre, GEMA-Repertoiresuche für die Werknummer, Aufnahmen nur als letzter Hinweis auf die Dauer), Funde mit Quellen als Tabelle zeigen, nach Rückfrage mit `update_score_set` eintragen. In Claude Code heißt er `/mcp__<server>__research_score_set`.
- Clients ohne Prompts (etwa hinter einem Gateway) finden dieselbe Anleitung in der Beschreibung von `update_score_set`, es reicht dann eine Bitte wie „Recherchiere Dauer und GEMA-Nummer von …“.

Der Assistent soll nicht raten: Passen die Quellen nicht eindeutig zur Ausgabe, lässt er das Feld leer. Eine Bearbeitung kann trotzdem falsch sein, im Protokoll des Notensatzes steht jede Änderung unter dem Namen des Mitglieds.

### Veranstaltungen planen

Auch das Planen macht der Assistent, Tutti liefert Lesen, Eintragen und eine Anleitung (#455):

- Der Prompt `plan_event` (Argumente `source`: Name einer Vorlage, Protokoll oder Beschreibung der Veranstaltung, optional `group` und `project`) gibt die Schritte vor: Projekt mit `get_project` lesen, damit nichts doppelt eingetragen wird, aus dem Text Aufgaben mit Person, Fälligkeit und Arbeitspaket machen, ohne Personen oder Tage zu erfinden, den Probelauf von `create_tasks` (oder `plan_from_template`) als Tabelle zeigen und erst nach Rückfrage mit `dry_run=false` eintragen. Clients ohne Prompts finden dieselbe Anleitung in der Beschreibung von `create_tasks`.
- Tools mit vielen Änderungen (`create_tasks`, `plan_from_template`) laufen standardmäßig als Probelauf, einzelne Änderungen (`update_task`, `check_items`) schreiben sofort (Entscheidung vom 05.12.2026).
- Schon der Probelauf von `create_tasks` prüft die Regeln einer Aufgabe (Uhrzeiten im 15-Minuten-Raster, eine Uhrzeit braucht ihren Tag, Fälligkeit nicht vor dem Beginn) und nennt Fehler unter `errors`. Mit einem Fehler oder einer offenen Rückfrage wird nichts geschrieben, auch nicht mit `dry_run=false`.
- Teilweise geschrieben: Mit `dry_run=false` legt `create_tasks` erst die neuen Arbeitspakete an, dann die Aufgaben einzeln. Lehnt Tutti unterwegs eines davon ab, bleiben die vorherigen stehen. Die Antwort nennt die angelegten Pakete (`packages_created`), die angelegten Aufgaben (`tasks`) und die abgelehnten mit Grund (`failed`); `written` ist `true`, sobald etwas geschrieben wurde. Der Assistent schickt dann nur die abgelehnten noch einmal.
- Zuständige per Name: Passt ein Name zu genau einem Mitglied (ganzer Name, sonst jedes Wort des Namens als Wort im Namen des Mitglieds, ohne Groß- und Kleinschreibung und Akzente), wird es diese Mitgliedschaft. Passt keines, bleibt der Name als Freitext. Passen mehrere, schreibt das Tool nichts und antwortet mit einer Rückfrage (`question`, `ambiguous` mit den passenden Mitgliedern); der Assistent ruft es dann mit `assignee_membership_id` noch einmal auf. Die Mitglieder liest das Tool über `GET …/organisation/members`.
- Schichtplan und Helfer (#588): `create_shifts`, `create_helpers`, `assign_helpers` und `create_checklist` folgen denselben Regeln wie `create_tasks`: standardmäßig ein Probelauf, Fehler schon dort unter `errors`, mit einem Fehler oder einer Rückfrage wird nichts geschrieben, beim Schreiben einzeln mit `failed` für Abgelehntes. `create_shifts` prüft Uhrzeiten im 15-Minuten-Raster, ein Ende oder „bis Schluss“ (`until_close`), Beginn ungleich Ende, 1 bis 99 Plätze und Schichten, die der Plan schon hat oder die doppelt in der Liste stehen; ein Ende vor dem Beginn liegt am nächsten Tag. Fehlende Tage legt es als Veranstaltungstag an, Aufbau- und Abbautage gibt man unter `days` mit ihrer Art an. Eine Schicht wählt `assign_helpers` über `shift_id` oder über Tag, Bereich und Beginn. Personen sucht es per Name in der Helferkartei wie Mitglieder bei `create_tasks`; passen mehrere oder keine, schreibt es nichts und fragt zurück (`ambiguous`, `unknown`), Fehlende legt man vorher mit `create_helpers` an. Überschneidungen der Schichten einer Person sind wie in der App erlaubt und stehen nur als Warnung unter `overlaps`. Der Probelauf wird ohne das nötige Recht schon vorher mit `403` abgelehnt.
- Ein Fest, das jedes Jahr wiederkommt, plant der Assistent so: einmal Schichtplan und Checklisten eintragen, das Projekt in der App als Vorlage speichern („Als Vorlage speichern“ oder `POST …/projects/<id>/template` über `call_api`), im nächsten Jahr mit `plan_from_template` planen und die Plätze mit `assign_helpers` besetzen.
- Feedback nach dem Fest (#620): `add_feedback` erfasst Punkte im Namen des Mitglieds, `evaluate_feedback` setzt Status und führt Doppeltes zusammen, `apply_feedback_to_template` trägt Einträge mit Status `adopt` in die Vorlage ein, damit das Projekt im nächsten Jahr sie hat. Alle drei sind standardmäßig ein Probelauf. `add_feedback` leitet für jeden Punkt eine `client_id` aus Mitglied, Projekt und Text ab, ein wiederholter Aufruf legt deshalb nichts doppelt an. Arbeitspakete, Checklisten und Aufgaben der Vorlage gibt `apply_feedback_to_template` mit Namen an (`package`, `checklist`, `task`, auch die Kurzschlüssel `p1`, `c1`, `t1` gehen); das Tool liest dafür die Vorlage (braucht `organisation.vorlagen`, auch für die Vorschau) und meldet unbekannte oder mehrdeutige Namen mit den vorhandenen; ohne Angabe entsteht eine Aufgabe ohne Arbeitspaket bzw. mit `checklist_name` eine neue Checkliste.
- „Meine Aufgaben“ hat kein eigenes Tool, der Assistent erreicht `…/organisation/mine` über `call_api` als das angemeldete Mitglied.

Neue Routen der API erreicht `call_api` ohne weitere Änderung. Dateien werden nicht übertragen: Uploads sind nicht möglich, Downloads liefern keine Datei.

### Ausschuss und der Schalter „Vertraulich“

Der Assistent liest die Sitzungen, Protokolle, Beschlüsse und Aufgaben des Ausschusses (#602) mit den Rechten des Mitglieds: `list_meetings`, `get_meeting`, `search_minutes`, `list_committee_tasks` und `list_decisions` brauchen `ausschuss.lesen`, ist das Modul ausgeschaltet, antworten sie mit `404` und nennen den Ausschuss. Die Antworten sind kurz und tragen die Ids für den nächsten Aufruf; eine Notiz in einer Liste ist gekürzt, den vollen Text liefert `get_meeting`.

- **Vertrauliches bekommt ein Assistent nie.** Ein Punkt oder Thema mit dem Schalter „Vertraulich“ (Hinweis am Schalter: „Nur für Berechtigte, nicht für KI-Assistenten“) bleibt dem Assistenten verborgen, samt seinen Beschlüssen, Aufgaben, Dokumenten, Suchtreffern, Einträgen im Verlauf und Zählungen, **auch wenn das Mitglied `ausschuss.vertraulich` hat**. Grund: Was der MCP-Server liefert, geht an den Anbieter des KI-Modells.
- **Die API entscheidet, nicht das Tool.** Der MCP-Server ruft die API im selben Prozess mit einem Kennzeichen „Aufruf über den Assistenten“ auf, das nur er setzt (kein Header und kein Parameter von außen, keine Umgebungsvariable). Dann fehlt `ausschuss.vertraulich` in dieser Anfrage, und jede Stelle, die danach fragt, antwortet wie für ein Mitglied ohne das Recht: Listen und Zählungen lassen das Vertrauliche weg, ein Punkt, Thema, Beschluss oder Dokument mit seiner Id antwortet mit `404`, die PDF-Fassung „mit Vertraulichem“ mit `403`. Das gilt für alle Tools und ebenso für `call_api`.
- **Anlegen:** Ein Thema oder Punkt mit `confidential=true` lässt sich über den Assistenten nicht anlegen oder setzen (`403`), denn der Assistent könnte ihn danach weder lesen noch ändern. Dafür gibt es die App.
- **„Für mich“:** Eigene Aufgaben zu vertraulichen Punkten, die das Mitglied in der App als Zuständiger sieht, liefert der Assistent ebenfalls nicht.
- Dasselbe Mitglied sieht in der App und in der API ohne den Assistenten alles, was seine Rechte erlauben.

Namen löst das Tool über die Besetzung des Ausschusses auf (Seite „Besetzung“): ganzer Name, sonst jedes Wort des Namens, außerdem der Rufname und die Funktion als ganzer Name („Toni“, „Kassier“), ohne Groß- und Kleinschreibung und Akzente. Passt genau eine Person, gilt sie (mit ihren Sitzen), passt keine, gilt der Name als Freitext, passen mehrere, antwortet das Tool mit einer Rückfrage (`question`, `ambiguous`) statt zu raten. Für die Zuständigen der Organisation gelten dieselben Regeln für Treffer und Rückfrage, nur über die Mitglieder der Gruppe und ohne Rufname und Funktion, die es dort nicht gibt.

**Schreiben (#602, Teil 2).** `plan_meeting`, `write_minutes`, `add_topic` und `update_committee_task` brauchen `ausschuss.schreiben` und gehen wie alle Tools über die API mit den Rechten des Mitglieds; Änderungen stehen unter seinem Namen im Verlauf der Sitzung.

- **Probelauf als Standard.** `plan_meeting` und `write_minutes` schreiben nur mit `dry_run=false`. Der Probelauf zeigt, was angelegt oder geändert würde (bei `plan_meeting` Vorlage, Themen, übernommene Punkte, offene Aufgaben der letzten Sitzung, bei `write_minutes` je Punkt die Ergebnisse, Beschlüsse und Aufgaben mit den aufgelösten Personen), nennt Übersprungenes mit Grund und jeden Fehler je Eintrag. Mit einem Fehler oder einer Rückfrage wird nichts geschrieben. `add_topic` und `update_committee_task` schreiben sofort.
- **`write_minutes` ist vorsichtig.** Punkte nennt der Assistent mit ihrer Nummer (wie in `get_meeting`) oder Id. Abgeschlossene Protokolle (Status `signing` oder `final`) und abgesagte Sitzungen lehnt das Tool mit einer klaren Meldung ab. Ein Punkt, der schon ein Ergebnis hat, bleibt unverändert und steht unter `skipped`, außer `overwrite=true` (für alle) oder `overwrite` am Eintrag ersetzt es; ein Beschluss oder eine Aufgabe mit demselben Text am selben Punkt wird nicht doppelt angelegt, so ist ein zweiter Aufruf mit denselben Angaben harmlos. Ergebnisse werden mit der `version` des Punkts geschrieben: Hat jemand den Punkt inzwischen geändert, steht der Eintrag in `failed` mit `conflict: true`, die übrigen werden trotzdem geschrieben.
- **Personen** löst `write_minutes` (Aufgaben: `people`, mit `?` am Ende für „noch nicht geklärt“) wie `list_committee_tasks` über die Besetzung auf. Passt ein Name zu mehreren Personen („Max“), schreibt das Tool nichts und fragt zurück (`question`, `ambiguous`); der Assistent ruft es mit `membership_ids` erneut auf. `plan_meeting` löst `chair` und `minutes_by` ebenso auf; die Rückfrage nennt das Argument, mit dem der Assistent die Mitgliedschaft wählt (`chair_membership_id` bzw. `minutes_by_membership_id`). Die Antwort von `plan_meeting` endet immer mit demselben Satz zu vertraulichen Punkten, unabhängig davon, ob es welche gibt.
- **Nie abschließen, nie versenden.** Ein Assistent schließt, unterzeichnet und öffnet Protokolle nicht wieder (`POST …/meetings/<id>/status` mit `final` oder `signing`, oder aus einem abgeschlossenen Stand) und sendet nichts an den Ausschuss (`POST …/meetings/<id>/send`): Die API antwortet für jeden Aufruf über den Assistenten mit `403` und der Meldung, dass das in Tutti selbst zu erledigen ist, auch über `call_api`. Ein Mitglied prüft, was der Assistent vorbereitet hat, bevor es abgeschlossen wird oder das Haus verlässt (Entscheidung zu #602).
- **Nie vertraulich.** Ein vertrauliches Thema reicht `add_topic` nicht ein (`403`, mit Hinweis auf die App).
- **Prompts** geben die Schritte vor: `prepare_meeting` (Argumente `day`, `group`): letzte Sitzung und offene Aufgaben lesen, `plan_meeting` als Probelauf zeigen, Themen und Übernahmen mit dem Mitglied klären, erst nach Rückfrage mit `dry_run=false` planen. `write_minutes` (Argumente `notes`, optional `meeting`, `group`): Stichworte in Ergebnisse, Beschlüsse und Aufgaben mit Personen und Fristen verwandeln, ohne etwas zu erfinden, den Probelauf als Tabelle zeigen, erst nach Rückfrage eintragen und sagen, dass das Abschließen ein Mitglied in Tutti macht. Clients ohne Prompts finden dieselben Schritte in den Beschreibungen der Tools.
- **Alte Protokolle übernehmen (#603).** `plan_meeting` mit `imported=true` legt eine übernommene Sitzung an, die gleich im Zustand „Entwurf“ (Status `review`) steht und sofort beschreibbar ist: der Tag liegt in der Vergangenheit (mit `imported` ist ein künftiger Tag ein Fehler; ohne `imported` nennt der Probelauf für einen vergangenen Tag den Hinweis, für ein altes Protokoll `imported=true` zu setzen), die Rubriken kommen aus der Vorlage (Standardvorlage oder `template`), Themenvorschläge und offene Punkte der letzten Sitzung werden nicht übernommen, niemand wird eingeladen, der Titel ist Pflicht. `write_minutes` legt in einer übernommenen Sitzung mit `new_items` (ein Punkt, den es in der Rubrik schon gibt, steht im Probelauf unter `skipped`) (je `section`, `title`, optional `preparation`) zuerst die Punkte an; Ergebnisse, Beschlüsse und Aufgaben nennen sie mit dem genauen Titel. Aufgaben einer übernommenen Sitzung entstehen gleich als erledigt, zählen nie als offen und lösen keine Mail aus; `get_meeting` und `list_meetings` zeigen `imported`. Beide Tools sind Probelauf als Standard, und jede Antwort nennt am Ende, dass ein Mitglied in Tutti „Übernahme abschließen“ drückt und das Original-PDF anhängt: Der Assistent lädt keine Dateien hoch und schließt nie ab (`import-close` antwortet über den Assistenten mit `403`).
- **Prompt `import_minutes`** (Argumente `source`, optional `group`): Word-Datei lesen, vertrauliche Inhalte (Personalthemen, Angaben über Kinder) erkennen und dann abbrechen und den einfachen Weg ohne Assistenten empfehlen, `plan_meeting(imported=true)` als Probelauf zeigen, erst nach Rückfrage anlegen, `write_minutes` als Probelauf zeigen und erst nach Rückfrage eintragen. Nichts erfinden, Wortlaut behalten, Unklares unter „Ergebnis“ stehen lassen statt Aufgaben oder Beschlüsse zu raten, Zuständige nur wenn eindeutig, Termine ohne Jahr nicht raten. Entscheidungen aus #603: vollständig übernommen werden Protokolle ab 2026, ältere nur als PDF auf dem einfachen Weg; Protokolle mit Vertraulichem werden vorher durchgesehen und im Zweifel ohne Assistenten übernommen, das PDF als vertrauliches Dokument.
- Die Rechte in `list_groups` (aus `GET /me` des Servers) nennen `ausschuss.vertraulich` nicht, auch wenn das Mitglied es hat.

## Beispiele

### Claude im Browser und als Desktop-App

Jedes Mitglied verbindet seinen Assistenten selbst: *Einstellungen → Connectors → Eigenen Connector hinzufügen*, als URL die Adresse des Servers (`https://noten.example.org/mcp`), unter den erweiterten Einstellungen die Client-ID von `Tutti MCP`, das Client-Secret bleibt leer. Claude öffnet die Anmeldung des Anbieters und meldet danach die Tools. Die Client-ID geben die App-Admins weiter, sie ist kein Geheimnis. Trennen: den Connector in Claude entfernen.

### Claude Code

```bash
claude mcp add --transport http tutti https://noten.example.org/mcp
```

Danach in Claude Code `/mcp` aufrufen und bei `tutti` die Anmeldung starten, der Browser öffnet die Anmeldung des Anbieters. Kann der Anbieter Clients nicht selbst registrieren (PocketID, Entra ID), bekommt Claude Code die Client-ID des MCP-Clients und bei PocketID einen festen Port für die Rückleitung, die als `http://localhost:<port>/callback` beim Anbieter eingetragen ist: `claude mcp add --transport http tutti <adresse> --client-id <client-id> --callback-port <port>` (die Optionen hängen von der Version ab, `claude mcp add --help`). Der Assistent beginnt mit `list_groups`.

### Gateway (Beispiel mit LiteLLM)

Ein MCP-Gateway bündelt mehrere MCP-Server für viele Benutzer. Mit Tutti muss es OAuth je Benutzer durchreichen: Jeder meldet sich einmal über das Gateway beim Anbieter der Installation an, das Gateway speichert sein Token und sendet es bei jedem Aufruf mit. Ein festes Token im Gateway gibt es nicht. Ein Gateway, das nur feste Tokens kennt, kann Tutti nicht anbinden.

Mit LiteLLM und PocketID geprüft (Dezember 2026, Oberfläche *MCP Servers*). Die Werte in der Tabelle sind die für PocketID, bei anderen Anbietern gelten die Hinweise in [Anbieter](#anbieter):

1. Beim Anbieter einen öffentlichen Client für den MCP-Server anlegen (PKCE, kein Secret). Die Rückleitung nennt das Gateway, bei LiteLLM `<PROXY_BASE_URL>/callback`. Die Client-ID kommt in `MCP_OIDC_AUDIENCE`.
2. Im Gateway den Server eintragen:

   | Feld in LiteLLM | Wert |
   |---|---|
   | Transport | Streamable HTTP |
   | MCP Server URL | Adresse des Servers, zum Beispiel `http://mcp:8000/mcp`, wenn das Gateway im selben internen Netz läuft (dann steht dieselbe Adresse in `MCP_PUBLIC_URL`), sonst `https://noten.example.org/mcp` |
   | Authentication | `OAuth` |
   | OAuth Flow Type | `Interactive (PKCE)` |
   | Client ID | die Client-ID aus Schritt 1 |
   | Client Secret | leer |
   | Scopes | die aus `MCP_OIDC_SCOPES` (leer: `OIDC_SCOPES`), bei PocketID `openid`, `profile`, `email`, `groups` (`groups`, wenn Admin-Gruppen oder `OIDC_REQUIRED_GROUPS` gelten). `offline_access` nur bei Anbietern, die Refresh-Tokens erst damit ausgeben (etwa Entra, dort zusammen mit dem Scope der eigenen API); PocketID gibt sie immer aus |
   | Resource Indicator | leer, dann trägt das Token bei PocketID die Client-ID als Audience. Mit einem Wert hier gilt dasselbe wie für direkte Clients (API beim Anbieter, siehe [PocketID](#pocketid)), das ist mit LiteLLM nicht geprüft |
   | Token Header | `Authorization` |
   | Issuer, Authorization URL, Token URL | aus der Discovery des Anbieters (`/.well-known/openid-configuration`: `issuer`, `authorization_endpoint`, `token_endpoint`), bei Authentik die der Anwendung aus `MCP_OIDC_ISSUER` |

3. Im Gateway beim Server anmelden und `list_groups` aufrufen (bei LiteLLM unter *MCP Servers* → *Tools* ohne Parameter, oder im Chat eines angebundenen Clients mit dem Servernamen davor, etwa `Tutti-list_groups`). `member` nennt das eigene Konto.

Der Health-Check von LiteLLM ruft den Server ohne Benutzertoken auf und bekommt 401. Das ist bei OAuth je Benutzer so und kein Fehler.

Den Mitgliedern zeigt die Profilseite den Weg über das Gateway, wenn die App `MCP_GATEWAY_URL` mit der Adresse des Servers im Gateway bekommt (bei LiteLLM `<PROXY_BASE_URL>/<Servername>/mcp`), dazu `MCP_ASSISTANTS` mit den freigegebenen Assistenten. Sie nennt dann diese Adresse statt `MCP_PUBLIC_URL`, keine Client-ID (die hält das Gateway) und den Hinweis, dass die Anmeldung über das Gateway läuft. Wie sich ein Assistent am Gateway anmeldet (etwa ob es einen eigenen Schlüssel verlangt), hängt von dessen Einrichtung ab; das sagt der Betreiber, nicht die Profilseite.

## Fehlersuche

Ohne Konto prüfen, ob der Server von außen richtig antwortet:

```bash
# Metadaten: nennen Adresse des Servers, Anbieter und Scopes
curl -s https://noten.example.org/.well-known/oauth-protected-resource/mcp
# Ohne Token: 401 mit WWW-Authenticate: Bearer resource_metadata="…"
curl -si -X POST https://noten.example.org/mcp
```

Bei PocketID lässt sich auch die Anmeldung vorab prüfen. Eine richtig eingerichtete API antwortet mit `302` auf `/interaction`, eine fehlende mit `error=invalid_request`:

```bash
curl -sD - -o /dev/null "https://id.example.org/authorize?response_type=code&client_id=<client-id>&redirect_uri=https%3A%2F%2Fclaude.ai%2Fapi%2Fmcp%2Fauth_callback&code_challenge=x&code_challenge_method=S256&state=t&scope=openid+access&resource=https%3A%2F%2Fnoten.example.org%2Fmcp"
```

| Fehlerbild | Ursache |
|---|---|
| PocketID: „The 'resource' or 'scope' parameter is invalid“ | Die API mit der Adresse des Servers fehlt oder ist dem Client nicht freigegeben ([PocketID](#pocketid), Schritt 2 und 3) |
| Entra: `AADSTS9010010` | Die Anwendungs-ID-URI ist nicht genau die Adresse des Servers ([Entra ID](#microsoft-entra-id), Schritt 2) |
| Anmeldung klappt, danach `401` mit `error="invalid_token"` | `aud` des Tokens passt nicht zu `MCP_OIDC_AUDIENCE` (etwa die Client-ID statt der Resource oder umgekehrt), der Aussteller passt nicht (bei Entra Tokens v1, Schritt 4 fehlt) oder das Mitglied ist in keiner Gruppe aus `OIDC_REQUIRED_GROUPS` |
| Der Assistent findet die Anmeldung nicht | Der Proxy ersetzt die Antwort `401` durch eine eigene Fehlerseite, `WWW-Authenticate` fehlt |
| Der Container startet nicht, Exit-Code `78` | Eine Variable fehlt oder passt nicht zum Anbieter, das Log nennt sie |
| Angemeldet, aber kein App-Admin | Die Gruppe oder App-Rolle aus `OIDC_ADMIN_GROUPS` fehlt im Token bzw. bei Userinfo; bei Entra die Rolle an `Tutti MCP` zuweisen |

## Sicherheit und Grenzen

- Der Server nimmt nur Access-Tokens des Anbieters mit der eigenen Audience an, auch mit `DEMO_MODE` keine Demo-Tokens. Es gibt kein Token, das der Betreiber verteilt oder rotiert, und keine Rechte aus der Umgebung.
- Den Server nur hinter TLS betreiben, sonst ist das Token im Netz lesbar. Ausnahme ist ein Gateway, das ihn über ein internes Netz erreicht, in dem nur eigene Dienste hängen.
- Schreibende Tools ändern Daten sofort. Alles erscheint im Protokoll unter dem Namen des Mitglieds, das angemeldet ist.
- Nicht möglich: Dateien hoch- oder herunterladen, Konten und Routen außerhalb einer Gruppe.
