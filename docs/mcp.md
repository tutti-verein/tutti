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

   Damit Mitglieder sich selbst verbinden können, dazu `MCP_OIDC_CLIENT_ID` und `MCP_ASSISTANTS` setzen, siehe [Mitglieder verbinden](#mitglieder-verbinden). Diese beiden, `MCP_OIDC_AUDIENCE` und `MCP_PUBLIC_URL` liest auch die App.

3. Den Dienst über das Profil `mcp` starten:

   ```bash
   docker compose --profile mcp up -d
   ```

4. Einen Reverse-Proxy mit TLS davorsetzen (Ausnahme: ein Gateway im internen Netz, siehe [Gateway](#gateway-beispiel-mit-litellm)). Der Container hört auf Port `8000` und veröffentlicht keinen Port. Ohne `MCP_PUBLIC_URL` gilt `<BASE_URL>/mcp`, der Proxy gibt dann auf dem Host der App diese Pfade an den Container `mcp` weiter:

   | Pfad | Zweck |
   |---|---|
   | `/mcp` | MCP über Streamable HTTP (zustandslos, Antworten als JSON), verlangt `Authorization: Bearer <access-token>` |
   | `/.well-known/oauth-protected-resource/mcp` | Metadaten nach RFC 9728 ohne Token: Adresse des Servers, Anbieter, Scopes. Daraus finden Clients den Weg zur Anmeldung |
   | `/.well-known/oauth-authorization-server/mcp` | nur bei Entra ID: Metadaten der Anmeldung nach RFC 8414 ohne Token, siehe [Erneuern der Anmeldung](#erneuern-der-anmeldung-bei-entra-id) |
   | `/mcp/token` | nur bei Entra ID: nimmt das Einlösen und Erneuern der Tokens an und gibt es an Entra weiter |
   | `/health` | Gesundheitsprüfung ohne Token, prüft die Datenbank (`200`, sonst `503`) |

   Läuft der Server auf einem eigenen Host oder Pfad oder erreichen ihn die Clients nur über ein Gateway, steht die Adresse, unter der sie ihn aufrufen, in `MCP_PUBLIC_URL`. Der Pfad der Metadaten folgt ihr (`https://mcp.example.org/mcp` → `https://mcp.example.org/.well-known/oauth-protected-resource/mcp`).

   In Kubernetes übernimmt das Helm-Chart die Schritte 2 bis 4 mit `mcp.enabled`: unter `/mcp` auf dem Host der App oder auf einem eigenen Host, siehe [deploy/helm/README.md](../deploy/helm/README.md#mcp-server-für-ki-assistenten).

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

#### Erneuern der Anmeldung bei Entra ID

Ein Zugriffstoken hält etwa eine Stunde, danach holt der Assistent mit dem Refresh-Token ein neues. Claude nennt dabei keinen `scope`, was der Standard erlaubt. Entra hält dann den Client selbst für das Ziel und lehnt mit `AADSTS90009` ab, weil `Tutti MCP` Client und API in einer Registrierung ist. Das Mitglied musste sich deshalb jede Stunde neu anmelden (#1379).

Bei `OIDC_PROVIDER=entra` nennt sich der MCP-Server deshalb selbst als Anmeldeserver. Die Anmeldeseite bleibt die von Entra, nur der Token-Endpunkt ist `/mcp/token` am MCP-Server. Er gibt die Anfrage an Entra weiter und ergänzt beim Erneuern die Scopes aus `MCP_OIDC_SCOPES`, wenn sie fehlen. Einzustellen ist nichts. Der Fehler ist an einem Tenant nachgewiesen, der neue Weg bisher nur mit einem nachgebildeten Entra getestet (Dezember 2026). Zu beachten:

- **Proxy:** Er gibt auch `/.well-known/oauth-authorization-server` und alles unter `/mcp/` an den MCP-Server.
- **Nach dem Update:** Jedes Mitglied entfernt den Connector in seinem Assistenten und legt ihn einmal neu an. Ein bestehender merkt sich den alten Weg direkt zu Entra.
- **Tokens:** Sie laufen nur durch. Tutti speichert und protokolliert sie nicht. Angenommen werden nur Anfragen mit der Client-ID dieser Installation (`MCP_OIDC_AUDIENCE` oder `MCP_OIDC_CLIENT_ID`), begrenzt je Adresse (`RATE_LIMITS`, Name `mcp_token`).
- **Bedingter Zugriff:** Entra sieht beim Einlösen und Erneuern die Adresse des Servers statt der des Assistenten. Eine Richtlinie nach Standorten muss sie zulassen.
- **Ausgehende Verbindung:** Der MCP-Server erreicht `login.microsoftonline.com`, wie schon für die Schlüssel.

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
- Routen außerhalb einer Gruppe sind geschlossen, bis auf die der eigenen Konten, des eigenen Kalender-Links und Profilbilds, die nur ihre Tools erreichen. `list_groups` liest nur die eigenen Gruppen. Rollen und Rechte ändert kein Tool, ebenso wenig die führende Gruppe eines Moduls (Buchhaltung, #691): Die API lehnt es für einen Assistenten mit `403` ab. Das gilt auch für den Umweg über die Mitgliederverwaltung (#1048): Welche Rolle eine Funktion vergibt, legt der Assistent nicht fest, die Zeiträume einer solchen Funktion ändert er nicht, und eine Person mit einer solchen Funktion verbindet er nicht mit einem Konto und löst die Verbindung auch nicht. Mittelbar wirkt er wie das Mitglied: Endet durch ihn ein Bereich oder die Mitgliedschaft, enden auch die Rollen daraus. Gibt er jemandem den Bereich einer Gruppe, gelten dort die Rollen der Funktionen, die ein Mensch vergeben hat.
- Die IBAN eines Mitglieds oder des Vereins und das Datum der Bekanntmachung einer Mitgliederversammlung trägt ein Mensch in Tutti ein. Ebenso nur ein Mensch schließt einen Beitragslauf ab, nimmt ihn zurück oder lädt seine Lastschriftdatei (#720), erstellt einen Zugangslink zur Kartei, löscht eine Person, ihre Daten oder ihre Bankdaten endgültig, öffnet eine abgeschlossene Kasse wieder, löscht ein Projekt mit einer abgeschlossenen Kasse, löscht ein Geldkonto mit IBAN oder gibt ihm eine andere Art als `bank` und schaltet die Buchhaltung im Verein erstmals ein. Die API lehnt das alles für einen Assistenten mit `403` ab, auch über `call_api` (#1078, #1124). Einen Zugangslink widerrufen, Konten und Bereiche verknüpfen, ein schon geführtes Modul wieder einschalten, Projekte ohne abgeschlossene Kasse und Geldkonten ohne IBAN löschen und die eigenen gespeicherten Auszahlungsdaten entfernen darf er.

Welche Rolle was braucht, steht unter [Rollen und Rechte](rollen-und-rechte.md). Für die Tools der Organisation (#455): Lesen (`list_projects`, `get_project`, `list_open_tasks`) dürfen mit `organisation.lesen` auch einfache Mitglieder; `create_tasks`, `update_task` und `check_items` brauchen `organisation.schreiben`, `plan_from_template` zusätzlich `organisation.vorlagen`. `create_checklist` und `update_checklist_item` brauchen `organisation.schreiben`. Den Schichtplan liest `get_shift_plan` mit `organisation.lesen` (nur Namen, keine Telefonnummern); `create_shifts` und `assign_helpers` brauchen `organisation.schichten`, `create_helpers` und Namen in `assign_helpers` (die Kartei wird gelesen) `organisation.helfer` (#588). Feedback (#620) erfassen und die eigenen Einträge lesen (`add_feedback`, `get_feedback`) darf, wer `organisation.lesen` hat oder mit `organisation.eigene` im Projekt eingeteilt ist; alle Einträge sieht und auswertet (`evaluate_feedback`, Vorschau von `apply_feedback_to_template`), wer `organisation.feedback` hat oder das Projekt leitet, die Vorlage ändert zusätzlich nur, wer `organisation.vorlagen` hat. Alle diese Rechte haben die Standardrollen „Organisation“ und „Vorstand“. Ohne das Recht antwortet die API mit `403`, auch beim Probelauf, ist das Modul ausgeschaltet, mit `404`. Für den Ausschuss gilt `ausschuss.lesen`, die Tools zum Planen und Schreiben brauchen `ausschuss.schreiben`; vertrauliche Punkte bekommt ein Assistent nie, auch mit `ausschuss.vertraulich` (siehe [Ausschuss und der Schalter „Vertraulich“](#ausschuss-und-der-schalter-vertraulich)).

Rechte kommen aus der Datenbank der App. Ein in der App entzogenes Recht wirkt beim nächsten Aufruf, eine im Anbieter entzogene Zulassung (`OIDC_REQUIRED_GROUPS`) spätestens mit dem Ablauf des Access-Tokens. Ob jemand App-Admin ist, entscheidet beim Assistenten allein dessen Token: Nennt es die Gruppe oder App-Rolle aus `OIDC_ADMIN_GROUPS` nicht, arbeitet der Assistent ohne diese Rechte. Im Browser bleiben sie, solange das Token gar keine Gruppen nennt. Nennt es Gruppen ohne eine Admin-Gruppe, enden sie auch dort (#1081). Wer sich zum ersten Mal über einen Assistenten anmeldet, wird wie beim ersten Login angelegt, ohne Gruppe.

Dienstbenutzer früherer Versionen (`oidc_subject` `mcp:<name>`) bleiben in der Datenbank, damit ältere Einträge im Protokoll ihren Namen behalten. Neue entstehen nicht mehr, und ein Login mit so einem Subject wird weiter abgelehnt.

## Tools

**Welche Tools ein Mitglied sieht (#1079).** Die Liste enthält die allgemeinen Tools und die der Module, die in einer seiner Gruppen eingeschaltet sind und die es lesen darf. Tools über eigene Dinge (etwa „Meine Daten“ und eigene Auslagen) bleiben ohne Leserecht sichtbar, einzelne weitere, wenn das Mitglied das passende Recht hat (Satzung, Kasse, Auslagen prüfen). Das hält die Liste kurz und ist keine Sperre: Ein Tool, das fehlt, lässt sich trotzdem aufrufen, die API prüft die Rechte bei jedem Aufruf. Nach einer neuen Rolle oder einem neu eingeschalteten Modul lädt der Assistent die Liste neu, meist mit einer neuen Unterhaltung.

Wo ein Tool ein `group` erwartet, darf es fehlen, wenn das Mitglied genau eine Gruppe hat.

| Tool | Zweck |
|---|---|
| `list_groups` | Name des Mitglieds und seine Gruppen mit ID, eigener Mitgliedschaft (`membership_id`), Rollen (`role_names`), eingeschalteten Modulen und Berechtigungen, der Einstieg |
| `search_score_sets` | Notensätze suchen (tippfehlertolerant) |
| `get_music_overview` | Startseite des Moduls Noten als Daten: Kennzahlen, Diagramme und Hinweise (Notensätze mit Lücken, überfällige Ausleihen mit Empfänger nur mit `noten.ausleihen`, nächste Setlists) |
| `get_score_set` | Ein Notensatz mit Stimmen, Kommentaren, Besetzung, Ausleihe und den Links zu Verlagsseite und Aufnahme |
| `update_score_set` | Angaben eines Notensatzes eintragen oder korrigieren: Titel, Komponist, Arrangeur, Verlag, Genre, GEMA-Werknummer, Dauer (höchstens 999:59 Minuten), Tempo, Taktart, Tonart, Schwierigkeit, Tags, Archivnummer, Lagerort, Verlagsseite, Aufnahme (Links mit `http` oder `https`). Nur übergebene Felder ändern sich, leerer Text löscht. Die Werkangaben gelten für alle Notensätze desselben Stücks im Konto (Archivnummer, Lagerort und die Links nur für diesen Notensatz), Kaufdaten bleiben unverändert (braucht `noten.schreiben`) |
| `list_setlists` | Setlists einer Gruppe, auf Wunsch nur eines Typs (`type_name`) |
| `list_setlist_types` | Die Setlist-Typen einer Gruppe (z. B. Konzert, Probe) in Reihenfolge mit der Zahl ihrer Setlists |
| `create_setlist_type` | Setlist-Typ anlegen, auf Wunsch an einer Stelle; erst Probelauf, 409 bei vorhandenem Namen (braucht `noten.schreiben`) |
| `update_setlist_type` | Setlist-Typ umbenennen und/oder verschieben; erst Probelauf (braucht `noten.schreiben`) |
| `delete_setlist_type` | Setlist-Typ löschen, den keine Setlist nutzt und der nicht der letzte ist; erst Probelauf (braucht `noten.schreiben`) |
| `list_setlist_templates` | Vorlagen für Setlists und Mappen mit ihren Einträgen, auf Wunsch nur eine Art (braucht `noten.schreiben`) |
| `save_setlist_as_template` | Stücke und Überschriften einer Setlist oder Mappe (auch gespielt) als Vorlage speichern; erst Probelauf, 409 bei vorhandenem Namen (braucht `noten.schreiben`) |
| `update_setlist_template` | Vorlage umbenennen; erst Probelauf (braucht `noten.schreiben`) |
| `delete_setlist_template` | Vorlage löschen, daraus erstellte Setlists bleiben; erst Probelauf (braucht `noten.schreiben`) |
| `copy_setlist` | Setlist oder Mappe, auch gespielt, als neue geplante kopieren (Name, Datum, Ort); erst Probelauf (braucht `noten.schreiben`) |
| `create_setlist` | Setlist oder Mappe anlegen, auf Wunsch mit Typ (Name), Datum, Ort, Vorlage (`dropped_pieces` nennt entfallene Stücke) oder Einträgen; eine Mappe nimmt jedes Stück nur einmal; erst Probelauf (braucht `noten.schreiben`) |
| `update_setlist` | Name, Typ, Datum, Ort, Sortierung und Status ändern, ohne die Einträge anzufassen. `status` `played` markiert als gespielt und friert die Stücke ein (der Probelauf sagt es), `planned` öffnet wieder; eine gespielte Setlist lehnt andere Änderungen mit 409 ab; erst Probelauf (braucht `noten.schreiben`) |
| `add_to_setlist` | Stücke (Notensatz-UUID, Archivnummer oder Titel, mehrere Treffer ergeben einen Fehler mit Liste) und Überschriften an einer Stelle einfügen und alle vorhandenen Einträge behalten; Probelauf zeigt davor und danach (braucht `noten.schreiben`) |
| `remove_from_setlist` | Einträge nach Platz, Stück oder Überschrift entfernen; erst Probelauf (braucht `noten.schreiben`) |
| `reorder_setlist` | Einträge nach Platz, Stück oder Überschrift verschieben; erst Probelauf, schreibt erst nach erneutem Lesen und lehnt mit 409 ab, wenn sich die Setlist inzwischen geändert hat (braucht `noten.schreiben`) |
| `get_setlist` | Eine Setlist mit ihren Stücken und ihrem Typ (`type_name`) |
| `set_setlist_recordings` | Die eigenen Aufnahmen einer Setlist setzen, ändern oder löschen (z. B. das Konzertvideo, je Webadresse mit `http` oder `https` und optionaler Bezeichnung, höchstens 10). Ersetzt die ganze Liste über den schmalen Endpunkt `PUT …/recordings` (überschreibt keine Angaben), mit der gelesenen `version` auch keine Aufnahmen, die inzwischen jemand anderes gespeichert hat (sonst `409`), funktioniert auch bei einer gespielten Setlist, nicht bei einer Mappe; `get_setlist` zeigt sie; erst Probelauf (braucht `noten.schreiben`) |
| `create_score_set` | Notensatz anlegen (neues Stück mit Titel oder vorhandenes per `piece_id`); 409 bei vergebener Archivnummer; Stimmen lädt man in der App hoch; erst Probelauf (braucht `noten.schreiben`) |
| `delete_score_set` | Notensatz mit Stimmen und Kommentaren endgültig löschen; 409, solange eine Setlist ihn enthält oder er verliehen ist; der Probelauf nennt ihn (braucht `noten.schreiben`) |
| `add_score_comment` | Kommentar an einen Notensatz schreiben, darf jedes Mitglied; erst Probelauf |
| `delete_score_comment` | Kommentar löschen, darf der Autor oder wer `noten.schreiben` hat; der Probelauf nennt ihn |
| `get_setlist_share` | Öffentlichen Link einer Setlist anzeigen: Adresse, letzter Gültigkeitstag, Aufnahmen ja/nein (braucht `noten.schreiben`) |
| `share_setlist` | Öffentlichen Link für eine Setlist erzeugen, ein früherer Link gilt sofort nicht mehr; erst Probelauf (braucht `noten.schreiben`) |
| `revoke_setlist_share` | Öffentlichen Link einer Setlist widerrufen; erst Probelauf (braucht `noten.schreiben`) |
| `list_handover` | Was von einer Übergabe (den Objekten eines Scheins) noch ausgeliehen ist |
| `return_handover` | Mehrere Objekte einer Übergabe auf einmal zurücknehmen, je mit eigenem Zustand; erst Probelauf |
| `list_export_parts` | Teile der Gruppe, die das Mitglied einzeln exportieren darf (Kern und Module, je nach Einrichtungs- und Leserecht) |
| `list_module_exports` | Exporte eines Teils mit Zustand, Größe und Ablauf; das ZIP lädt man in der App unter Verwaltung → Export |
| `start_module_export` | Export eines Teils im Hintergrund starten; erst Probelauf, pro Teil läuft nur ein Export |
| `list_score_events` | Verlauf eines Notensatzes, neueste zuerst, 50 je Seite (braucht `noten.schreiben`) |
| `add_score_event` | Korrekturnotiz in den Verlauf eines Notensatzes eintragen; erst Probelauf (braucht `noten.schreiben`) |
| `list_history_events` | Verlauf einer Setlist, eines Projekts, einer Aufgabe oder eines Ausschuss-Objekts (Sitzung, Rubrik, Vorlage, Sitz, Amt), neueste zuerst, 50 je Seite (braucht das Recht auf den Verlauf des Objekts) |
| `add_history_correction` | Korrekturnotiz in den Verlauf eines dieser Objekte eintragen; erst Probelauf (braucht das Schreibrecht auf das Objekt) |
| `update_score_file` | Instrument, Stimmung und Stimme einer gespeicherten Datei ändern, ohne das PDF anzufassen; erst Probelauf (braucht `noten.schreiben`) |
| `delete_score_file` | Eine Stimme (PDF) eines Notensatzes endgültig löschen; der Probelauf nennt sie (braucht `noten.schreiben`) |
| `set_score_lineup` | Die Besetzung eines Notensatzes ersetzen (vollständige Liste, leer entfernt sie) und den Status neu berechnen; erst Probelauf (braucht `noten.schreiben`) |
| `create_lineup_from_files` | Die vorhandenen Stimmen eines Notensatzes zu seiner Besetzung machen; erst Probelauf (braucht `noten.schreiben`) |
| `delete_score_receipt` | Beleg eines Notensatzes löschen, die übrigen Kaufdaten bleiben; der Probelauf nennt ihn (braucht `noten.schreiben`) |
| `suggest_pieces` | Vorhandene Stücke zu einem Titel finden, um keine Dublette anzulegen (braucht `noten.schreiben`) |
| `suggest_values` | Vorhandene Werte eines Feldes (`noten.composer`, `noten.genre`, `noten.storage_location`, …) als Eingabehilfe, mit Häufigkeit |
| `list_label_layouts` | Etikettenformate (Schlüssel, Größe, Etiketten je Seite), die der Etikettendruck als `layout` kennt; das PDF entsteht in der App |
| `list_imports` | Import-Aufträge der Gruppe, neueste zuerst, mit Status und Fortschritt; die PDFs lädt man in der App hoch (braucht `import.verwenden`) |
| `get_import` | Einen Import-Auftrag mit Fortschritt und Platz in der Warteschlange (braucht `import.verwenden`) |
| `review_import` | Prüfansicht eines fertigen Imports: Vorschläge, gefundene Stimmen, Zielnotensätze und Instrumente; 409, solange er nicht fertig ist (braucht `import.verwenden`) |
| `confirm_import` | Geprüften Import als Notensatz mit Stimmen speichern; erst Probelauf (braucht `import.verwenden`) |
| `delete_import` | Import-Auftrag mit seiner Datei löschen, entstandene Notensätze bleiben; 409, solange er läuft; der Probelauf nennt ihn (braucht `import.verwenden`) |
| `delete_setlist` | Setlist oder Mappe mit allen Einträgen endgültig löschen, die Stücke bleiben im Archiv; der Probelauf nennt sie (braucht `noten.schreiben`) |
| `list_loans` | Offene (oder zurückgegebene) Ausleihen von Notensätzen und Inventar |
| `lend` | Notensatz oder Inventargegenstand ausleihen. Standardmäßig ein Probelauf (`dry_run`), er nennt das Objekt und was eingetragen würde; ausgeliehen wird erst mit `dry_run=false` (braucht `noten.ausleihen` bzw. `inventar.ausgeben`) |
| `extend_loan` | Rückgabedatum einer offenen Ausleihe ändern. Probelauf zeigt die Ausleihe und das neue Datum, geändert wird erst mit `dry_run=false` |
| `return_loan` | Ausleihe zurücknehmen. Probelauf zeigt die Ausleihe und was eingetragen würde, zurückgenommen wird erst mit `dry_run=false` |
| `search_inventory` | Inventar durchsuchen, auch geteilte Gegenstände anderer Gruppen |
| `get_inventory_overview` | Startseite des Inventars als Daten: Gegenstände je Bereich, mit dem Recht dazu Kennzahlen, Diagramme und Hinweise (überfällige Ausgaben mit `inventar.ausgeben`, fällige Prüfungen mit `inventar.schreiben`) |
| `get_inventory_item` | Ein Gegenstand mit Zustand, Ausleihe, nächster Prüfung und Teilen eines Satzes |
| `list_maintenance` | Fällige und überfällige Prüfungen, Gegenstände in Reparatur, Kosten des Jahres |
| `record_maintenance` | Wartung, Reparatur oder Prüfung eintragen. Probelauf nennt den Gegenstand und den Eintrag, geschrieben wird erst mit `dry_run=false` (braucht `inventar.schreiben`) |
| `update_maintenance` | Einen Wartungseintrag ändern, etwa eine Reparatur abschließen |
| `find_inventory_item_by_number` | Einen Gegenstand über die Inventarnummer vom Etikett finden (Groß- und Kleinschreibung egal) |
| `create_inventory_item`, `update_inventory_item` | Gegenstand anlegen bzw. ändern; Hersteller, Modell, Standort und Größen müssen auf den Listen stehen. Standardmäßig ein Probelauf (braucht `inventar.schreiben`) |
| `retire_inventory_item`, `restore_inventory_item` | Gegenstand ausmustern (mit Datum und Grund, 409 bei ausgegeben) bzw. die Ausmusterung zurücknehmen. Standardmäßig ein Probelauf (braucht `inventar.schreiben`) |
| `delete_inventory_item` | Einen irrtümlich angelegten Gegenstand endgültig löschen. Der Probelauf nennt ihn, gelöscht wird erst beim zweiten Aufruf mit `dry_run=false`, 409 bei ausgegeben (braucht `inventar.schreiben`) |
| `list_item_events`, `add_item_event` | Verlauf eines Gegenstands lesen bzw. eine Korrekturnotiz anfügen (braucht `inventar.schreiben`) |
| `list_item_maintenance`, `delete_maintenance` | Wartungseinträge eines Gegenstands auflisten bzw. einen irrtümlichen löschen (Probelauf, dann `dry_run=false`) |
| `list_item_reservations`, `cancel_item_reservation` | Reservierungen von Projekten für einen Gegenstand auflisten bzw. eine stornieren (Probelauf, dann `dry_run=false`) |
| `list_item_part_candidates`, `add_item_parts` | Gegenstände, die Teil eines Satzes werden können, auflisten bzw. mehrere auf einmal hinzufügen (alles oder nichts, Probelauf) |
| `list_item_attachments`, `update_item_attachment`, `delete_item_attachment` | Fotos und Dokumente eines Gegenstands auflisten, Titel, Reihenfolge, Titelbild oder Rechnungsmarke ändern bzw. einen Anhang löschen. Die Dateien selbst werden nicht übertragen (Probelauf, Löschen mit `dry_run=false`) |
| `list_inventory_loans`, `issue_inventory_item` | Ausgegebene Gegenstände auflisten bzw. einen Gegenstand (oder Stücke eines Bestands, auf Wunsch mit den Teilen eines Satzes) ausgeben; erst Probelauf (braucht `inventar.ausgeben`) |
| `return_inventory_loan`, `extend_inventory_loan`, `write_off_inventory_loan` | Gegenstand zurücknehmen (auf Wunsch mit Teilen, Teilrückgabe bei Beständen), Rückgabedatum ändern, verlorene Stücke eines Bestands abschreiben. Standardmäßig ein Probelauf |
| `batch_inventory_loans`, `batch_loan` | Mehrere Gegenstände an eine Person ausgeben oder zurücknehmen (alles oder nichts) bzw. mehrere Objekte einer Art ausgeben (ebenso alles oder nichts, der Fehler nennt, was nicht geht). Standardmäßig ein Probelauf |
| `get_loan`, `write_off_loan` | Eine Ausleihe lesen bzw. verlorene Stücke einer beliebigen Ausleihe abschreiben (Probelauf) |
| `list_loan_people`, `get_person_loans` | Alle Personen mit offenen Ausleihen und Zahlen, bzw. die offenen Ausleihen eines Mitglieds oder einer Person ohne Konto |
| `list_my_inventory` | Die an das Mitglied ausgegebenen Gegenstände mit Leihbedingungen. Den Empfang bestätigt das Mitglied selbst in der App, ein Assistent kann es nicht (403) |
| `list_inventory_counts`, `get_inventory_count`, `list_count_entries`, `create_inventory_count` | Inventuren auflisten, eine mit ihrem Stand lesen, ihre Einträge seitenweise nach Zustand oder Nummer lesen, eine für Bereich und/oder Standort starten (der Probelauf zählt die Gegenstände) |
| `scan_inventory_count`, `update_count_entry` | Einen Eintrag per Inventarnummer abhaken bzw. Ergebnis (Menge, Zustand, Notiz) eintragen; Probelauf |
| `finish_inventory_count`, `retire_inventory_count`, `delete_inventory_count` | Inventur abschließen, fehlende Gegenstände ausmustern bzw. eine offene Inventur löschen. Probelauf zuerst |
| `list_inventory_categories`, `create_inventory_category`, `update_inventory_category`, `delete_inventory_category` | Kategorien des Inventars mit Präfix, Prüfarten und Listen lesen, anlegen, ändern (Name oder Id) bzw. löschen, solange kein Gegenstand sie nutzt. Probelauf zuerst |
| `list_inventory_sizes` | Bestand je Kategorie, Teil und Größe, etwa der Uniformen |
| `list_inventory_shares`, `set_inventory_share`, `delete_inventory_share` | Freigaben an andere Gruppen des Kontos lesen, setzen (Id der Empfängergruppe, `id` aus `list_groups`) bzw. zurücknehmen. Probelauf zuerst (braucht `inventar.freigeben`) |
| `list_value_lists`, `set_value_list`, `list_shops`, `set_shops` | Listen der Hersteller, Modelle, Standorte und die Händlerliste lesen bzw. ersetzen; der Probelauf zeigt, was dazukommt und wegfällt |
| `get_loan_terms`, `set_loan_terms`, `get_slip_settings`, `set_slip_settings` | Leihbedingungen je Bereich und die Unterschriftszeilen des Scheins lesen bzw. ändern; Probelauf zuerst |
| `get_organisation_overview` | Startseite der Organisation als Daten: Kennzahlen und Diagramme der Aufgaben und Projekte |
| `list_projects` | Projekte und Veranstaltungen der Organisation mit Status, Veranstaltungstagen, Fortschritt und nächstem Meilenstein (Suche, Art, Status) |
| `get_project` | Ein Projekt kompakt: Arbeitspakete mit ihren Aufgaben, Aufgaben ohne Paket, Meilensteine, Checklisten mit Punkten und Stand |
| `list_open_tasks` | Offene Aufgaben aller laufenden Projekte, Filter nach zuständiger Person (Teil des Namens, Mitgliedschaft oder `-` für niemanden), Projekt und „überfällig“ |
| `create_tasks` | Mehrere Aufgaben auf einmal in ein Projekt eintragen, etwa aus einem Protokoll; fehlende Arbeitspakete werden angelegt. Standardmäßig ein Probelauf (`dry_run`), geschrieben wird erst mit `dry_run=false` (braucht `organisation.schreiben`) |
| `update_task` | Eine Aufgabe direkt ändern: Status (abhaken mit `done`), Zuständige, Tage, Titel, Beschreibung, Priorität, Notiz (braucht `organisation.schreiben`) |
| `check_items` | Punkte von Checklisten direkt abhaken oder den Haken entfernen (braucht `organisation.schreiben`) |
| `create_project` | Leeres Projekt oder Veranstaltung anlegen. Probelauf (braucht `organisation.schreiben`) |
| `update_project` | Projekt ändern, nur die genannten Felder; `status` `done` oder `cancelled` schließt es ab. Probelauf |
| `delete_project` | Projekt endgültig löschen, mit Aufgaben, Plan, Dokumenten und Verlauf; der Probelauf nennt es nur. Mit einer abgeschlossenen Kasse lehnen Probelauf und Aufruf mit `403` ab, das löscht nur ein Mensch (#1124). Ohne `organisation.kasse` prüft der Probelauf die Kassen nicht und sagt das unter `notes`. Für Gewesenes besser `cancelled` |
| `copy_project` | Projekt auf einen neuen Tag erneut planen („Nächstes Mal planen“), ohne Vorlage. Probelauf |
| `move_project_days` | Alle Tage eines Projekts auf einen neuen Ankertag oder um Tage verschieben. Probelauf |
| `save_project_as_template` | Projekt als Vorlage speichern oder eine Vorlage ersetzen (braucht `organisation.vorlagen`). Probelauf |
| `create_project_template`, `update_project_template`, `delete_project_template` | Vorlage aus einem ganzen Dokument anlegen, ersetzen oder löschen; ersetzen und löschen per Name oder UUID (braucht `organisation.vorlagen`). Der Probelauf nennt Name und Zahl der Einträge |
| `get_project_timeline` | Zeitplan mit berechneten Zeiträumen, Abhängigkeiten und Veranstaltungstagen lesen |
| `get_project_info_sheet`, `set_project_info_sheet` | Infoblatt für Helfer lesen und schreiben (braucht `organisation.schichten`); Schreiben ersetzt das ganze Blatt, vorher lesen. Probelauf |
| `reset_project_info_sheet` | Eigene Texte des Infoblatts eines Projekts verwerfen, es nutzt wieder die Standardtexte der Gruppe (braucht `organisation.schichten`). Standardmäßig ein Probelauf |
| `list_print_templates`, `set_print_template`, `reset_print_template` | Standardtexte der Gruppe für gedruckte Zettel lesen, speichern (ersetzt alle Texte der Art, vorher lesen) und auf die eingebauten Texte zurücksetzen (braucht `organisation.schichten`). Schreiben als Probelauf |
| `get_project_review`, `set_project_review` | Rückblick eines Projekts lesen und schreiben, leerer Text entfernt ihn. Probelauf |
| `list_project_people`, `list_shift_plan_people` | Verantwortliche eines Projekts mit `person_key` (für Vorlagen) bzw. Personen des Schichtplans mit ihren Diensten und Überschneidungen, auch mit anderen Projekten der Gruppe (`overlaps_elsewhere`, mit `tentative` für dort nur vorläufig Eingeteilte) |
| `list_project_contacts`, `add_project_contact` | Kontakte eines Projekts lesen, einen Kontakt der Gruppe mit Rolle verknüpfen. Probelauf |
| `list_project_notes`, `add_project_note` | Notizen eines Projekts lesen und eine hinzufügen. Probelauf |
| `add_project_milestone` | Meilenstein mit Tag, Uhrzeit, Arbeitspaket und Abhängigkeiten anlegen. Probelauf |
| `list_project_requests`, `add_project_requests`, `copy_previous_requests` | Anfrageliste der Helfer lesen (braucht `organisation.helfer`), Personen der Kartei daraufsetzen, Vorjahr übernehmen. Probelauf |
| `list_project_reservations`, `add_project_reservation`, `add_reservation_checklist` | Reservierte Gegenstände eines Projekts lesen, einen Gegenstand reservieren, die Checkliste „Material“ daraus machen. Probelauf |
| `list_project_setlists`, `add_project_setlist` | Verknüpfte Setlists lesen und eine verknüpfen. Probelauf |
| `get_project_bring_list`, `add_project_bring_category` | Mitbringliste lesen, eine Kategorie an einem Tag ergänzen (braucht `organisation.helfer`). Probelauf |
| `get_project_committee`, `list_project_documents` | Wo der Ausschuss das Projekt behandelt hat; Liste der Dokumente und Fotos (Hochladen und Herunterladen geht nicht über den Assistenten) |
| `list_cash_registers`, `get_cash_register`, `get_cash_register_choices` | Kassen einer Veranstaltung (#698) mit Wechselgeld, Zählungen, Ausgaben, Einnahmen und dem, was vor dem Bestätigen noch fehlt; Konten und Steuerschlüssel zur Auswahl (braucht `organisation.kasse`). Ohne das Recht nur die Kassen, für die das Mitglied zuständig ist oder die es gezählt hat |
| `save_cash_register`, `delete_cash_register` | Eine Kasse anlegen, ändern oder löschen (braucht `organisation.kasse`). Eine abgeschlossene öffnet nur ein Mensch in Tutti wieder (#1078). Schreiben als Probelauf |
| `save_cash_count`, `save_cash_expense`, `delete_cash_register_part`, `split_cash_register` | Eine Zählung (Stückzahl je Schein und Münze) oder Ausgabe eintragen, korrigieren oder löschen, die Einnahmen auf mehrere Zeilen aufteilen. Bestätigen können eine Abrechnung nur zwei Menschen in Tutti, das Foto eines Belegs kommt auch dort dazu. Schreiben als Probelauf |
| `get_drinks`, `list_drink_sources` | Getränke einer Veranstaltung (#1005): Artikel, Lieferungen, Verbrauch, Soll-Einnahmen, Vergleich mit den Kassen und Wareneinsatz; Projekte, deren Artikel sich übernehmen lassen (braucht `organisation.kasse`) |
| `save_drink_article`, `delete_drink_article`, `copy_drink_articles` | Einen Artikel anlegen, ändern oder löschen, die Artikel eines früheren Projekts ohne Mengen übernehmen (braucht `organisation.kasse`). Schreiben als Probelauf |
| `save_drink_delivery`, `delete_drink_delivery`, `save_drinks_rest` | Eine Lieferung eintragen, korrigieren oder löschen, Rückgabe, Rest, Freigetränke und Bruch eintragen (braucht `organisation.kasse`). Schreiben als Probelauf |
| `get_project_budget` | Plan und Ist eines Projekts als Summen, dazu, was noch als Entwurf oder Vorschlag wartet (braucht `buchhaltung.budget` oder `buchhaltung.lesen` in der führenden Gruppe der Buchhaltung) |
| `get_project_cost_center`, `set_project_cost_center` | Ob ein Projekt eine Kostenstelle der Buchhaltung ist, und das ein- oder ausschalten (braucht `organisation.schreiben`). Schreiben als Probelauf |
| `list_project_templates`, `get_project_template` | Vorlagen mit Zahl der Einträge lesen, eine Vorlage ganz (Dokument) lesen; Name oder UUID genügt (braucht `organisation.vorlagen`) |
| `plan_from_template` | Projekt aus einer Vorlage auf einen Ankertag planen, Personen aus dem letzten Projekt der Vorlage oder wie angegeben. Schichtplan (ohne Personen), Checklisten und Mitbringliste der Vorlage kommen mit, die Vorschau zählt sie unter `parts`. Standardmäßig eine Vorschau, angelegt wird erst mit `dry_run=false` (braucht `organisation.vorlagen` und `organisation.schreiben`) |
| `create_checklist` | Eine Checkliste mit ihren Punkten (Uhrzeit, Zuständige per Name) in ein Projekt eintragen, etwa ein Blatt der Checkliste vom Vorjahr; hat das Projekt schon eine Liste dieses Namens, kommen die Punkte an ihr Ende. Standardmäßig ein Probelauf (braucht `organisation.schreiben`) |
| `update_checklist_item` | Einen Checklistenpunkt direkt ändern: Titel, Uhrzeit, Zuständige oder Platz in der Liste (umsortieren) (braucht `organisation.schreiben`) |
| `get_task` | Eine Aufgabe mit allen Feldern, Abhängigkeiten und Notizen lesen |
| `delete_task` | Eine versehentlich angelegte Aufgabe mit Notizen und Abhängigkeiten löschen. Probelauf (braucht `organisation.schreiben`) |
| `get_my_organisation_tasks` | „Meine Aufgaben“ des Mitglieds: offene und kürzlich erledigte Aufgaben mit Notizen, eigene Checklistenpunkte, Schichten und Dienste |
| `set_my_task_status` | Status einer eigenen Aufgabe setzen (`open`, `in_progress`, `done`). Probelauf (braucht nur `organisation.eigene`) |
| `add_my_task_note` | Notiz an eine eigene Aufgabe hängen. Probelauf (braucht nur `organisation.eigene`) |
| `check_my_checklist_item` | Einen eigenen Checklistenpunkt abhaken oder den Haken entfernen. Probelauf (braucht nur `organisation.eigene`) |
| `get_checklist` | Eine Checkliste mit allen Punkten, Uhrzeiten, Zuständigen und Haken lesen |
| `update_checklist` | Name, Arbeitspaket oder Platz einer Checkliste ändern. Probelauf (braucht `organisation.schreiben`) |
| `reset_checklist` | Alle Haken einer Checkliste entfernen, etwa für den zweiten Festtag. Probelauf zählt die Haken (braucht `organisation.schreiben`) |
| `delete_checklist`, `delete_checklist_item` | Eine Checkliste mit allen Punkten bzw. einen Punkt löschen. Probelauf (braucht `organisation.schreiben`) |
| `delete_feedback` | Einen Feedback-Eintrag mit Fotos löschen; zusammengeführte Einträge erscheinen wieder. Probelauf (braucht `organisation.feedback`, die Projektleitung oder als Autor) |
| `list_contacts`, `get_contact` | Kontakte der Gruppe lesen (Telefon, E-Mail und Notiz nur mit `organisation.helfer`) |
| `create_contact`, `update_contact`, `delete_contact` | Kontakt anlegen, ändern, löschen; Verknüpfungen in Projekten bleiben ohne den Kontakt stehen. Probelauf (braucht `organisation.helfer`) |
| `update_contact_link`, `delete_contact_link` | Rolle eines Kontakts in einem Projekt ändern bzw. ihn aus dem Projekt entfernen; `project_id` nennt das Projekt der Verknüpfung. Probelauf (braucht `organisation.schreiben`) |
| `get_document`, `update_document`, `delete_document` | Dokument oder Foto eines Projekts lesen, Titel oder Aufgabe ändern, löschen (samt Datei). Die Datei selbst geht nicht über den Assistenten. Probelauf (braucht `organisation.schreiben`) |
| `get_note`, `update_note`, `delete_note` | Notiz eines Projekts lesen, ändern, löschen. Probelauf (braucht `organisation.schreiben`) |
| `update_milestone`, `delete_milestone` | Meilenstein ändern (auch erreicht setzen) bzw. löschen; `project_id` nennt das Projekt. Probelauf (braucht `organisation.schreiben`) |
| `get_reservation`, `update_reservation`, `delete_reservation` | Reservierung eines Gegenstands für ein Projekt lesen, Zeitraum, Stückzahl oder Notiz ändern, stornieren. Probelauf (braucht `organisation.schreiben`) |
| `delete_project_setlist_link` | Verknüpfung eines Projekts mit einer Setlist entfernen, die Setlist bleibt; `project_id` nennt das Projekt. Probelauf (braucht `organisation.schreiben`) |
| `get_shift_plan` | Schichtplan eines Projekts: Tage, Bereiche, Schichten mit Zeit, Personen („?“ = vorläufig) und offenen Plätzen, Dienste (Verantwortliche, Erster, Letzter) und Zahlen gesamt, je Tag und je Bereich; optional nur Schichten mit offenen Plätzen |
| `create_shifts` | Tage, Bereiche und Schichten gesammelt eintragen, etwa aus dem Schichtplan des Vorjahres; fehlende Tage und Bereiche werden angelegt. Standardmäßig ein Probelauf (braucht `organisation.schichten`) |
| `create_helpers` | Personen in die Helferkartei aufnehmen, vorhandene Namen werden nicht doppelt angelegt. Standardmäßig ein Probelauf (braucht `organisation.helfer`) |
| `assign_helpers` | Plätze von Schichten mit Personen der Kartei oder Platzhaltern besetzen und Dienste eines Tages vergeben (Verantwortliche eines Bereichs, Erster, Letzter). Standardmäßig ein Probelauf, warnt bei Überschneidungen, auch mit anderen Projekten (braucht `organisation.schichten`) |
| `get_shift` | Eine Schicht mit Plätzen, Personen, Zahlen und `version` lesen |
| `update_shift_day`, `delete_shift_day`, `update_shift_area`, `delete_shift_area`, `update_shift`, `delete_shift`, `update_shift_assignment`, `remove_shift_assignment`, `delete_shift_duty` | Einzelne Teile des Schichtplans ändern oder löschen (braucht `organisation.schichten`). Sie nehmen zusätzlich die `project_id`, damit der Probelauf den Teil mit Tag, Bereich, Zeit und Person nennt; Löschen sagt, was mitgeht (Schichten eines Tages oder Bereichs, besetzte Plätze). Probelauf |
| `get_helper`, `list_helper_projects`, `update_helper`, `delete_helper`, `add_helpers_from_members`, `list_helper_register_candidates`, `add_helpers_from_register`, `link_helper_to_register`, `update_helper_settings` | Helferkartei: Person lesen, ihre Anfragen je Projekt, ändern, löschen (der Probelauf nennt die Projekte, für die sie angefragt war), Mitglieder aufnehmen, Kreise und Aufbewahrungsjahre ändern (braucht `organisation.helfer`; Personen der Mitgliederkartei auflisten, übernehmen und verknüpfen zusätzlich `mitglieder.lesen`, #1113). Probelauf |
| `get_helper_request`, `update_helper_request`, `delete_helper_request`, `list_helper_request_events`, `add_helper_request_event` | Eine Anfrage lesen, beantworten oder löschen, ihren Verlauf lesen und eine Korrektur anfügen (braucht `organisation.helfer`). Probelauf |
| `get_bring_category`, `update_bring_category`, `delete_bring_category`, `add_bring_pledge`, `update_bring_pledge`, `delete_bring_pledge` | Mitbringliste: Kategorie mit Zusagen lesen, ändern, löschen und Zusagen eintragen, ändern, löschen (braucht `organisation.helfer`). Zusagen nehmen zusätzlich die `category_id`. Probelauf |
| `list_bring_slip_templates`, `get_bring_slip_template`, `create_bring_slip_template`, `create_example_bring_slip_template`, `update_bring_slip_template`, `delete_bring_slip_template`, `remove_bring_slip_template_image` | Zettelvorlagen der Mitbringliste lesen, anlegen (auch das Beispiel „Kuchen“), ändern, löschen und das Bild entfernen, Vorlagen per Name oder UUID (Schreiben braucht `organisation.vorlagen`). Das Hochladen und Laden des Bildes bleibt der App. Probelauf |
| `update_work_package`, `delete_work_package` | Arbeitspaket eines Projekts ändern oder löschen, mit `project_id` (braucht `organisation.schreiben`). Probelauf |
| `get_feedback` | Feedback eines Projekts mit Kategorie, Wichtigkeit, Status, Phase, Verfasser, zusammengeführten Einträgen und der Änderung einer Vorlage; Filter nach Kategorie, Status, Verfasser (Name) und Text. `scope` sagt, ob alle Einträge oder nur die eigenen in der Liste stehen |
| `add_feedback` | Einen oder mehrere Punkte als Feedback zu einem Projekt erfassen, mit Kategorie und Wichtigkeit, etwa nach dem Fest diktiert. Standardmäßig ein Probelauf; ein Punkt, den das Mitglied mit demselben Text schon erfasst hat, steht unter `existing` und wird nicht doppelt angelegt |
| `unmerge_feedback` | Einen zusammengeführten Feedback-Eintrag wieder einzeln listen. Standardmäßig ein Probelauf (braucht `organisation.feedback` oder die Projektleitung) |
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
| `list_bylaws` | Satzung und Ordnungen (Geschäftsordnung, Jugend-, Beitragsordnung) des Ausschusses mit Art, Titel und den Ids der Fassung in Kraft und des Entwurfs, Filter Art (braucht `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen`) |
| `get_bylaw` | Eine Satzung oder Ordnung (per Id, Titel oder Art) mit ihren Fassungen, der Fassung in Kraft und dem Entwurf samt Paragraphen; mit `day` die Fassung, die an diesem Tag galt |
| `create_bylaw`, `update_bylaw` | Satzung oder Ordnung anlegen bzw. Titel, Art und Platz ändern. Standardmäßig ein Probelauf (braucht `ausschuss.vorlagen`) |
| `create_bylaw_version` | Entwurf einer neuen Fassung als Kopie der Fassung in Kraft anlegen. Standardmäßig ein Probelauf (braucht `ausschuss.vorlagen`) |
| `update_bylaw_version` | Paragraphen (die ganze Gliederung, sie ersetzt die vorhandene) und/oder Namen des Entwurfs ändern. Der Probelauf zeigt hinzugefügte, entfernte und geänderte Paragraphen (braucht `ausschuss.vorlagen`) |
| `parse_bylaw_text` | Eingefügten Text einer Satzung in Paragraphen zerlegen, nur eine Vorschau ohne Speichern (braucht `ausschuss.vorlagen` und einen Entwurf) |
| `diff_bylaw_versions` | Zwei Fassungen als Text vergleichen (nicht als PDF), standardmäßig Fassung in Kraft gegen Entwurf |
| `delete_bylaw`, `delete_bylaw_version` | Satzung oder Ordnung ohne beschlossene Fassung bzw. einen Entwurf löschen; standardmäßig ein Probelauf, eine beschlossene oder in Kraft gesetzte Fassung lehnt die API mit `409` ab (braucht `ausschuss.vorlagen`) |
| `get_committee_info`, `get_committee_overview`, `list_linkable_projects` | Ausschuss eingeschaltet?, Übersicht (nächste Sitzung, Aufgaben, Einladungen, Geburtstage, letztes Protokoll, Entwürfe) und Projekte der Organisation zum Verknüpfen (braucht `organisation.lesen`) |
| `list_committee_appointments`, `create_committee_appointment`, `update_committee_appointment`, `delete_committee_appointment` | Termine und Einladungen des Ausschusses lesen, anlegen, ändern, löschen. Schreibende Tools standardmäßig ein Probelauf (braucht `ausschuss.schreiben`) |
| `list_committee_birthdays`, `create_committee_birthday`, `update_committee_birthday`, `delete_committee_birthday` | Geburtstage (Geschenk, Ständchen, Besuch) lesen, anlegen, ändern, löschen, Probelauf als Standard |
| `list_committee_register_birthdays`, `take_committee_birthday_from_register` | Runde Geburtstage der Mitgliederkartei auflisten und einen davon in die Geburtstage des Ausschusses übernehmen (zusätzlich `mitglieder.lesen`), Probelauf als Standard |
| `update_committee_decision`, `delete_committee_decision`, `list_decision_links`, `link_decision_to_project`, `unlink_decision_from_project` | Beschluss ändern oder löschen (nur offene Protokolle, `409` sonst) und mit Projekten der Organisation verknüpfen; Probelauf als Standard. Beschließen einer Satzungsänderung bleibt gesperrt |
| `delete_committee_task`, `hand_over_committee_task` | Aufgabe einer Sitzung löschen bzw. an ein Projekt der Organisation übergeben (braucht zusätzlich `organisation.schreiben`), Probelauf als Standard |
| `list_my_committee_tasks`, `update_my_committee_task` | Eigene Aufgaben aus den Protokollen lesen, Status und Notiz setzen (braucht `ausschuss.eigene`) |
| `get_committee_topic`, `update_committee_topic`, `delete_committee_topic` | Thema des Themenspeichers mit Verlauf lesen, ändern, löschen, Probelauf als Standard |
| `delete_committee_item`, `list_item_links`, `link_item_to_project`, `unlink_item_from_project`, `get_item_project_status`, `take_over_project_status` | Tagesordnungspunkt löschen; Projekte mit ihm verknüpfen, deren Stand lesen und als Text ins Ergebnis übernehmen (kein Beschluss), Probelauf als Standard |
| `get_committee_document`, `delete_committee_document` | Daten eines Dokuments oder Links einer Sitzung lesen, Dokument löschen (Hochladen und Herunterladen geht nicht über den Assistenten) |
| `list_committee_offices`, `create_committee_office`, `update_committee_office`, `delete_committee_office`, `create_default_committee_offices`, `get_committee_office_hints`, `list_committee_office_history`, `order_committee_offices` | Ämter, die üblichen Ämter, Hinweise zur Besetzung und die Chronik lesen bzw. pflegen, Probelauf als Standard (braucht `ausschuss.vorlagen`); Ämter geben keine Rechte |
| `list_committee_seats`, `get_committee_seat`, `create_committee_seat`, `update_committee_seat`, `delete_committee_seat`, `order_committee_seats` | Besetzung des Ausschusses lesen und pflegen, Probelauf als Standard (braucht `ausschuss.vorlagen`) |
| `list_committee_rubrics`, `get_committee_rubric`, `create_committee_rubric`, `update_committee_rubric`, `delete_committee_rubric`, `create_default_committee_rubrics`, `order_committee_rubrics` | Rubriken der Tagesordnung lesen und pflegen, Probelauf als Standard (braucht `ausschuss.vorlagen`) |
| `list_committee_templates`, `get_committee_template`, `create_committee_template`, `update_committee_template`, `copy_committee_template`, `delete_committee_template`, `create_general_assembly_template` | Sitzungsvorlagen lesen und pflegen, auch die Vorlage der Mitgliederversammlung, Probelauf als Standard (braucht `ausschuss.vorlagen`) |
| `get_committee_office_settings`, `set_committee_office_settings`, `get_committee_reminder_settings`, `set_committee_reminder_settings`, `get_committee_signing_settings` | Einstellungen der Ämter, der Erinnerungen und des Unterschreibens lesen, die der Ämter und Erinnerungen auch ändern (nicht genannte Felder bleiben), Probelauf als Standard. Die Einstellungen zum Unterschreiben und das Unterschreiben selbst bleiben beim Mitglied |
| `get_minutes` | Protokoll einer Sitzung in einem Stück (Kopf, Anwesenheit, Abschnitte, Beschlüsse, Aufgaben); mit `version_id` eine frühere abgeschlossene Fassung (braucht `ausschuss.lesen`; wer das geschlossene Protokoll unterzeichnen muss, liest es auch ohne) |
| `list_minutes_versions`, `get_meeting_checks` | frühere Fassungen des Protokolls bzw. Hinweise vor dem Abschließen (Punkte ohne Ergebnis, Aufgaben ohne Person, keine nächste Sitzung) |
| `suggest_meeting_topics`, `list_meeting_documents`, `get_meeting_recipients` | Themenvorschläge für die Tagesordnung, Dokumente der Sitzung (nur Angaben, keine Dateien), Empfänger für Tagesordnung und Protokoll (braucht `ausschuss.schreiben`) |
| `get_signatures`, `list_my_signatures` | Wer das Protokoll unterschreiben muss und wer unterschrieben hat (mit `verify` Prüfsummen vergleichen, nie die Zeichnung) und ob vertrauliche Punkte fehlen; die für das Mitglied offenen Unterschriften (für Assistenten immer leer) |
| `update_meeting` | Tag, Titel, Zeiten, Ort, Link, Leitung, Protokollführung und Angaben einer Mitgliederversammlung ändern. Das Veröffentlichungsdatum der Einladung zur Mitgliederversammlung setzt der Assistent nicht (rechtlich relevant, das trägt ein Mitglied in Tutti ein). Probelauf zeigt vorher und nachher (braucht `ausschuss.schreiben`) |
| `cancel_meeting`, `reinstate_meeting`, `save_meeting_as_template` | Sitzung absagen, wieder ansetzen, Aufbau als Vorlage speichern (`ausschuss.vorlagen`). Standardmäßig ein Probelauf |
| `delete_meeting` | Sitzung samt Punkten, Beschlüssen, Aufgaben und Dokumenten endgültig löschen (braucht `ausschuss.freigeben`, nicht für abgeschlossene Protokolle und nicht, sobald das Protokoll einmal abgeschlossen war oder ein Beschluss eine Nummer hat). Standardmäßig ein Probelauf, der nennt, was verschwände |
| `order_meeting`, `set_attendances`, `set_my_attendance` | Reihenfolge der Abschnitte und Punkte, die ganze Anwesenheitsliste (Namen über die Besetzung aufgelöst, der Probelauf nennt Neue, Geänderte und Entfernte), die eigene Zusage. Standardmäßig ein Probelauf |
| `add_meeting_section`, `delete_meeting_section` | Rubrik zur Tagesordnung einer Sitzung hinzufügen (Id oder Name) oder einen Abschnitt entfernen (Id oder Name, nicht mit Punkten). Standardmäßig ein Probelauf |
| `set_meeting_status` | Protokoll einen Schritt weiter: `planned`, `running`, `review` (bleibt Entwurf). Abschließen, Unterschreiben und Wiedereröffnen bleiben gesperrt. Standardmäßig ein Probelauf |
| `list_assemblies`, `get_assembly`, `get_assembly_preparation`, `get_assembly_invitation`, `get_elections_due` | Mitgliederversammlungen wie ein Mitglied sie sieht, Vorbereitung für den Ausschuss (Fristen, Warnungen, zu wählende Ämter), die Einladung als Daten und fertiger Text, anstehende Wahlen zu einem Stichtag |
| `list_elections`, `create_election`, `prepare_elections`, `update_election`, `delete_election` | Wahlergebnisse einer Mitgliederversammlung lesen, eintragen, leere Zeilen anlegen, ändern, löschen. Standardmäßig ein Probelauf; das Übernehmen in die Besetzung macht ein Mitglied |
| `get_register_info` | Mitgliederverwaltung eingeschaltet? Meldet Modul und Umfang der Kartei (`scope` = `account`: die Kartei gehört dem Verein, alle Gruppen mit dem Modul zeigen dieselbe); braucht `mitglieder.lesen`, antwortet mit 404, wenn das Modul aus ist |
| `get_accounting_info` | Buchhaltung eingeschaltet? Meldet Modul und Umfang der Bücher (`scope` = `account`: sie gehören dem Verein und laufen nur in der führenden Gruppe); braucht `buchhaltung.lesen`, antwortet mit 404, wenn das Modul aus ist oder in einer anderen Gruppe läuft |
| `get_accounting_setup`, `list_accounting_tax_keys` | Einrichtung der Buchhaltung (#693): Einstellungen, was zum Buchen noch fehlt, Verlauf des Umsatzsteuerstatus und Konten für Vorschläge; Steuerschlüssel mit den Sätzen eines Tages (braucht `buchhaltung.lesen`) |
| `update_accounting_settings`, `set_accounting_vat_status`, `delete_accounting_vat_status`, `set_accounting_proposal_account` | Geschäftsjahr, Gemeinnützigkeit, Finanzamt und Nummern bei DATEV ändern, den Umsatzsteuerstatus ab einem Tag setzen oder einen Eintrag entfernen, das Sachkonto für Vorschläge anderer Module wählen (braucht `buchhaltung.einrichten`). Den Betrag für die zweite Freigabe von Auslagen ändert nur ein Mitglied in der App. Standardmäßig ein Probelauf |
| `list_accounting_ledger_accounts`, `load_accounting_chart`, `create_accounting_ledger_account`, `update_accounting_ledger_account`, `delete_accounting_ledger_account` | Kontenplan lesen, den Auszug aus SKR 42 übernehmen, Sachkonten per Nummer oder UUID anlegen, ändern, archivieren und löschen (Schreiben braucht `buchhaltung.einrichten`). Schreiben als Probelauf |
| `list_accounting_money_accounts`, `create_accounting_money_account`, `update_accounting_money_account`, `delete_accounting_money_account` | Geldkonten per Name oder UUID lesen und pflegen. Die IBAN trägt nur ein Mensch auf der Seite „Geldkonten“ ein, der Assistent sieht den Hinweis mit Land und letzten vier Ziffern. Ein Konto mit IBAN löscht nur ein Mensch, ebenso gibt nur er ihm eine andere Art als `bank`, denn beides entfernt die IBAN (`403`, auch beim Probelauf, #1124). Ist auf einem Konto gebucht, wird es archiviert statt gelöscht (`409`). Schreiben als Probelauf |
| `list_accounting_cost_centers`, `create_accounting_cost_center`, `update_accounting_cost_center`, `delete_accounting_cost_center` | Kostenstellen per Kürzel oder UUID lesen und pflegen. Schreiben als Probelauf |
| `list_accounting_fiscal_years`, `create_accounting_fiscal_year`, `delete_accounting_fiscal_year`, `get_accounting_opening_balances`, `set_accounting_opening_balance` | Geschäftsjahre per Name oder UUID lesen, anlegen und ohne Buchungen löschen, Anfangsbestände der Geldkonten lesen und setzen. Schreiben als Probelauf |
| `list_accounting_ledger_groups`, `create_accounting_ledger_group`, `update_accounting_ledger_group`, `delete_accounting_ledger_group` | Kontengruppen (#701) per Name oder UUID lesen und pflegen. Ein Sachkonto kommt mit `ledger_group` an `update_accounting_ledger_account` hinein (`none` nimmt es heraus). Schreiben als Probelauf |
| `get_accounting_budget_report` | Plan und Ist eines Geschäftsjahrs je Kostenstelle (#701), auf Wunsch für einen Zeitraum oder eine Kostenstelle. Mit `buchhaltung.budget` allein nur Summen des ganzen Jahres, Sachkonten und ein Zeitraum brauchen `buchhaltung.lesen` |
| `get_accounting_budget`, `create_accounting_budget_line`, `update_accounting_budget_line`, `delete_accounting_budget_line`, `take_over_accounting_budget` | Planwerte eines Geschäftsjahrs lesen, anlegen, ändern und löschen, das Vorjahr übernehmen (Schreiben braucht `buchhaltung.einrichten`). Schreiben als Probelauf |
| `get_accounting_annual_report`, `get_accounting_sphere_report` | Kassenbericht für die Mitgliederversammlung und Einnahmen und Ausgaben nach steuerlichem Bereich mit der Besteuerungsgrenze (#703), je Geschäftsjahr (braucht `buchhaltung.lesen`). PDF, CSV und Excel gibt es nur in der Oberfläche und der API |
| `get_accounting_overview`, `search_accounting` | Startseite der Buchhaltung mit Beständen bis heute (später Gebuchtes getrennt), Zahlen und allem, was zu tun ist, Suche über Buchungen, Belege und Spenden aller Jahre nach Text, Nummer oder Betrag, mit `~50` auch ungefähr (#705, braucht `buchhaltung.lesen`) |
| `list_accounting_entries`, `get_accounting_entry`, `get_accounting_ledger` | Buchungen (#694) mit Filtern und Summen, eine Buchung per Nummer oder UUID, Kontoblatt eines Geldkontos mit dem Bestand nach jeder Buchung (braucht `buchhaltung.lesen`). Den Verlauf liest `list_history_events` (`accounting_entry`, `accounting_document`) |
| `create_accounting_entry`, `update_accounting_entry`, `book_accounting_entry`, `delete_accounting_entry` | Einen Entwurf anlegen, eine Buchung ändern, einen Entwurf buchen oder löschen (braucht `buchhaltung.buchen`). Neu ist immer ein Entwurf, gebucht wird in einem eigenen Schritt, ohne Beleg mit Begründung. Konten und Kostenstellen per Name, Nummer oder Kürzel. Schreiben als Probelauf |
| `list_accounting_documents`, `get_accounting_document`, `update_accounting_document`, `delete_accounting_document` | Belege mit ihren Buchungen lesen, Art, Datum, Betrag und Aussteller ändern, einen Beleg ohne gebuchte Buchung löschen. Hochladen und Ansehen der Datei geht nur in Tutti. Schreiben als Probelauf |
| `list_accounting_recurring_entries`, `create_accounting_recurring_entry`, `update_accounting_recurring_entry`, `skip_accounting_recurring_date`, `delete_accounting_recurring_entry` | Wiederkehrende Buchungen (#1004, etwa Miete oder Versicherung): auflisten mit nächstem Termin, anlegen, ändern oder pausieren, einen Termin auslassen, löschen. Am Termin entsteht ein Entwurf (Ändern braucht `buchhaltung.buchen`). Schreiben als Probelauf |
| `get_accounting_bank_status`, `list_accounting_bank_transactions`, `get_accounting_bank_transaction`, `list_accounting_bank_imports` | Bankabgleich (#696): offene Umsätze und Saldo je Geldkonto mit dem, was die Differenz zu den Büchern erklärt, Umsätze der Kontoauszüge mit Vorschlägen, ein Umsatz auf Wunsch mit allem, was sich zuordnen lässt, eingelesene Auszüge (braucht `buchhaltung.lesen`). Von einer IBAN kommt nur der Hinweis |
| `match_accounting_bank_transaction`, `release_accounting_bank_transaction`, `delete_accounting_bank_import` | Umsätze Buchungen zuordnen, eine Zuordnung lösen, einen Auszug ohne zugeordnete Umsätze löschen (braucht `buchhaltung.buchen`). Eine neue Buchung aus einem Umsatz legt `create_accounting_entry` mit `bank_transactions` als Entwurf an. Den Kontoauszug lädt nur ein Mensch in Tutti hoch. Schreiben als Probelauf |
| `list_accounting_bank_rules`, `create_accounting_bank_rule`, `update_accounting_bank_rule`, `delete_accounting_bank_rule`, `get_accounting_csv_mapping`, `set_accounting_csv_mapping`, `delete_accounting_csv_mapping` | Bankregeln (Sachkonto und Kostenstelle zu einer IBAN oder einem Text) und die Spalten der CSV-Dateien eines Geldkontos lesen und pflegen. Schreiben braucht `buchhaltung.buchen`, als Probelauf |
| `list_accounting_proposals`, `get_accounting_proposal` | Vorschläge aus Käufen, Reparaturen und Kassenabrechnungen aller Gruppen (#697, #698) mit Beleg, Sachkonto, Kostenstelle und passendem Kontoumsatz, auf Wunsch mit den Buchungen, zu denen einer schon gehören kann (braucht `buchhaltung.lesen`) |
| `reject_accounting_proposal`, `reopen_accounting_proposal`, `link_accounting_proposal`, `confirm_accounting_proposal`, `catch_up_accounting_proposals` | Einen Vorschlag mit Grund ablehnen, wieder öffnen, mit einer vorhandenen Buchung verknüpfen, eine Änderung nach dem Buchen bestätigen, Käufe eines Zeitraums nachholen (braucht `buchhaltung.buchen`). Eine Buchung daraus legt `create_accounting_entry` mit `proposal` an. Schreiben als Probelauf |
| `list_my_expenses`, `get_my_expense`, `list_my_expense_cost_centers`, `update_my_expense`, `delete_my_expense`, `get_my_payout_details`, `forget_my_payout_details` | Eigene Auslagen (#699) mit ihrem Stand lesen, vor der Freigabe ändern, eine Rückfrage beantworten oder die Auslage löschen, die gemerkte Bankverbindung ansehen und vergessen (braucht `buchhaltung.auslagen`). Den Beleg hochladen und die IBAN eintragen geht nur in Tutti. Schreiben als Probelauf |
| `list_my_expense_drafts`, `get_my_expense_draft`, `create_my_expense_draft`, `update_my_expense_draft`, `submit_my_expense_draft`, `delete_my_expense_draft` | Eigene Auslagen vorbereiten (#707, braucht `buchhaltung.auslagen`): Der Assistent legt einen Entwurf an, auch unvollständig, das Mitglied fügt in Tutti unter „Meine Auslagen“ den Beleg hinzu. Einreichen können beide, der Assistent aber nur, wenn der Beleg schon da ist. Als Bankverbindung gilt die gemerkte. Schreiben als Probelauf |
| `list_accounting_expenses`, `get_accounting_expense`, `list_accounting_expense_members`, `list_accounting_expense_payments` | Auslagen aller Mitglieder nach Stand und Suchtext, eine Auslage per Nummer oder UUID, Mitglieder zur Auswahl, Zahlungsdateien (braucht `buchhaltung.lesen` oder `buchhaltung.buchen`, mit `buchhaltung.freigeben` nur, was auf die zweite Freigabe wartet). Von einer IBAN kommt nur der Hinweis |
| `update_accounting_expense`, `ask_about_accounting_expense`, `approve_accounting_expense`, `take_back_accounting_expense`, `reject_accounting_expense`, `pay_accounting_expense`, `take_accounting_expense_out` | Eine Auslage korrigieren, nachfragen, mit Sachkonto freigeben, die Freigabe zurücknehmen, mit Grund ablehnen, eine Überweisung von Hand eintragen, sie aus der Zahlungsdatei nehmen (braucht `buchhaltung.buchen`). Die zweite Freigabe gibt nur ein Mensch in Tutti. Schreiben als Probelauf |
| `create_accounting_expense_payment`, `book_accounting_expense_payment`, `cancel_accounting_expense_payment` | Freigegebene Auslagen zu einer Zahlungsdatei zusammenfassen, sie als ausgeführt eintragen oder verwerfen (braucht `buchhaltung.buchen`). Die Datei mit den Bankverbindungen lädt nur ein Mensch in Tutti herunter und gibt sie bei der Bank frei. Schreiben als Probelauf |
| `list_accounting_donors`, `list_accounting_donor_people`, `list_accounting_donations`, `get_accounting_donation`, `list_accounting_donation_entries` | Spender mit Summe und Spenden nach Jahr, Stand und Suchtext (#700), Personen der Mitgliederkartei zum Verknüpfen (braucht auch `mitglieder.lesen`), Einnahmen, zu denen eine Geldspende gehören kann |
| `create_accounting_donor`, `update_accounting_donor`, `delete_accounting_donor` | Spender anlegen, ändern oder mit der Mitgliederkartei verknüpfen, ohne Spenden löschen (braucht `buchhaltung.buchen`). Schreiben als Probelauf |
| `create_accounting_donation`, `donate_accounting_bank_transaction`, `update_accounting_donation`, `link_accounting_donation`, `delete_accounting_donation` | Spende erfassen, einen Geldeingang des Kontoauszugs als Spende eintragen (die Buchung bleibt ein Entwurf), ändern, einer Buchung zuordnen, löschen, solange sie nicht bestätigt ist (braucht `buchhaltung.buchen`). Schreiben als Probelauf |
| `list_accounting_donation_receipts`, `get_accounting_donation_receipt` | Zuwendungsbestätigungen nach Jahr mit Nummer, Betrag und Stand. Ausstellen, stornieren, herunterladen und verschicken macht nur ein Mensch in Tutti |
| `get_accounting_donation_setup`, `update_accounting_donation_setup` | Angaben des Vereins für die Bestätigungen und was noch fehlt, ändern mit `buchhaltung.einrichten`. Unterschrift, Unterzeichner und die Anzeige beim Finanzamt trägt nur ein Mensch ein. Schreiben als Probelauf |
| `get_accounting_status` | Ob eigene Käufe, Reparaturen und Kassenabrechnungen gebucht sind, für alle, die sie bearbeiten dürfen (`noten.schreiben`, `inventar.schreiben`, `organisation.kasse`); Nummer und Grund nur mit `buchhaltung.lesen` |
| `list_accounting_audits`, `get_accounting_audit`, `list_accounting_audit_entries` | Kassenprüfungen (#704) mit Stand, offenen Rückfragen und dem, was in den Büchern auffällt, dazu die Buchungen des Zeitraums (braucht `buchhaltung.lesen`). Prüfbericht und Belege gibt es nur in der Oberfläche und der API |
| `start_accounting_audit`, `draw_accounting_audit_sample`, `ask_accounting_audit_question`, `answer_accounting_audit_question` | Kassenprüfung anlegen, Stichprobe ziehen, Rückfrage stellen (braucht `buchhaltung.pruefen`) und beantworten (braucht `buchhaltung.buchen`). Schreiben als Probelauf. Abhaken, beanstanden, abschließen und löschen darf nur ein Mensch in Tutti |
| `get_accounting_locking`, `list_accounting_audit_log`, `check_accounting_integrity` | Wie weit die Bücher festgeschrieben sind, offene Monate und Aufbewahrungsfristen, das Protokoll der Bücher und die Prüfung, ob daran etwas verändert wurde (braucht `buchhaltung.lesen`). Festschreiben, ein Geschäftsjahr abschließen oder nach Ablauf der Aufbewahrung löschen darf nur ein Mensch in Tutti |
| `search_register_people` | Personen der Kartei suchen (Wörter in Name, Mitgliedsnummer, Ort und Kontakten; Status, Bereich, Funktion, Instrument oder eigenes Feld an einem Stichtag). Ausgetretene und Verstorbene kommen nur mit `former=true` oder einem Statusfilter, der Geburtstag nur mit Einwilligung. `unguarded` zeigt nur Minderjährige ohne Erziehungsberechtigte (#1260). Dieses und die folgenden Tools der Kartei brauchen `mitglieder.lesen`, ein weiteres Recht steht dabei; nur die Tools für die eigenen Daten kommen ohne aus |
| `get_register_person` | Stammblatt einer Person an einem Stichtag lesen (UUID, Mitgliedsnummer oder Name): Angaben, Kontakte, Einwilligungen, Status, Bereiche, Funktionen, Instrumente, eigene Felder. Interne Notiz, offener Zugangslink und Felder nur für Bearbeiter nur mit `mitglieder.bearbeiten`, Bankdaten nie |
| `create_register_person`, `update_register_person`, `set_register_consents` | Person anlegen (gleicher Name und gleiches Geburtsdatum gibt `409`, bis `confirm_duplicate` gesetzt ist), Angaben ändern (übergebene Kontakte ersetzen die ganze Liste), Einwilligungen eintragen, etwa von einem Papier (braucht `mitglieder.bearbeiten`). Schreiben als Probelauf |
| `add_register_period`, `update_register_period`, `switch_register_period`, `delete_register_period`, `bulk_register_periods` | Zeiträume für Status, Bereiche, Funktionen und Instrumente anlegen, ändern, an einem Stichtag wechseln und löschen, Status oder Bereich für bis zu 500 Personen vergeben oder beenden (braucht `mitglieder.bearbeiten`). Eine Funktion, die eine Rolle vergibt, lehnt die API mit `403` ab, einen Austritt, der spätere Zeiträume kürzen oder löschen würde, mit `409`; die Sammeländerung nennt je Person, warum sie übersprungen wird. Schreiben als Probelauf. Beendet ein Austritt oder Tod Beiträge, nennt schon der Probelauf sie (`would_end_fees`) und ihre Zahl (`would_end_fee_count`), ohne `mitglieder.beitraege` nur die Zahl (#1224). Bei einem Status spielt er den echten Aufruf durch, ohne zu speichern, und meldet deshalb auch dessen Ablehnung. Wird ein Austritt verschoben, geändert oder gelöscht, nennt `kept_ended_fee_count`, wie viele Beiträge beendet bleiben |
| `get_register_person_history`, `add_register_person_correction` | Verlauf einer Person lesen und eine Korrektur anhängen, frühere Einträge bleiben (braucht `mitglieder.bearbeiten`, die Person als UUID). Schreiben als Probelauf |
| `list_register_values`, `create_register_value`, `update_register_value`, `delete_register_value`, `reorder_register_values` | Wertelisten für Status, Bereiche, Funktionen, Qualifikationen und Beziehungen lesen, mit `mitglieder.einrichten` ändern, archivieren und ordnen. Löschen geht nur, solange kein Eintrag den Wert nutzt (sonst `409`). Welche Rolle eine Funktion vergibt, legt nur ein Mensch fest; die Gruppe eines Bereichs wirkt sofort auf die Mitgliedschaften. Schreiben als Probelauf |
| `list_register_user_candidates`, `link_register_user`, `unlink_register_user`, `revoke_register_access_link` | Konten ohne Eintrag in der Kartei auflisten (nur ID und Name), eine Person mit einem Konto verbinden (es kommt in die Gruppen ihrer Bereiche) oder die Verbindung lösen (von Hand vergebene Mitgliedschaften bleiben), einen offenen Zugangslink widerrufen (braucht `mitglieder.bearbeiten`). Verbinden und Lösen lehnt die API mit `403` ab, wenn eine Funktion der Person eine Rolle vergibt. `unlink_register_user` nimmt `wrong_link` (Vorgabe `false`), nur wenn das Konto nie zu dieser Person gehörte: Dann zählen seine Ausleihen und Helferkarten nicht zu ihr (#1152). Einen Zugangslink erstellt nur ein Mensch. Schreiben als Probelauf |
| `check_register_person_erasure` | Was das Löschen einer Person der Kartei in anderen Modulen berührt (#1152): offene Ausleihen, die es sperren (`blocked`), zurückgegebene Ausleihen, Helferkarten und Geburtstage des Ausschusses, dazu als Hinweis (`stays`) Ausleihen, bei denen nur der Name gleich ist, ohne Recht im anderen Modul nur die Anzahl (braucht `mitglieder.bearbeiten` oder `mitglieder.einrichten`). Ändert nichts, gelöscht wird nur in Tutti (#1078) |
| `update_my_register_entry`, `add_my_register_contact`, `update_my_register_contact`, `delete_my_register_contact` | Unter „Meine Daten“ die eigene Anschrift, Einwilligungen und Kontakte samt Weitergabe pflegen (braucht `mitglieder.selbst`), alles andere ändert, wer die Kartei führt. Er bekommt einen Hinweis ohne die Werte. Nur das Löschen ist ein Probelauf, der Rest schreibt sofort |
| `list_register_changes`, `resolve_register_change` | Offene Hinweise „Geänderte Daten“ auflisten (Person, Teil, wann und von wem, nie die Werte) und als erledigt abhaken (braucht `mitglieder.bearbeiten`). Das Abhaken schreibt sofort |
| `get_register_upcoming` | Was ansteht: Geburtstage (nur mit Einwilligung) und Jubiläen der nächsten Tage, Zahl der fälligen Ehrungen, ablaufende Nachweise. Ablaufende SEPA-Mandate nur mit `mitglieder.beitraege`, offene Hinweise nur mit `mitglieder.bearbeiten`, abgelaufene Aufbewahrungsfristen nur mit `mitglieder.einrichten` |
| `get_register_list`, `get_register_lineup` | Eine Liste der Kartei als Tabelle: Adressen, Telefon (nur für Verein oder Verband freigegebene Nummern), Geburtstage und Jubiläen (nur mit Einwilligung), Mitglieder je Bereich oder die Verbandsmeldung (nur Zahlen, keine Namen), höchstens 1000 Personen. Dazu, wie viele Personen an einem Stichtag welches Instrument spielen. PDF und CSV gibt es nur in Tutti |
| `list_register_fee_kinds`, `create_register_fee_kind`, `update_register_fee_kind`, `delete_register_fee_kind`, `get_register_fee_settings`, `update_register_fee_settings` | Beitragsarten und die Gläubiger-ID des Vereins lesen (braucht `mitglieder.beitraege` oder `.einrichten`) und ändern (braucht `mitglieder.einrichten`). Eine Beitragsart, die jemand hat, lässt sich nur archivieren. Schreiben als Probelauf |
| `list_register_person_fees`, `add_register_person_fee`, `update_register_person_fee`, `delete_register_person_fee` | Beiträge einer Person lesen und ändern, auch abweichender Betrag, Befreiung und wer den Familienbeitrag zahlt (braucht `mitglieder.beitraege`). Schreiben als Probelauf |
| `get_register_person_bank`, `update_register_person_bank` | Zahlungsart, BIC, Kontoinhaber und SEPA-Mandat einer Person lesen und ändern (braucht `mitglieder.beitraege`). Die IBAN kommt nur verkürzt, eintragen oder Bankdaten löschen kann sie nur ein Mensch. Jede Ansicht steht im Zugriffsprotokoll. Schreiben als Probelauf |
| `get_register_bank_log` | Zugriffsprotokoll der Bankdaten: wer wann welche angesehen, geändert oder gelöscht hat, nie ein Wert (braucht `mitglieder.protokoll`) |
| `list_register_honours`, `create_register_honour`, `create_default_register_honours`, `update_register_honour`, `delete_register_honour`, `reorder_register_honours` | Ehrungskatalog mit Regel und Jahren lesen, mit `mitglieder.einrichten` anlegen (auch die üblichen Stufen auf einmal, der Probelauf nennt die fehlenden), ändern, archivieren und ordnen. Eine Ehrung, die jemand hat, lässt sich nicht löschen (`409`). Schreiben als Probelauf |
| `list_register_person_honours`, `add_register_person_honour`, `update_register_person_honour`, `delete_register_person_honour`, `delete_register_certificate` | Ehrungen einer Person lesen, mit `mitglieder.bearbeiten` vorsehen, als verliehen eintragen, ändern und löschen, die Urkunde entfernen. Urkunde zeigen und hochladen geht nicht. Schreiben als Probelauf |
| `list_due_register_honours`, `plan_register_honours`, `award_register_honours`, `unplan_register_honours` | Wer in einem Jahr eine Ehrung erreicht (Stichtag 31. Dezember; `incomplete`, wenn der Beginn eines Zeitraums fehlt), mit `mitglieder.bearbeiten` mehrere auf einmal vorsehen, verleihen und wieder herausnehmen. Passt ein Eintrag nicht, ändert sich nichts. Schreiben als Probelauf |
| `submit_register_honours_topic` | Die Ehrungen eines Jahres als Thema für den Ausschuss notieren (braucht auch `ausschuss.schreiben`). Das Thema ist immer offen, vertraulich legt es nur ein Mensch an; jeder Aufruf erzeugt ein neues. Schreiben als Probelauf |
| `list_register_qualifications`, `list_register_person_qualifications`, `add_register_person_qualification`, `update_register_person_qualification`, `delete_register_person_qualification`, `delete_register_qualification_proof` | Qualifikationen des Vereins (auch nur die, die in den nächsten 60 Tagen ablaufen) oder einer Person lesen, mit `mitglieder.bearbeiten` eintragen, ändern und löschen, den Nachweis entfernen. Nachweis zeigen und hochladen geht nicht, beim erweiterten Führungszeugnis steht nur der Tag der Einsicht. Schreiben als Probelauf |
| `get_register_teacher`, `update_register_teacher`, `delete_register_teacher` | Ausbilder-Angaben einer Person lesen, mit `mitglieder.bearbeiten` ändern und entfernen. Den Stundensatz sieht und ändert nur, wer auch `mitglieder.beitraege` hat; Angaben mit Stundensatz entfernt auch nur er. Schreiben als Probelauf |
| `list_register_fields` | Eigene Felder des Stammblatts (#716) lesen: Name, Art, Optionen, Sichtbarkeit und Zahl der Werte; Felder nur für Bearbeiter nur mit `mitglieder.bearbeiten`. Dazu `create_register_field`, `update_register_field`, `delete_register_field`, `reorder_register_fields` (`mitglieder.einrichten`, Probelauf), `set_register_field_values` (Werte einer Person setzen, `mitglieder.bearbeiten`, Probelauf), `delete_register_person_photo` (`mitglieder.bearbeiten`, Probelauf) und `delete_my_register_photo` (`mitglieder.selbst`, Probelauf); Foto zeigen und hochladen geht nicht (Binärantwort, Upload) |
| `list_register_relations` | Beziehungen einer Person lesen (#716): Name der anderen Person, was sie für diese Person ist, ob sie extern oder erziehungsberechtigt ist. Dazu `add_register_relation` (zu einer Person der Kartei oder zu einer neuen externen Person mit Status „Extern“, `mitglieder.bearbeiten`, Probelauf), `remove_register_relation` (`mitglieder.bearbeiten`, Probelauf) und `list_my_register_people` (die Einträge, die man unter „Meine Daten“ pflegt, eigener und minderjährige Kinder); die Werkzeuge „my entry“ nehmen dafür den Parameter `person`. `get_my_register_entry` nennt auch die eigenen Bankdaten, die IBAN nur verkürzt, beim Eintrag einer minderjährigen Person nie (#1240) |
| `list_register_fee_runs`, `get_register_fee_run`, `create_register_fee_run`, `update_register_fee_run`, `delete_register_fee_run`, `exclude_from_register_fee_run` | Beitragsläufe (#720) lesen, einen Entwurf mit Vorschau ansehen, vorbereiten, ändern, löschen und einzelne Zahler ausnehmen (braucht `mitglieder.beitraege`). Abschließen, zurücknehmen und die Datei für die Bank herunterladen macht nur ein Mensch in Tutti. Schreiben als Probelauf |
| `list_register_fee_charges`, `list_register_fee_bank_matches`, `record_register_fee_payment`, `undo_register_fee_payment`, `waive_register_fee_charge`, `undo_register_fee_waiver`, `update_register_fee_charge`, `return_register_fee_debit`, `get_register_person_fee_account` | Offene, bezahlte und erlassene Beiträge (#720), passende Geldeingänge aus den Kontoauszügen (braucht auch das Leserecht der Buchhaltung), Zahlungen eintragen und zurücknehmen, einen offenen Beitrag mit Grund erlassen und den Erlass zurücknehmen (#1225), den nächsten Einzug an- oder abwählen, Rücklastschriften eintragen, Beitragskonto einer Person (braucht `mitglieder.beitraege`). Schreiben als Probelauf, eine IBAN kommt nie mit |
| `get_register_privacy`, `set_register_privacy` | Aufbewahrungsfristen der Kartei (#724) lesen, dazu wessen Frist vorbei ist (`due`) und wer an einem unbekannten Tag ausgetreten ist (`left_on_unknown`, #1256), und die Fristen ändern (braucht `mitglieder.einrichten`, Schreiben als Probelauf). Löschen kann ein Assistent niemanden |
| `list_accounts`, `get_account_stats` | Konten, die das Mitglied besitzt, mit Gruppen und Zählern gegen die Limits bzw. Statistik aller Gruppen eines Kontos samt Verlauf der letzten 90 Tage (nur Besitzer) |
| `list_account_exports`, `start_account_export` | Exporte eines Kontos auflisten bzw. einen Export im Hintergrund starten, standardmäßig ein Probelauf, `409` während ein Export läuft. Die ZIP-Datei lädt der Besitzer in Tutti herunter, nicht über MCP |
| `list_instruments`, `add_instrument`, `update_instrument`, `move_instrument`, `order_instruments`, `add_instrument_synonym`, `delete_instrument_synonym` | Die gemeinsame Instrumentenliste der Gruppe lesen (Register, Synonyme des Kontos und Standardsynonyme) und pflegen (#920): Instrument anlegen, Register ändern, verschieben, die Reihenfolge setzen, Synonyme des eigenen Kontos anlegen und löschen. Braucht `noten.schreiben`. Die Liste selbst ändern nur Gruppen einer Installation mit einem Konto (sonst `403`), Umbenennen und Löschen von Instrumenten ist dem App-Admin in Tutti vorbehalten. Standardsynonyme löscht kein Tool |
| `list_members`, `list_roles`, `list_permissions`, `list_role_log` | Mitglieder mit ihren Rollen, Rollen mit Berechtigungen und Zahl der Träger, vergebbare Berechtigungen und das Änderungsprotokoll, nur lesend (braucht das Recht, Rollen zu verwalten). Rollen und Rechte ändert nur eine Person in Tutti, die API lehnt jede Änderung über MCP mit `403` ab (#865). Ebenso Mitglieder aufnehmen und entfernen, einzelne Rollen geben und nehmen und aus der Gruppe austreten (#919): eigene Tools gibt es dafür nicht |
| `get_my_start_page`, `set_start_page_preferences`, `reset_start_page_preferences` | Startseite „Für mich“ einer Gruppe mit den eigenen offenen Punkten, Blöcke ordnen und ausblenden bzw. zurücksetzen, standardmäßig ein Probelauf |
| `get_overview`, `set_overview_preferences`, `reset_overview_preferences` | Kacheln einer Gruppe: alle Seiten, die das Mitglied öffnen darf, eigene Anordnung und ausgeblendete Kacheln (für die Apps) setzen bzw. zurücksetzen, standardmäßig ein Probelauf |
| `list_my_tasks` | Eigene offene Aufgaben aus allen Modulen einer Gruppe, nach Fälligkeit |
| `get_my_calendar`, `set_calendar_kinds`, `delete_my_calendar`, `delete_my_avatar` | Zustand des Kalender-Links (nie der Link selbst), Auswahl der Einträge ändern (Aufgaben, Schichten und Veranstaltungstage der Organisation, Aufgaben, Mitgliederversammlungen, Sitzungen und zugesagte Termine des Ausschusses), Link löschen, eigenes Profilbild entfernen, standardmäßig ein Probelauf. Den geheimen Link legt das Mitglied in Tutti an, er geht nie an einen Assistenten |
| `get_my_settings`, `update_my_settings`, `set_my_start_group`, `list_my_instruments`, `add_my_instrument`, `remove_my_instrument`, `set_my_score_columns`, `set_my_folder_recordings` | Persönliche Einstellungen des Mitglieds: Akzentfarbe, Farbmodus und Sprache der Weboberfläche, Startgruppe, eigene Instrumente (mit Auswahlliste, auch ohne Recht für das Notenarchiv), Spalten der Notenübersicht und Aufnahmen in „Meine Mappe“, standardmäßig ein Probelauf |
| `set_module_order`, `reset_module_order`, `get_usage` | Reihenfolge der Module einer Gruppe setzen bzw. zurücksetzen (standardmäßig ein Probelauf) und Zähler des Kontos gegen die Limits lesen (braucht `gruppe.verwalten`) |
| `get_group_settings`, `update_group_settings`, `set_group_slug`, `set_group_modules`, `delete_group_logo`, `delete_group_heading_font` | Einstellungen der Gruppe wie unter Verwaltung → Allgemein lesen und ändern (#918): Name und Druckdesign, Kurzname (die alte Adresse leitet weiter, danach den neuen `slug` als `group` übergeben), Module ein- und ausschalten (die Buchhaltung schaltet ein Mensch erstmals ein, #1078), Logo und Schmuckschrift entfernen. Die Änderungen sind standardmäßig ein Probelauf, geschrieben wird mit `dry_run=false` (braucht `gruppe.verwalten`). Logo und Schmuckschrift hochladen kann nur Tutti selbst |
| `get_statistics` | Statistik einer Gruppe (braucht `gruppe.verwalten` oder ein Schreibrecht in einem eingeschalteten Modul, liefert dann nur die Zahlen dieser Module) |
| `describe_api` | Routen der API unterhalb einer Gruppe. Ohne Suchtext eine Zeile je Route (Methode, Pfad, Kurztext), mit Suchtext auch Parameter und JSON-Schema. Passt der Text auf zu viel, kommen nur die Zeilen, dann mit einem längeren Teil des Pfads suchen |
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
- Schichtplan und Helfer (#588): `create_shifts`, `create_helpers`, `assign_helpers` und `create_checklist` folgen denselben Regeln wie `create_tasks`: standardmäßig ein Probelauf, Fehler schon dort unter `errors`, mit einem Fehler oder einer Rückfrage wird nichts geschrieben, beim Schreiben einzeln mit `failed` für Abgelehntes. `create_shifts` prüft Uhrzeiten im 15-Minuten-Raster, ein Ende oder „bis Schluss“ (`until_close`), Beginn ungleich Ende, 1 bis 99 Plätze und Schichten, die der Plan schon hat oder die doppelt in der Liste stehen; ein Ende vor dem Beginn liegt am nächsten Tag. Fehlende Tage legt es als Veranstaltungstag an, Aufbau- und Abbautage gibt man unter `days` mit ihrer Art an. Eine Schicht wählt `assign_helpers` über `shift_id` oder über Tag, Bereich und Beginn. Personen sucht es per Name in der Helferkartei wie Mitglieder bei `create_tasks`; passen mehrere oder keine, schreibt es nichts und fragt zurück (`ambiguous`, `unknown`), Fehlende legt man vorher mit `create_helpers` an. Überschneidungen der Schichten einer Person sind wie in der App erlaubt und stehen nur als Warnung unter `overlaps`. Schichten derselben Person zur selben Zeit in anderen offenen Projekten der Gruppe nennt die Antwort unter `overlaps_elsewhere`, nach dem Eintragen (#1182) und schon im Probelauf (#1257), beide Male gleich aufgebaut und nur als Hinweis. Jeder Eintrag nennt die Person mit `person_id` und `name`. Ohne `organisation.helfer` kennt der Probelauf den Namen nicht, wenn die Person noch nicht im Plan steht: Dann steht auch unter `name` ihre Id, nach dem Eintragen der Name. Lassen sich die anderen Projekte gerade nicht lesen, steht das unter `notes`. Der Probelauf wird ohne das nötige Recht schon vorher mit `403` abgelehnt.
- Ein Fest, das jedes Jahr wiederkommt, plant der Assistent so: einmal Schichtplan und Checklisten eintragen, das Projekt in der App als Vorlage speichern („Als Vorlage speichern“ oder `POST …/projects/<id>/template` über `call_api`), im nächsten Jahr mit `plan_from_template` planen und die Plätze mit `assign_helpers` besetzen.
- Feedback nach dem Fest (#620): `add_feedback` erfasst Punkte im Namen des Mitglieds, `evaluate_feedback` setzt Status und führt Doppeltes zusammen, `apply_feedback_to_template` trägt Einträge mit Status `adopt` in die Vorlage ein, damit das Projekt im nächsten Jahr sie hat. Alle drei sind standardmäßig ein Probelauf. `add_feedback` leitet für jeden Punkt eine `client_id` aus Mitglied, Projekt und Text ab, ein wiederholter Aufruf legt deshalb nichts doppelt an. Arbeitspakete, Checklisten und Aufgaben der Vorlage gibt `apply_feedback_to_template` mit Namen an (`package`, `checklist`, `task`, auch die Kurzschlüssel `p1`, `c1`, `t1` gehen); das Tool liest dafür die Vorlage (braucht `organisation.vorlagen`, auch für die Vorschau) und meldet unbekannte oder mehrdeutige Namen mit den vorhandenen; ohne Angabe entsteht eine Aufgabe ohne Arbeitspaket bzw. mit `checklist_name` eine neue Checkliste.
- „Meine Aufgaben“ liest `get_my_organisation_tasks`, die eigenen Aufgaben und Punkte ändern `set_my_task_status`, `add_my_task_note` und `check_my_checklist_item` mit dem Recht `organisation.eigene`. Alle schreibenden Tools dieses Abschnitts außer `update_task`, `check_items` und `update_checklist_item` sind standardmäßig ein Probelauf; `update_task` mit `status=done` nutzt die Route zum Abhaken. Der Probelauf prüft das Recht wie der echte Aufruf (403 ohne `organisation.schreiben`, `organisation.helfer` bei Kontakten). Die drei Tools für eigene Aufgaben und Punkte rufen die API direkt auf und gelten für jede zugewiesene Aufgabe, auch eine vor mehr als 14 Tagen erledigte; ihr Probelauf nennt eine nicht in „Meine Aufgaben“ aufgeführte ID unter `hint`, die API entscheidet beim echten Aufruf (409 für entfallene Aufgaben und abgeschlossene Projekte).

Neue Routen der API erreicht `call_api` ohne weitere Änderung. Dateien werden nicht übertragen: Uploads sind nicht möglich, Downloads liefern keine Datei.

### Ausschuss und der Schalter „Vertraulich“

Der Assistent liest die Sitzungen, Protokolle, Beschlüsse und Aufgaben des Ausschusses (#602) mit den Rechten des Mitglieds: `list_meetings`, `get_meeting`, `search_minutes`, `list_committee_tasks` und `list_decisions` brauchen `ausschuss.lesen`, ist das Modul ausgeschaltet, antworten sie mit `404` und nennen den Ausschuss. Die Antworten sind kurz und tragen die Ids für den nächsten Aufruf; eine Notiz in einer Liste ist gekürzt, den vollen Text liefert `get_meeting`.

- **Vertrauliches bekommt ein Assistent nie.** Ein Punkt oder Thema mit dem Schalter „Vertraulich“ (Hinweis am Schalter: „Nur für Berechtigte, nicht für KI-Assistenten“) bleibt dem Assistenten verborgen, samt seinen Beschlüssen, Aufgaben, Dokumenten, Suchtreffern, Einträgen im Verlauf und Zählungen, **auch wenn das Mitglied `ausschuss.vertraulich` hat**. Einzige Ausnahme: `get_signatures` sagt mit `confidential_left_out`, dass einem geschlossenen Protokoll vertrauliche Punkte fehlen, nie wie viele oder welche, damit niemand etwas unterschreibt, das der Assistent für vollständig hält (#1360). Grund: Was der MCP-Server liefert, geht an den Anbieter des KI-Modells.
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
- **Satzung und Ordnungen (#858).** Die Tools `list_bylaws` bis `diff_bylaw_versions` gehen über die API mit den Rechten des Mitglieds (Lesen: `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen`, Entwürfe und Schreiben: `ausschuss.vorlagen`, sonst `403`). Die schreibenden Tools sind standardmäßig ein Probelauf. Beschließen, Inkraftsetzen und die Übernahme einer Satzungsänderung aus einem Beschluss gibt es über den Assistenten nicht (die API antwortet mit `403`), das macht ein Mitglied in Tutti; Löschen geht mit `delete_bylaw` und `delete_bylaw_version` (nur ohne beschlossene Fassung bzw. einen Entwurf, Probelauf als Standard).
- **Sitzungen, Wahlen und Unterschriften (#864).** Die Tools `get_minutes` bis `delete_election` gehen mit den Rechten des Mitglieds über die API. Der Assistent darf Protokolle schreiben und bearbeiten, solange sie ein Entwurf sind (Entscheidung vom 14.12.2026); jedes schreibende Tool, auch das Löschen, ist standardmäßig ein Probelauf. Gesperrt bleiben Abschließen, Unterschreiben und Wiedereröffnen (`set_meeting_status` nimmt nur `planned`, `running` und `review`, die API antwortet bei abgeschlossenen Protokollen mit `403`), das Übernehmen eines Wahlergebnisses und das Senden an den Ausschuss. Dateien (Dokumente hochladen, PDFs) gibt es nicht als Tool.
- **Prompts** geben die Schritte vor: `prepare_meeting` (Argumente `day`, `group`): letzte Sitzung und offene Aufgaben lesen, `plan_meeting` als Probelauf zeigen, Themen und Übernahmen mit dem Mitglied klären, erst nach Rückfrage mit `dry_run=false` planen. `write_minutes` (Argumente `notes`, optional `meeting`, `group`): Stichworte in Ergebnisse, Beschlüsse und Aufgaben mit Personen und Fristen verwandeln, ohne etwas zu erfinden, den Probelauf als Tabelle zeigen, erst nach Rückfrage eintragen und sagen, dass das Abschließen ein Mitglied in Tutti macht. Clients ohne Prompts finden dieselben Schritte in den Beschreibungen der Tools.
- **Alte Protokolle übernehmen (#603).** `plan_meeting` mit `imported=true` legt eine übernommene Sitzung an, die gleich im Zustand „Entwurf“ (Status `review`) steht und sofort beschreibbar ist: der Tag liegt in der Vergangenheit (mit `imported` ist ein künftiger Tag ein Fehler; ohne `imported` nennt der Probelauf für einen vergangenen Tag den Hinweis, für ein altes Protokoll `imported=true` zu setzen), die Rubriken kommen aus der Vorlage (Standardvorlage oder `template`), Themenvorschläge und offene Punkte der letzten Sitzung werden nicht übernommen, niemand wird eingeladen, der Titel ist Pflicht. `write_minutes` legt in einer übernommenen Sitzung mit `new_items` (ein Punkt, den es in der Rubrik schon gibt, steht im Probelauf unter `skipped`) (je `section`, `title`, optional `preparation`) zuerst die Punkte an; Ergebnisse, Beschlüsse und Aufgaben nennen sie mit dem genauen Titel. Aufgaben einer übernommenen Sitzung entstehen gleich als erledigt, zählen nie als offen und lösen keine Mail aus; `get_meeting` und `list_meetings` zeigen `imported`. Beide Tools sind Probelauf als Standard, und jede Antwort nennt am Ende, dass ein Mitglied in Tutti „Übernahme abschließen“ drückt und das Original-PDF anhängt: Der Assistent lädt keine Dateien hoch und schließt nie ab (`import-close` antwortet über den Assistenten mit `403`).
- **Prompt `import_minutes`** (Argumente `source`, optional `group`): Word-Datei lesen, vertrauliche Inhalte (Personalthemen, Angaben über Kinder) erkennen und dann abbrechen und den einfachen Weg ohne Assistenten empfehlen, `plan_meeting(imported=true)` als Probelauf zeigen, erst nach Rückfrage anlegen, `write_minutes` als Probelauf zeigen und erst nach Rückfrage eintragen. Nichts erfinden, Wortlaut behalten, Unklares unter „Ergebnis“ stehen lassen statt Aufgaben oder Beschlüsse zu raten, Zuständige nur wenn eindeutig, Termine ohne Jahr nicht raten. Entscheidungen aus #603: vollständig übernommen werden Protokolle ab 2026, ältere nur als PDF auf dem einfachen Weg; Protokolle mit Vertraulichem werden vorher durchgesehen und im Zweifel ohne Assistenten übernommen, das PDF als vertrauliches Dokument.
- Die Rechte in `list_groups` (aus `GET /me` des Servers) nennen `ausschuss.vertraulich` nicht, auch wenn das Mitglied es hat.

### Buchhaltung: vorbereiten ja, festlegen nein

Der Assistent liest in der Buchhaltung (#707) alles, was das Mitglied lesen darf, und bereitet vor: Buchungen als Entwurf, die Zuordnung von Kontoumsätzen, Vorschläge, Kostenstellen, Auslagen. Er arbeitet in der Gruppe, die die Buchhaltung führt, mit den Rechten des Mitglieds. Ein Kassenprüfer liest also auch über den Assistenten nur.

- **Probelauf als Standard.** Jedes schreibende Tool zeigt zuerst, was entstehen würde, und schreibt erst mit `dry_run=false`.
- **Gebucht wird nur aus einem Entwurf.** Neue Buchungen, auch die zu einer Spende, entstehen als Entwurf. Erst `book_accounting_entry` bucht ihn, und nur, wenn das Mitglied das will.
- **Nur in Tutti selbst:** eine Buchung stornieren, festschreiben, ein Geschäftsjahr abschließen oder nach Ablauf der Aufbewahrung löschen, Zuwendungsbestätigungen ausstellen, stornieren und verschicken, die zweite Freigabe einer Auslage, die Zahlungsdatei für die Bank, das Abhaken und Abschließen einer Kassenprüfung und das Bestätigen einer Kassenabrechnung. Die API lehnt das für jeden Aufruf über den Assistenten mit `403` ab, auch über `call_api`.
- **Keine Dateien.** Belege, Berichte als PDF, Excel oder CSV und Kontoauszüge lassen sich über den Assistenten weder herunterladen noch hochladen.
- **Auslagen:** Der Assistent legt einen Entwurf an, das Mitglied fügt den Beleg in Tutti hinzu. Ohne Beleg wird nichts eingereicht.
- **Bankdaten:** Eine IBAN bekommt der Assistent nur verkürzt. Wohin das Geld einer Auslage geht und welche IBAN ein Geldkonto hat, trägt ein Mensch in Tutti ein, der Assistent kann es nicht ändern.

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
# Nur Entra ID: Metadaten der Anmeldung, token_endpoint ist <Adresse des Servers>/token
curl -s https://noten.example.org/.well-known/oauth-authorization-server/mcp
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
| Entra: Neuanmeldung nach etwa einer Stunde, im Anmeldeprotokoll (*Nicht interaktive Benutzeranmeldungen*) steht `90009` | Der Connector stammt aus der Zeit vor dem Update oder der Proxy gibt `/.well-known/oauth-authorization-server` nicht weiter ([Erneuern der Anmeldung](#erneuern-der-anmeldung-bei-entra-id)) |
| Anmeldung klappt, danach `401` mit `error="invalid_token"` | `aud` des Tokens passt nicht zu `MCP_OIDC_AUDIENCE` (etwa die Client-ID statt der Resource oder umgekehrt), der Aussteller passt nicht (bei Entra Tokens v1, Schritt 4 fehlt) oder das Mitglied ist in keiner Gruppe aus `OIDC_REQUIRED_GROUPS` |
| Der Assistent findet die Anmeldung nicht | Der Proxy ersetzt die Antwort `401` durch eine eigene Fehlerseite, `WWW-Authenticate` fehlt |
| Der Container startet nicht, Exit-Code `78` | Eine Variable fehlt oder passt nicht zum Anbieter, das Log nennt sie |
| Der Assistent arbeitet nicht als App-Admin, im Browser stimmt es | Die Gruppe oder App-Rolle aus `OIDC_ADMIN_GROUPS` fehlt im Token bzw. bei Userinfo; bei PocketID und Gateways den Scope `groups` anfragen, bei Entra die Rolle an `Tutti MCP` zuweisen |
| `503` mit `Retry-After` auf `/mcp`, Antwort „The MCP server is restarting“ | Der Container des MCP-Servers läuft gerade nicht, und der Proxy gibt die Anfrage so lange der App, die an seiner Stelle antwortet (etwa Traefik mit Labels am Container). Bei fester Weiterleitung oder eigenem Host meldet stattdessen der Proxy den Fehler, meist `502`. Nach einem Update dauert das bis zu einer Minute. Passiert es ohne Update, im Log des Containers nachsehen und die Speichergrenze prüfen: Der Server braucht im Leerlauf rund 440 MB, 1 GB ist angemessen |
| „Tutti hat nicht innerhalb von … Sekunden geantwortet“ | Eine Abfrage an die Datenbank dauerte länger als 110 Sekunden und wurde beendet, oder die ganze Anfrage länger als 120 Sekunden. Nach einer Änderung erst nachsehen, ob sie gespeichert ist |

## Sicherheit und Grenzen

- Der Server nimmt nur Access-Tokens des Anbieters mit der eigenen Audience an, auch mit `DEMO_MODE` keine Demo-Tokens. Es gibt kein Token, das der Betreiber verteilt oder rotiert, und keine Rechte aus der Umgebung.
- Den Server nur hinter TLS betreiben, sonst ist das Token im Netz lesbar. Ausnahme ist ein Gateway, das ihn über ein internes Netz erreicht, in dem nur eigene Dienste hängen.
- Die meisten schreibenden Tools zeigen zuerst nur, was sich ändern würde (`dry_run=true`, Standard), und speichern erst mit `dry_run=false`. Tools ohne `dry_run` schreiben sofort. Alles erscheint im Protokoll unter dem Namen des Mitglieds, das angemeldet ist.
- Löschen: Tools, die löschen (Gegenstände, Kategorien, Inventuren, Freigaben, Anhänge, Wartungseinträge, Reservierungen eines Gegenstands), nennen im Probelauf nur, was verschwindet; gelöscht wird erst beim zweiten Aufruf mit `dry_run=false`. Tools, die löschen, endgültig buchen und ausbuchen, eine Inventur abschließen, aussondern, eine Prüfungsstichprobe ziehen oder einen Setlist-Link ersetzen, sind als zerstörend gekennzeichnet (`destructiveHint`), damit ein Assistent vorher nachfragen kann (#1080).
- Nicht möglich: Dateien hoch- oder herunterladen, Konten und Routen außerhalb einer Gruppe.
