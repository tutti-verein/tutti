# Datenmodelle

Alle Anfrage- und Antwortmodelle der API und alle Aufzählungen. Die Endpunkte, die sie verwenden, stehen in [endpunkte.md](endpunkte.md), die Konventionen (IDs, Zeiten, `null`) in der [README](README.md).

Lesehilfe: **Pflicht** gilt für Anfragen (das Feld muss im Body stehen). In Antworten sind alle Felder immer vorhanden, ein fehlender Wert ist `null`. `Typ?` bedeutet „oder `null`“. Die Tabellen nennen Grenzen nur, wo sie im Alltag auffallen. Die längste Eingabe und die erlaubten Werte jedes Felds stehen im Schema [openapi-v1.json](openapi-v1.json).

## Aufzählungen

### Role

Rolle in einer Gruppe.

| Wert | Bedeutung |
|---|---|
| `member` | Mitglied |
| `editor` | Notenwart |

`Role` fasst nur zusammen, welche Stufe jemand hat. Die Standardrollen `board` (Vorstand), `committee` (Ausschuss), `inventar` (Inventarwart) und `organisation` (Organisation) gehören nicht dazu: Wer nur sie trägt, hat `role` `member`. Was jemand darf, steht in `permissions`. Ein App-Admin ohne Mitgliedschaft in einer Gruppe erscheint dort mit `editor`.

### AccountState

Zustand eines Kontos, vom App-Admin gesetzt.

| Wert | Bedeutung |
|---|---|
| `active` | normal |
| `read_only` | nur lesen: Schreiben ist in allen Gruppen des Kontos gesperrt, Lesen und Export gehen weiter |
| `deletion` | zur Löschung freigegeben: die Gruppen sind ausgeblendet |

### QuotaMetric

Was für ein Konto gezählt wird.

| Wert | Bedeutung |
|---|---|
| `storage` | Speicher in Bytes: Stimmen, laufende Importe, Logos und Schriften |
| `members` | Mitglieder aller Gruppen des Kontos, eine Person einmal |
| `groups` | Gruppen des Kontos |
| `import_pages` | Importseiten in diesem Monat |
| `vision_pages` | Seiten der Bildanalyse in diesem Monat |

### ExportState

Fortschritt eines Exportauftrags.

| Wert | Bedeutung |
|---|---|
| `queued` | wartet |
| `running` | läuft |
| `done` | fertig, das ZIP liegt bereit |
| `failed` | fehlgeschlagen, `error` nennt den Grund |

### ScoreSetStatus

Wie vollständig die Stimmen eines Notensatzes sind.

| Wert | Bedeutung |
|---|---|
| `complete` | alle Stimmen sind da |
| `incomplete` | es fehlen Stimmen |
| `missing` | keine Stimmen vorhanden (so entstehen Notensätze aus dem Bestandsimport) |

### SetlistKind

Art einer Setlist. Was ein Auftritt ist (Konzert, Probe, Umzug …), steht im Typ.

| Wert | Bedeutung |
|---|---|
| `event` | Auftritt oder Probe, mit einem Typ der Gruppe ([SetlistTypeOut](#setlisttypeout)). Ersetzt `concert`, `rehearsal` und `parade` (brechend, #853) |
| `repertoire` | Mappe: aktuelles Repertoire ohne Datum und Ort. Wird nie gespielt, jeder Notensatz steht nur einmal darin. Die Art ist nach dem Anlegen fest. Neuer Wert |

### SetlistSortMode

Reihenfolge der Stücke einer Setlist. Neu.

| Wert | Bedeutung |
|---|---|
| `manual` | Reihenfolge wie gespeichert (Standard, bei allen Setlists außer Mappen immer) |
| `alphabetical` | nur Mappen: Stücke nach Titel sortiert, jeweils zwischen zwei Überschriften. Der Server speichert die Reihenfolge, `rows` ist schon sortiert |

### SetlistStatus

| Wert | Bedeutung |
|---|---|
| `planned` | geplant, bearbeitbar |
| `played` | gespielt, eingefroren und schreibgeschützt |

### SetlistEntryKind

Art einer Zeile in einer Setlist.

| Wert | Bedeutung |
|---|---|
| `piece` | ein Stück aus dem Archiv |
| `heading` | eine Zwischenüberschrift, zum Beispiel „Pause“ |

### ImportJobStatus

Stand eines Auftrags des Import-Assistenten.

| Wert | Bedeutung |
|---|---|
| `queued` | wartet auf die Verarbeitung |
| `running` | wird verarbeitet |
| `done` | fertig, kann geprüft werden |
| `failed` | fehlgeschlagen, `message` nennt den Grund. Der Auftrag lässt sich nur noch löschen |

### Paper

Papier des PDF-Drucks im Modul Organisation, immer quer (Query `paper`).

| Wert | Bedeutung |
|---|---|
| `a4` | A4 quer (Standard) |
| `a3` | A3 quer |

### ShiftMarks

Markierungen im PDF des Schichtplans (Query `marks` an `shift-plan.pdf`). Mit jeder Markierung steht eine Legende im unteren Rand. Telefonnummern und Notizen erscheinen nie.

| Wert | Bedeutung |
|---|---|
| `none` | keine Markierung, das PDF ist unverändert (Standard) |
| `gaps` | roter gestreifter Balken an jeder Schicht mit weniger eingeteilten Personen als benötigt, dazu die Zahl der fehlenden Plätze („2 fehlen“). Gezählt wie `figures.open`: Platzhalter befreundeter Gruppen und vorläufige Einteilungen zählen als besetzt |
| `unasked` | gelb hinterlegter Name jeder eingeteilten Person der Helferkartei, die für das Projekt noch nicht gefragt wurde (keine Anfrage oder Status `open`). Platzhalter und gelöschte Personen nie. Nur mit `organisation.helfer`, sonst markiert `unasked` nichts (kein Fehler) |
| `both` | `gaps` und `unasked` |

---

## Fehler

### ErrorOut

Antwort auf jede Anfrage, die nicht klappt (Status 400 und höher), siehe [README](README.md#fehler).

| Feld | Typ | Bedeutung |
|---|---|---|
| `detail` | [ErrorDetail](#errordetail) | was schiefging |

### ErrorDetail

Einige Codes bringen weitere Felder mit, sie stehen in der Tabelle der [README](README.md#fehler) und beim Endpunkt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `code` | Text | danach handelt die App, zum Beispiel `version_conflict`; einen unbekannten Code behandelt sie wie den Status |
| `message` | Text | Text zum Anzeigen, in der Sprache der Anfrage |
| `errors` | Liste von [ErrorField](#errorfield) | abgelehnte Felder der Anfrage, leer, wenn es um keines geht |

### ErrorField

Ein abgelehntes Feld der Anfrage.

| Feld | Typ | Bedeutung |
|---|---|---|
| `field` | Text | Name des Feldes oder Parameters, in Listen und Objekten der Weg dorthin (`entries.2.title`) |
| `message` | Text | was daran nicht stimmt |

## Profil

### ServerInfo

Antwort von `GET /server`, ohne Anmeldung.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Name der Installation (`INSTANCE_NAME`, Standard `Tutti`) für die Serverliste der App |
| `api_versions` | Liste von Text | Unterstützte API-Versionen, heute `["v1"]`. Fehlt die Version der App, bittet sie um ein Update des Servers oder der App |
| `issuer` | Text? | Aussteller der Access-Tokens, so wie er in `iss` steht (`OIDC_API_ISSUER`, leer = `OIDC_ISSUER`) |
| `discovery_url` | Text | Discovery-Dokument des Anbieters (`<issuer>/.well-known/openid-configuration`) mit Autorisierungs-, Token- und Logout-Endpunkt |
| `client_id` | Text | Client-ID der App beim Anbieter (`OIDC_API_CLIENT_ID`, ohne Wert gleich `audience`) |
| `audience` | Text | Wert, den die Access-Tokens in `aud` tragen müssen (`OIDC_API_AUDIENCE`) |
| `scopes` | Liste von Text | Scopes für die Anmeldung, genau so anzufordern, nie fest in der App. Der Betreiber stellt sie ein (`OIDC_API_SCOPES`, leer = `OIDC_SCOPES`, sonst Voreinstellung des Anbieters). Bei PocketID, Authelia und generischem Anbieter `openid`, `profile`, `email`, `groups`, bei Authentik `openid`, `profile`, `email`, bei Entra `openid`, `profile`, `email` und der Scope der eigenen API (z. B. `api://<client-id>/access_as_user`) |
| `deployment_mode` | Text | Immer `selfhost`: Tutti läuft nur auf eigenem Server. Bleibt, damit bestehende Apps weiterlaufen |
| `features` | Liste von Text | Eingeschaltete Funktionen. Bekannt: `score_sync` (Offline-Abgleich über `GET /g/{slug}/sync`), `inventory_sync` (Offline-Abgleich des Inventars über `GET /g/{slug}/inventory/sync`, wo die Gruppe das Modul eingeschaltet hat), `organisation_sync` (Offline-Abgleich der Planung über `GET /g/{slug}/organisation/sync`, wo die Gruppe das Modul eingeschaltet hat, #451), `committee_sync` (Offline-Abgleich des Ausschusses über `GET /g/{slug}/committee/sync`, wo die Gruppe das Modul eingeschaltet hat, #601), `accounting_sync` (Offline-Abgleich der Buchhaltung über `GET /g/{slug}/accounting/sync` und der eigenen Auslagen über `GET /g/{slug}/accounting/my-expenses/sync`, wo die Gruppe das Modul eingeschaltet hat; dann nehmen Auslagen, Zählungen und Ausgaben einer Kasse auch eine `client_id` an und `GET /g/{slug}/organisation/sync` liefert die Kassen, #706), `idempotency_keys` (eine schreibende Anfrage mit dem Header `Idempotency-Key` darf wiederholt werden, siehe [Schreiben ohne doppelte Einträge](README.md#schreiben-ohne-doppelte-einträge), #1061), `quotas` (Kontingente gelten, `409` mit `quota_exceeded` ist möglich), `short_links` (Kurzlinks in QR-Codes, `GET /links/{code}`), `group_slug_redirects` (alte Kurznamen einer Gruppe leiten auf den aktuellen weiter: `/g/{alt}/…` und `/api/v1/g/{alt}/…` antworten für Berechtigte mit 302 bei GET/HEAD, sonst 307 und `Location` mit dem neuen Kurznamen, für alle anderen mit 404 wie bei einem unbekannten; die App folgt der Weiterleitung und speichert den neuen Kurznamen, #830), `calendar_feed` (Kalender-Abo per geheimem Link über `/me/calendar`, nur solange der Betreiber es eingeschaltet hat, #604), `demo` (Demo-Installation: Die App zeigt die Demo-Benutzer aus `GET /demo/users` statt der Anmeldung beim Anbieter, siehe [Anmeldung in der Demo](ablaeufe.md#anmeldung-in-der-demo)). Unbekannte Werte ignoriert die App. Der frühere Schlüssel `app_membership` entfällt: Mitglieder nimmt der Vorstand im Web auf, die API hat dafür keinen Endpunkt. Eine App zeigt keinen Weg zum Beitreten und setzt keinen Schlüssel dafür voraus |
| `source_url` | Text? | Quellcode dieser Installation (AGPL), `null` ohne Angabe |
| `short_link_url` | Text | Muster der Kurzlinks in QR-Codes, `{code}` steht für den Code (z. B. `https://noten.example.org/l/{code}`). Daran erkennt die App gescannte Links dieses Servers. Neues Feld |
| `app_redirect_uri` | Text | Redirect-URI der nativen Apps, immer `tutti://oauth` und für jede Installation gleich. Der Betreiber trägt sie beim Identitätsanbieter als Redirect-URI des App-Clients ein, die App darf sie mit ihrer eigenen vergleichen. Authelia unterstützt sie nicht (erlaubt nur `http`/`https`), dort ist keine App-Anmeldung möglich. Neues Feld |
| `languages` | Liste von Text | Sprachen der Texte und Meldungen, heute `["de", "en"]`. Die App sendet eine davon als `Accept-Language`, die Antworten nennen ihre in `Content-Language`, siehe [Sprache](README.md#sprache). Neues Feld |
| `default_language` | Text | Sprache für Anfragen, die keine von `languages` wünschen (`DEFAULT_LANGUAGE`). Neues Feld |
| `mcp` | [`McpInfo`](#mcpinfo)? | Angaben, mit denen ein Mitglied einen KI-Assistenten mit dem MCP-Server verbindet, `null`, solange der Betreiber weder `MCP_OIDC_CLIENT_ID` noch `MCP_GATEWAY_URL` gesetzt hat. Die App zeigt daraus dieselbe Anleitung wie die Profilseite im Web. Enthält nichts Geheimes (öffentlicher Client mit PKCE). Neues optionales Feld |

### McpInfo

Teil von [`ServerInfo`](#serverinfo), Feld `mcp`. Der Assistent meldet sich als das Mitglied an und darf nur, was dieses Mitglied darf.

| Feld | Typ | Bedeutung |
|---|---|---|
| `url` | Text | Adresse, die das Mitglied im Assistenten einträgt: hinter einem Gateway die des Servers im Gateway (`MCP_GATEWAY_URL`), sonst die des MCP-Servers (`MCP_PUBLIC_URL`, ohne Wert Basisadresse der Installation plus `/mcp`) |
| `client_id` | Text? | Client-ID des öffentlichen OAuth-Clients „Tutti MCP“ beim Identitätsanbieter (`MCP_OIDC_CLIENT_ID`), ohne Client-Secret einzutragen. `null` hinter einem Gateway, das den Client hält |
| `gateway` | Wahrheitswert | `true`, wenn sich die Mitglieder über ein MCP-Gateway verbinden statt direkt. Neues Feld |
| `assistants` | Liste von [`McpAssistantInfo`](#mcpassistantinfo) | Assistenten, deren Callback-Adressen der Betreiber beim Anbieter eingetragen hat (hinter einem Gateway: die dort freigegebenen), in der Reihenfolge von `MCP_ASSISTANTS`. Leer, wenn der Betreiber keinen genannt hat |

### McpAssistantInfo

Ein Assistent in [`McpInfo`](#mcpinfo).

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | Schlüssel: `claude`, `chatgpt`, `gemini`, `copilot`, `mistral` oder `perplexity`. Unbekannte Werte ignoriert die App |
| `label` | Text | Anzeigename, z. B. `Claude`, `ChatGPT`, `Gemini`, `Microsoft Copilot`, `Le Chat (Mistral)`, `Perplexity` |

### DemoUserInfo

Ein Demo-Benutzer, als der sich die App anmelden kann. Antwort von `GET /demo/users`, auch Teil von [`DemoToken`](#demotoken).

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | Kennung für `POST /demo/token` |
| `name` | Text | erfundener Anzeigename |
| `label` | Text | Name der Rolle in der Sprache der Anfrage |
| `description` | Text | eine Zeile in der Sprache der Anfrage, was der Benutzer darf |

### DemoTokenRequest

Body von `POST /demo/token`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `user` | Text | `key` eines Benutzers aus `GET /demo/users` (Pflicht) |

### DemoToken

Antwort von `POST /demo/token`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `access_token` | Text | Token für `/api/v1`, als Bearer senden |
| `token_type` | Text | immer `Bearer` |
| `expires_in` | Zahl | Lebensdauer in Sekunden (43200, 12 Stunden) |
| `user` | [DemoUserInfo](#demouserinfo) | der Benutzer, für den der Token gilt |

### Me

Antwort von `GET /me`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Benutzers |
| `display_name` | Text | Anzeigename |
| `email` | Text? | E-Mail-Adresse, wenn der Anbieter sie liefert |
| `is_admin` | Wahrheitswert | App-Admin. Hält jede Berechtigung in jeder Gruppe der Instanz |
| `accent` | Text | Schlüssel der Akzentfarbe: `petrol`, `red`, `orange`, `yellow`, `blue`, `purple` |
| `color_mode` | Text? | eigener Farbmodus der Oberfläche: `light`, `dark` oder `system`. `null`: keine Wahl, das Gerät entscheidet. Neues optionales Feld (#922) |
| `language` | Text? | eigene Sprache der Weboberfläche: `de` oder `en`. `null`: der Browser entscheidet. Die API antwortet unabhängig davon nach `Accept-Language`. Neues optionales Feld (#922) |
| `start_group` | Text? | Slug der Gruppe, die die Startseite sofort öffnet, `null` zeigt die Gruppenliste. Neues optionales Feld (#922) |
| `avatar_path` | Text? | Pfad des Profilbilds (mit Token abrufen), `null` heißt: Initialen zeigen |
| `score_columns` | Liste von Text? | Felder der Notenliste neben dem Titel, `null` für den Standard |
| `onboarding` | [OnboardingInfo](#onboardinginfo) | Einrichten des Profils nach dem ersten Login, wie im Web |
| `show_recordings` | Wahrheitswert | „Meine Mappe“ zeigt zu jedem Stück den Link zur Aufnahme, gewählt auf der Mappenseite oder mit `PUT /g/{slug}/folder/recordings`. Neues optionales Feld (#530) |
| `groups` | Liste von [GroupInfo](#groupinfo) | Gruppen des Benutzers |

### MePatch

Body von `PATCH /me` (#922). Nur gesendete Felder ändern sich, alle sind optional.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `accent` | Text | nein | Schlüssel einer Akzentfarbe der Palette (siehe `accent` in [Me](#me)). `null` und unbekannte Werte lehnt der Server mit `422` ab |
| `color_mode` | Text? | nein | `light`, `dark` oder `system`. `null` nimmt die Wahl zurück |
| `language` | Text? | nein | `de` oder `en`. `null` überlässt die Sprache wieder dem Browser |

### StartGroupIn

Body von `PUT /g/{slug}/profile/start-group`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `start` | Wahrheitswert | ja | `true` öffnet diese Gruppe gleich nach der Anmeldung, `false` nimmt das zurück (nur wenn sie die Startgruppe ist) |

### StartGroupOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `start` | Wahrheitswert | ob diese Gruppe jetzt die Startgruppe ist |

### OwnInstrumentIn

Body von `POST /g/{slug}/profile/instruments`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `instrument_id` | UUID | ja | Id eines Instruments, siehe `GET /g/{slug}/profile/instruments/options` |
| `tuning` | Text? | nein | Stimmung, z. B. „B“. Leer für jede Stimmung. Höchstens 20 Zeichen. Bei der Partitur ignoriert |
| `part` | Text? | nein | Stimme, z. B. „2“ oder „Solo“. Leer für jede Stimme. Höchstens 20 Zeichen. Bei der Partitur ignoriert |

### OwnInstrumentOut

Ein Instrument im eigenen Profil.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Eintrags (für `DELETE …/profile/instruments/{member_instrument_id}`) |
| `instrument_id` | UUID | Id des Instruments |
| `instrument_name` | Text | Name des Instruments |
| `tuning` | Text? | Stimmung, `null` für jede |
| `part` | Text? | Stimme, `null` für jede |

### InstrumentOptionOut

Ein Instrument, das ein Mitglied seinem Profil hinzufügen kann.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Instruments |
| `name` | Text | Name des Instruments |
| `is_score` | Wahrheitswert | die Partitur, sie kennt weder Stimmung noch Stimme |

### OnboardingState

Wo der Benutzer beim Einrichten seines Profils nach dem ersten Login steht.

| Wert | Bedeutung |
|---|---|
| `welcome` | neuer Benutzer: Willkommenshinweis mit „Profil einrichten“ zeigen |
| `open` | „Später“ gewählt: nur einen dezenten Hinweis auf die offenen Schritte zeigen |
| `done` | Profil eingerichtet, nichts mehr zeigen |
| `skipped` | übersprungen, nichts mehr zeigen |

Nur Benutzer, die sich zum ersten Mal anmelden (Web oder App), beginnen mit `welcome`. Wer vor dem Onboarding schon angemeldet war, hat `done`.

### OnboardingInfo

Teil von [Me](#me) und Antwort von `PUT /me/onboarding`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `state` | [OnboardingState](#onboardingstate) | Stand des Onboardings |
| `pending` | Bool | `true`, solange die App auf das Profil hinweisen soll: `welcome` oder `open` und ein Schritt offen |
| `steps` | Liste von [OnboardingStepInfo](#onboardingstepinfo) | Schritte in ihrer Reihenfolge, nur bei `welcome` und `open` gefüllt, sonst leer |

### OnboardingStepInfo

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | fester Schlüssel des Schritts, derzeit nur `instruments` (eigene Instrumente wählen) |
| `label` | Text | Name des Schritts in der Oberfläche |
| `done` | Bool | in mindestens einer Gruppe des Benutzers erledigt |

### AvatarOut

Antwort nach dem Hochladen des eigenen Profilbilds (#611).

| Feld | Typ | Bedeutung |
|---|---|---|
| `avatar_path` | Text? | Pfad des neuen Bildes (`/api/v1/me/avatar?v=<Prüfsumme>`), mit Token abzurufen |

### OnboardingInput

| Feld | Typ | Bedeutung |
|---|---|---|
| `state` | Text, **Pflicht** | `open` (später), `done` (eingerichtet) oder `skipped` (übersprungen). `welcome` setzt nur der erste Login |

### GroupInfo

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | ID der Gruppe, für Aufrufe, die eine Gruppe über die ID nennen (etwa der Empfänger einer Inventarfreigabe) |
| `slug` | Text | Kurzname der Gruppe, Teil jedes Gruppenpfads |
| `name` | Text | Name der Gruppe |
| `membership_id` | UUID? | Mitgliedschaft des Benutzers in dieser Gruppe (#1347). Damit erkennt die App den eigenen Eintrag, wo eine Antwort Personen über `membership_id` nennt, etwa in der Teilnahme einer Sitzung. `null` für den App-Admin ohne Mitgliedschaft |
| `role` | [Role](#role) | Stufe des Benutzers in dieser Gruppe (Zusammenfassung: `editor` mit der Rolle Notenwart, sonst `member`). Kennt weder Vorstand noch Modulrollen, zum Anzeigen dient `role_names`. Für den App-Admin ohne Mitgliedschaft `editor` |
| `role_names` | Liste von Text | Namen der Rollen des Benutzers in dieser Gruppe zum Anzeigen: zuerst Vorstand, dann die Rollen der Module, dann eigene Rollen der Gruppe nach Name. „Mitglied“ nur, wenn er sonst keine Rolle hat. Für den App-Admin ohne Mitgliedschaft leer |
| `modules` | Liste von [ModuleInfo](#moduleinfo) | eingeschaltete Module in Anzeigereihenfolge: die Reihenfolge, die die Gruppenverwalter gesetzt haben (#738, `PUT /g/{slug}/modules/order`), sonst die Standardreihenfolge |
| `read_only` | Bool | Das Konto der Gruppe ist nur lesbar: jede schreibende Anfrage antwortet `403`. Die App sperrt dann ihre Bedienelemente |
| `permissions` | Liste von Text | Berechtigungen des Benutzers in dieser Gruppe, alle seine Rollen zusammen (zum Beispiel `noten.schreiben`). Für den App-Admin alle Berechtigungen des Katalogs, auch ohne Mitgliedschaft. Die App blendet damit Bedienelemente aus, durchgesetzt wird immer auf dem Server |

### AccountOut

Ein Konto, dessen Besitzer der Benutzer ist.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | |
| `name` | Text | |
| `state` | [AccountState](#accountstate) | Zustand des Kontos |
| `groups` | Liste von [AccountGroupOut](#accountgroupout) | Gruppen des Kontos, nach Name |
| `leading_groups` | Liste von [LeadingGroupOut](#leadinggroupout) | Module, die dem ganzen Verein gehören und nur in einer Gruppe laufen (#691) |
| `usage` | Liste von [UsageOut](#usageout) | alle Zähler des Kontos mit Grenze und Füllstand |

### AccountGroupOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `slug` | Text | Kurzname der Gruppe |
| `name` | Text | |

### LeadingGroupOut

Ein Modul, das nur in einer Gruppe des Kontos läuft, mit dieser Gruppe (#691).

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | Kennung des Moduls |
| `label` | Text | Name des Moduls für die Oberfläche |
| `group` | [AccountGroupOut](#accountgroupout) oder `null` | die führende Gruppe, `null`, solange noch keine Gruppe das Modul eingeschaltet hat |
| `enabled` | Wahrheitswert | die führende Gruppe hat das Modul eingeschaltet |

### LeadingGroupIn

Body von `PUT /accounts/{account_id}/modules/{key}/group` (#691).

| Feld | Typ | Bedeutung |
|---|---|---|
| `group` | Text | Kurzname einer Gruppe des Kontos, die das Modul ab jetzt führt |

### AccountBooksOut

Die Bücher eines Rechtsträgers im Konto (#1390). Antwort der Routen `/accounts/{account_id}/books`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | |
| `name` | Text | der Rechtsträger, bei den Büchern des Vereins der Name des Kontos |
| `main` | Wahrheitswert | die Bücher des Vereins selbst, sie lassen sich weder umbenennen noch löschen |
| `groups` | Liste von [AccountGroupOut](#accountgroupout) | Gruppen, die darin buchen |
| `leading_group` | [AccountGroupOut](#accountgroupout) oder `null` | die Gruppe, deren Rollen entscheiden, wer die Bücher sieht, `null`, solange es keine gibt |
| `enabled` | Wahrheitswert | die führende Gruppe hat die Buchhaltung eingeschaltet |
| `deletable` | Wahrheitswert | niemand hat bisher darin gearbeitet |

### AccountBooksIn

Body von `POST /accounts/{account_id}/books` (#1390).

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Name des Rechtsträgers, höchstens 200 Zeichen |
| `group` | Text | Kurzname der Gruppe, die diese Bücher ab jetzt führt |

### AccountBooksPatch

Body von `PATCH /accounts/{account_id}/books/{books_id}` (#1390).

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | neuer Name des Rechtsträgers, höchstens 200 Zeichen |

### BooksGroupIn

Body von `POST /accounts/{account_id}/books/{books_id}/groups` (#1390).

| Feld | Typ | Bedeutung |
|---|---|---|
| `group` | Text | Kurzname einer Gruppe des Kontos |

### StatsOut

Die Statistik einer Gruppe, nur gezählt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `snapshot_day` | Datum? | Tag des neuesten Nachtlaufs, `null` vor der ersten Nacht |
| `current` | Objekt Name → Zahl | Werte dieses Tages: `sets_complete`, `sets_incomplete`, `sets_missing` (Notensätze nach Status), `parts` (Stimmen), `storage_bytes`, `setlists`, `members`, `active_7` und `active_30` (aktive Mitglieder in 7 und 30 Tagen) |
| `last_30_days` | Objekt Name → Zahl | Summen der letzten 30 Tage: `downloads`, `import_jobs`, `import_pages`, `import_wait_seconds`, `import_run_seconds`, `import_parts`, `import_parts_unchanged` |
| `downloads_per_day` | Liste von [DayValue](#dayvalue) | Downloads je Tag, Tage ohne Download fehlen |
| `top_score_sets` | Liste von [TopScoreSetOut](#topscoresetout) | meistgeladene Notensätze der letzten 30 Tage, höchstens 10 |
| `import_unchanged_percent` | Zahl? | Anteil der Stimmen, die die Prüfmaske unverändert bestätigt hat, in Prozent. Eine laufende Trefferquote der Stimmenerkennung |
| `import_average_wait_seconds` | Zahl? | mittlere Wartezeit eines Imports in der Warteschlange |
| `import_average_run_seconds` | Zahl? | mittlere Dauer der Verarbeitung |
| `modules` | Liste von [ModuleStatsOut](#modulestatsout) | Kennzahlen der eingeschalteten Module, die welche anmelden (derzeit `noten`, `inventar`, `organisation` und `ausschuss`, Schlüssel siehe [Endpunkte, noten](endpunkte.md#kennzahlen-des-moduls-noten), [Endpunkte, inventar](endpunkte.md#kennzahlen-des-moduls-inventar), [Endpunkte, organisation](endpunkte.md#kennzahlen-des-moduls-organisation) und [Endpunkte, ausschuss](endpunkte.md#kennzahlen-des-moduls-ausschuss)). Neues Feld, immer vorhanden |

### ModuleStatsOut

Die Kennzahlen eines Moduls in der Statistik.

| Feld | Typ | Bedeutung |
|---|---|---|
| `module` | Text | Schlüssel des Moduls |
| `label` | Text | Name des Moduls |
| `figures` | Liste von [ModuleFigureOut](#modulefigureout) | die Kennzahlen |

### ModuleFigureOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | fester Bezeichner der Kennzahl |
| `label` | Text | Beschreibung in der Sprache der Anfrage |
| `value` | Zahl | der Wert |
| `kind` | Text | `snapshot` (Stand des Tages) oder `last_30_days` (Summe der letzten 30 Tage) |

### DayValue

| Feld | Typ | Bedeutung |
|---|---|---|
| `day` | Datum | der Tag |
| `value` | Zahl | der Wert an diesem Tag |

### TopScoreSetOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `title` | Text | Titel des Stücks |
| `downloads` | Zahl | Anzahl der Downloads in den letzten 30 Tagen |

### InstrumentSection

Register eines Instruments (#904), in der Reihenfolge einer Partitur.

| Wert | Bedeutung |
|---|---|
| `partitur` | Partitur/Direktion |
| `holz` | Holz |
| `blech` | Blech |
| `schlagwerk` | Schlagwerk |
| `sonstiges` | Sonstiges |

### InstrumentSynonymOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Synonyms |
| `synonym` | Text | die Schreibweise |
| `tuning` | Text? | die Stimmung, die die Schreibweise trägt (etwa `B`), sonst `null` |
| `scope` | Text | `standard` gilt in jedem Konto, `own` nur im Konto der Gruppe |

### InstrumentOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Instruments |
| `name` | Text | Name ohne Stimmung |
| `section` | [InstrumentSection](#instrumentsection) | Register |
| `position` | Zahl | Platz in der Liste, aufsteigend (bis #1275 `sort_order`) |
| `synonyms` | Liste von [InstrumentSynonymOut](#instrumentsynonymout) | die Synonyme, die für den Aufrufer gelten, alphabetisch |

### InstrumentListOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `instruments` | Liste von [InstrumentOut](#instrumentout) | die Liste in Partiturreihenfolge |
| `can_add` | Bool | ob der Aufrufer die Liste selbst ändern darf: `false` für eine Gruppe in einer Installation mit mehreren Konten und für jeden, der sie nur für das Inventar liest |

### InstrumentCreateIn

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text, **Pflicht** | Name ohne Stimmung, ohne Beachtung der Groß- und Kleinschreibung eindeutig |
| `section` | [InstrumentSection](#instrumentsection) | Register, Standard `sonstiges` |
| `after` | Text? | Platz: leer für hinter das letzte Instrument des Registers, `start` für ganz oben, sonst die Id des Instruments, dem es folgt |

### InstrumentOrderIn

| Feld | Typ | Bedeutung |
|---|---|---|
| `ids` | Liste von UUID, **Pflicht** | die Instrumente von vorn nach hinten, fehlende folgen dahinter |

### InstrumentMoveIn

| Feld | Typ | Bedeutung |
|---|---|---|
| `direction` | Text, **Pflicht** | `up` oder `down` |

### InstrumentSectionIn

| Feld | Typ | Bedeutung |
|---|---|---|
| `section` | [InstrumentSection](#instrumentsection), **Pflicht** | das neue Register |

### InstrumentUpdateIn

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | neuer Name ohne Stimmung |
| `section` | [InstrumentSection](#instrumentsection) | neues Register |

Mindestens eines der Felder ist nötig, sonst `422`.

### SynonymIn

| Feld | Typ | Bedeutung |
|---|---|---|
| `synonym` | Text, **Pflicht** | die Schreibweise, in ihrem Geltungsbereich eindeutig |

### AccountOwnerOut

Ein Besitzer eines Kontos.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Benutzers, `user_id` der Besitzer-Endpunkte |
| `display_name` | Text |  |
| `email` | Text oder `null` |  |

### AdminAccountOut

Ein Konto, wie der App-Admin es sieht.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID |  |
| `name` | Text |  |
| `state` | [AccountState](#accountstate) | Zustand des Kontos |
| `owners` | Liste von [AccountOwnerOut](#accountownerout) | Besitzer |
| `groups` | Liste von [AccountGroupOut](#accountgroupout) | Gruppen des Kontos |
| `leading_groups` | Liste von [LeadingGroupOut](#leadinggroupout) | Module, die dem ganzen Verein gehören und nur in einer Gruppe laufen (#691) |
| `quota_profile_id` | UUID oder `null` | Kontingent-Profil, `null` für keins |
| `quota_overrides` | Objekt | eigene Grenzen des Kontos, die vor das Profil gehen: Zähler ([QuotaMetric](#quotametric)) auf Wert (Bytes bei `storage`) |

### AdminAccountDetailOut

Ein Konto mit allem, was seine Seite im App-Admin zeigt (#970). Enthält alle Felder von [AdminAccountOut](#adminaccountout) und zusätzlich:

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID |  |
| `name` | Text |  |
| `state` | [AccountState](#accountstate) | Zustand des Kontos |
| `owners` | Liste von [AccountOwnerOut](#accountownerout) | Besitzer |
| `groups` | Liste von [AccountGroupOut](#accountgroupout) | Gruppen des Kontos |
| `leading_groups` | Liste von [LeadingGroupOut](#leadinggroupout) | Module, die dem ganzen Verein gehören und nur in einer Gruppe laufen (#691) |
| `quota_profile_id` | UUID oder `null` | Kontingent-Profil, `null` für keins |
| `quota_overrides` | Objekt | eigene Grenzen des Kontos, die vor das Profil gehen |
| `usage` | Liste von [UsageOut](#usageout) | alle Zähler des Kontos mit ihren Grenzen |
| `quota_history` | Objekt Name → Liste von [DayValue](#dayvalue) | Verlauf der letzten 90 Tage je Zähler: `quota_storage`, `quota_members`, `quota_groups`, `quota_import_pages` |
| `exports` | Liste von [ExportOut](#exportout) | Exporte des Kontos, neueste zuerst |

### AdminAccountStatsOut

Die Kennzahlen eines Kontos in der Übersicht des App-Admins, nie ein Titel oder eine Person (#970).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID? | Id des Kontos, für `GET /admin/accounts/{account_id}` |
| `name` | Text |  |
| `groups` | Zahl | Zahl der Gruppen des Kontos |
| `figures` | Objekt | jüngste Werte, über die Gruppen summiert: `sets_complete`, `sets_incomplete`, `sets_missing`, `parts`, `storage_bytes`, `setlists`, `members`, `active_7`, `active_30` |
| `quota` | Objekt | jüngste Kontingent-Werte des Kontos nach Name (`quota_storage` und so weiter) |
| `modules` | Liste von [ModuleStatsOut](#modulestatsout) | Kennzahlen der Module, die mindestens eine Gruppe eingeschaltet hat |

### AdminGeneralOut

Die allgemeinen Angaben der Installation (#970).

| Feld | Typ | Bedeutung |
|---|---|---|
| `instance_name` | Text | Name der Installation (`INSTANCE_NAME`) |
| `base_url` | Text | öffentliche Adresse (`BASE_URL`) |
| `oidc_provider` | Text | `pocketid`, `authentik`, `authelia`, `entra` oder `generic` |
| `build` | [AdminBuildOut](#adminbuildout) | der laufende Stand |
| `changelog_url` | Text? | Seite des Releases oder Liste der Releases, `null` ohne `SOURCE_URL` |
| `source_url` | Text? | `SOURCE_URL` der Installation, `null` ohne Angabe |
| `license` | Text | SPDX-Kennung der Lizenz von Tutti, `AGPL-3.0-or-later` |
| `license_url` | Text? | Lizenztext im Quellcode-Repository, `null` ohne `SOURCE_URL` |
| `mail` | [AdminMailOut](#adminmailout) | Stand des E-Mail-Relays |

### AdminBuildOut

Was der laufende Stand über sich weiß (#970).

| Feld | Typ | Bedeutung |
|---|---|---|
| `version` | Text? | Version `YYYY.MM.N`, `null` bei einem Entwicklungsstand |
| `revision` | Text? | vollständiger Commit, `null` wenn unbekannt |
| `created` | Text? | Bauzeit als ISO 8601, `null` wenn unbekannt |
| `previous_tag` | Text? | Release, ab dem die Änderungen zählen, `null` für keins |
| `changes` | Liste von [AdminChangeOut](#adminchangeout) | Änderungen seit `previous_tag`, neueste zuerst |

### AdminChangeOut

Eine Änderung im Changelog (#970).

| Feld | Typ | Bedeutung |
|---|---|---|
| `subject` | Text | Betreff des Commits |
| `commit` | Text? | kurzer Hash, im öffentlichen Image `null` |
| `category` | Text? | Schlüssel der Kategorie der Release-Notes, `null` bei Ständen ohne Kategorien |

### AdminMailOut

Der E-Mail-Relay der Installation ohne sein Passwort (#970).

| Feld | Typ | Bedeutung |
|---|---|---|
| `enabled` | Wahrheitswert | `false` ohne `SMTP_HOST` und `SMTP_FROM_ADDRESS` |
| `host` | Text | Adresse des Relays |
| `port` | Zahl | Port der Verbindung |
| `security` | Text | `starttls`, `ssl` oder `none` |
| `login` | Wahrheitswert | ob ein Benutzername gesetzt ist |
| `sender` | Text? | Absenderadresse, `null` solange der Versand aus ist |
| `verify_tls` | Wahrheitswert | ob das Zertifikat geprüft wird |
| `plain_login` | Wahrheitswert | `true`, wenn das Passwort unverschlüsselt über das Netz geht |

### AccountCreateIn

Body von `POST /admin/accounts`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text, **Pflicht** | Name des Kontos |
| `owner_email` | Text, **Pflicht** | E-Mail-Adresse des ersten Besitzers, der sich schon einmal angemeldet hat |

### AccountUpdateIn

Body von `PATCH /admin/accounts/{account_id}`; mindestens ein Feld, sonst `422`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | neuer Name |
| `state` | [AccountState](#accountstate) | neuer Zustand: `active`, `read_only` oder `deletion` |

### AccountGroupMoveIn

Body von `POST /admin/accounts/{account_id}/groups`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `group_id` | UUID, **Pflicht** | Gruppe, die mit ihren Stücken in das Konto zieht |

### AccountOwnerIn

Body von `POST /admin/accounts/{account_id}/owners`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `email` | Text, **Pflicht** | E-Mail-Adresse eines Benutzers, der sich schon einmal angemeldet hat |

### AccountImportOut

Antwort von `POST /admin/accounts/import`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `account` | [AdminAccountOut](#adminaccountout) | das neue Konto |
| `notes` | Liste von Text | was sich nicht übernehmen ließ, auf Deutsch, oft leer |

### GroupCreateIn

Body von `POST /admin/groups`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text, **Pflicht** | Anzeigename der Gruppe |
| `slug` | Text? | Kurzname für die Adresse, ohne Angabe aus dem Namen abgeleitet |
| `account_id` | UUID oder `null` | Konto der Gruppe, ohne Angabe das älteste Konto |

### AdminGroupOut

Eine vom App-Admin angelegte Gruppe.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID |  |
| `slug` | Text |  |
| `name` | Text |  |
| `account_id` | UUID | Konto der Gruppe |

### QuotaProfileIn

Body von `POST /admin/quota-profiles` und `PUT /admin/quota-profiles/{profile_id}`. Eine Grenze ohne Wert (`null` oder weggelassen) ist unbegrenzt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text, **Pflicht** | Name, unter den Profilen eindeutig |
| `max_storage_bytes` | Zahl oder `null` | Speicher in Bytes |
| `max_members` | Zahl oder `null` | Mitglieder |
| `max_groups` | Zahl oder `null` | Gruppen |
| `max_import_pages_month` | Zahl oder `null` | Importseiten im Monat |
| `max_vision_pages_month` | Zahl oder `null` | Seiten der Bildanalyse im Monat |
| `modules` | Liste von Text | Schlüssel der enthaltenen Module, leer für alle Module |

### QuotaProfileOut

Ein Kontingent-Profil: die Felder von [QuotaProfileIn](#quotaprofilein) und die Id.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text, **Pflicht** | Name, unter den Profilen eindeutig |
| `max_storage_bytes` | Zahl oder `null` | Speicher in Bytes |
| `max_members` | Zahl oder `null` | Mitglieder |
| `max_groups` | Zahl oder `null` | Gruppen |
| `max_import_pages_month` | Zahl oder `null` | Importseiten im Monat |
| `max_vision_pages_month` | Zahl oder `null` | Seiten der Bildanalyse im Monat |
| `modules` | Liste von Text | Schlüssel der enthaltenen Module, leer für alle Module |
| `id` | UUID |  |

### AccountQuotaIn

Body von `PUT /admin/accounts/{account_id}/quota`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `profile_id` | UUID oder `null` | Kontingent-Profil des Kontos, `null` für keins |
| `overrides` | Objekt | eigene Grenzen, die vor das Profil gehen: Zähler ([QuotaMetric](#quotametric)) auf Wert (Bytes bei `storage`) |

### CatalogPieceIn

Body von `POST /admin/catalog` und `PUT /admin/catalog/{piece_id}`; ein nicht genanntes Feld wird geleert.

| Feld | Typ | Bedeutung |
|---|---|---|
| `title` | Text, **Pflicht** | Titel des Stücks |
| `composer` | Text oder `null` | Komponist |
| `arranger` | Text oder `null` | Arrangeur |
| `publisher` | Text oder `null` | Verlag |
| `genre` | Text oder `null` | Genre |
| `gema_work_number` | Text oder `null` | GEMA-Werknummer |

### CatalogPieceOut

Ein Referenzstück: die Felder von [CatalogPieceIn](#catalogpiecein) und die Id.

| Feld | Typ | Bedeutung |
|---|---|---|
| `title` | Text, **Pflicht** | Titel des Stücks |
| `composer` | Text oder `null` | Komponist |
| `arranger` | Text oder `null` | Arrangeur |
| `publisher` | Text oder `null` | Verlag |
| `genre` | Text oder `null` | Genre |
| `gema_work_number` | Text oder `null` | GEMA-Werknummer |
| `id` | UUID |  |

### CatalogListOut

Antwort von `GET /admin/catalog`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [CatalogPieceOut](#catalogpieceout) | Stücke nach Titel |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### GroupModulesIn

Body von `PUT /g/{slug}/settings/modules` (#918).

| Feld | Typ | Bedeutung |
|---|---|---|
| `modules` | Liste von Text | Schlüssel der Module, die danach eingeschaltet sind; nicht genannte Module sind aus, ihre Daten bleiben |

### GroupModuleSwitchOut

Ein Modul mit seinem Zustand in `GroupSettingsOut` (#918).

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | Kennung des Moduls |
| `label` | Text | Name des Moduls für die Oberfläche |
| `enabled` | Wahrheitswert | für die Gruppe eingeschaltet |
| `available` | Wahrheitswert | das Kontingentprofil des Kontos enthält das Modul; ein anderes lässt sich nicht einschalten |
| `leading_group` | Text oder `null` | Name einer anderen Gruppe des Kontos, die das Modul führt; es läuft dort und lässt sich hier nicht einschalten. `null` bei jedem anderen Modul (#691) |

### GroupSettingsIn

Body von `PUT /g/{slug}/settings` (#918).

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Anzeigename der Gruppe, nicht leer |
| `print_primary_color` | Text | Hauptfarbe der Drucke als `#rrggbb` |
| `print_accent_color` | Text | Akzentfarbe der Drucke als `#rrggbb` |
| `print_font` | Text | Schrift der Drucke, ein Schlüssel aus `print_fonts` der Einstellungen |

### GroupSettingsOut

Einstellungen einer Gruppe unter Verwaltung → Allgemein (#918), Antwort von `GET /g/{slug}/settings` und aller schreibenden Routen darunter.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Anzeigename |
| `slug` | Text | Kurzname, Teil jedes Gruppenpfads |
| `print_primary_color` | Text | `#rrggbb` |
| `print_accent_color` | Text | `#rrggbb` |
| `print_font` | Text | Schlüssel der Druckschrift, einer aus `print_fonts` |
| `print_fonts` | Liste von Text | Schlüssel der Druckschriften zur Wahl |
| `modules` | Liste von [GroupModuleSwitchOut](#groupmoduleswitchout) | jedes Modul in Standardreihenfolge |
| `logo_name` | Text oder `null` | Name der hochgeladenen Logodatei, leer ohne Logo oder wenn unbekannt |
| `has_logo` | Wahrheitswert | die Gruppe hat ein Logo |
| `logo_uploaded_at` | Zeitpunkt oder `null` | wann das Logo hochgeladen wurde |
| `heading_font_name` | Text oder `null` | Anzeigename der Schmuckschrift, leer ohne |

### GroupSlugIn

Body von `PUT /g/{slug}/settings/slug` (#918).

| Feld | Typ | Bedeutung |
|---|---|---|
| `slug` | Text | neuer Kurzname, normalisiert wie beim Anlegen; die alte Adresse leitet weiter |

### GroupStatsOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `slug` | Text | Kurzname der Gruppe |
| `name` | Text | Name der Gruppe |
| `stats` | [StatsOut](#statsout) | die Statistik der Gruppe |

### AccountStatsOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `groups` | Liste von [GroupStatsOut](#groupstatsout) | alle Gruppen des Kontos |
| `quota_history` | Objekt Name → Liste von [DayValue](#dayvalue) | Verlauf der letzten 90 Tage je Zähler: `quota_storage`, `quota_members`, `quota_groups`, `quota_import_pages` |

### UsageOut

Ein Zähler eines Kontos.

| Feld | Typ | Bedeutung |
|---|---|---|
| `metric` | [QuotaMetric](#quotametric) | welcher Zähler |
| `used` | Zahl | aktueller Wert (Bytes beim Speicher) |
| `limit` | Zahl? | Grenze, `null` heißt unbegrenzt (auch wenn der Betreiber keine Grenzen eingeschaltet hat) |
| `percent` | Zahl? | Anteil der Grenze in Prozent, `null` ohne Grenze |
| `level` | Text | `ok`, `warning` (ab 80 Prozent) oder `full` (neue Uploads und Importe werden abgelehnt) |

### ExportOut

Ein Exportauftrag eines Kontos oder, seit #924, eines Teils einer Gruppe (`/g/{slug}/export/{module}`); die Felder sind dieselben.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | |
| `status` | [ExportState](#exportstate) | Fortschritt |
| `created_at` | Zeitpunkt | |
| `finished_at` | Zeitpunkt? | wann er fertig oder fehlgeschlagen ist |
| `expires_at` | Zeitpunkt? | bis wann das ZIP bereitliegt |
| `size_bytes` | Zahl? | Größe des ZIP |
| `error` | Text? | warum ein Export fehlgeschlagen ist, in der Sprache der Anfrage |

### ExportPage

Antwort von `GET /accounts/{account_id}/exports`, `GET /g/{slug}/export/{module}`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [ExportOut](#exportout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### ExportPartOut

Ein Teil einer Gruppe, den das Mitglied für sich exportieren darf (`GET /g/{slug}/export`, #924).

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | Modulschlüssel oder `allgemein` für die Kerndaten der Gruppe; der Wert für `{module}` in `/g/{slug}/export/{module}` |
| `name` | Text | Name des Teils, auf Deutsch |

### PermissionOut

Eine Berechtigung, die eine Rolle vergeben kann.

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | fester Bezeichner, `<bereich>.<aktion>`, zum Beispiel `noten.schreiben` |
| `label` | Text | kurze Beschreibung in der Sprache der Anfrage |
| `module` | Text? | Schlüssel des Moduls, dem sie gehört, `null` für den Kern |

### RoleOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | |
| `name` | Text | |
| `standard` | Bool | Standardrolle (`member`, `board`, `committee`, `editor`, `inventar`, `organisation`): Die App verwaltet sie, sie ist schreibgeschützt |
| `permissions` | Liste von Text | Schlüssel der Berechtigungen, sortiert |
| `member_count` | Zahl | Anzahl der Mitglieder, die die Rolle tragen |

### RoleInput

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text, **Pflicht** | in der Gruppe eindeutig (ohne Beachtung der Groß- und Kleinschreibung), höchstens 60 Zeichen |
| `permissions` | Liste von Text | Schlüssel aus `GET /permissions`, Standard leer |

### MemberOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Mitgliedschaft |
| `display_name` | Text | |
| `email` | Text? | |
| `role_ids` | Liste von UUID | Ids der Rollen, die das Mitglied trägt |
| `register_role_ids` | Liste von UUID | Der Teil von `role_ids`, den die Mitgliederverwaltung vergeben hat, weil eine Funktion läuft (Herkunft `register`, #714). Diese Rollen enden mit der Funktion und lassen sich nicht von Hand entziehen; alle übrigen sind von Hand vergeben (`manual`). Leer, wenn keine Funktion eine Rolle gibt |

### MemberRolesInput

| Feld | Typ | Bedeutung |
|---|---|---|
| `role_ids` | Liste von UUID, **Pflicht** | die Rollen, die das Mitglied von jetzt an trägt, mindestens eine |

### MemberCandidateOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Benutzers, `user_id` von `POST /members` |
| `display_name` | Text | |
| `email` | Text? | |

### MemberAddInput

| Feld | Typ | Bedeutung |
|---|---|---|
| `user_id` | UUID, **Pflicht** | ein Benutzer aus `GET /members/candidates` |
| `email` | Text? | die Adresse, mit der `GET /members/candidates?email=` den Benutzer gefunden hat; nötig, wenn er ohne Gruppe wartet und die Installation mehrere Konten hat (#1125) |
| `role_ids` | Liste von UUID | die Rollen des neuen Mitglieds, nur für einen Aufrufer mit `gruppe.rollen` (sonst `403`). Ohne Angabe startet es als `Mitglied` |

### OpenLoansOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `total` | Zahl | Zahl der offenen Ausleihen über alle Arten |
| `phrase` | Text? | die Zahlen je Art als Satzteil, `null` ohne offene Ausleihen |

### LeaveOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `open_loans` | [OpenLoansOut](#openloansout) | was das Mitglied noch zurückgeben muss, der Austritt gilt trotzdem |

### RoleLogEntry

| Feld | Typ | Bedeutung |
|---|---|---|
| `at` | Zeitpunkt | |
| `actor` | Text | Name des Benutzers, der geändert hat, zum Zeitpunkt der Änderung |
| `action` | Text | `role.create`, `role.update`, `role.delete`, `member.add` (Aufnahme im Web oder durch die Mitgliederverwaltung), `member.roles`, `member.remove`, `member.role_added` und `member.role_removed` (Rolle aus einer Funktion der Mitgliederverwaltung vergeben bzw. entzogen, #714; die Einzelheit nennt Rolle und Funktion), `register.link` (Anmeldung mit einer Person der Mitgliederverwaltung verknüpft) oder `register.unlink` (Verknüpfung gelöst; die Einzelheit nennt eine falsche Verknüpfung, #1152) |
| `subject` | Text | Name der Rolle oder des Mitglieds |
| `detail` | Text? | was sich geändert hat, auf Deutsch |

### RoleLogPage

Antwort von `GET /g/{slug}/roles/log`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [RoleLogEntry](#rolelogentry) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### EventOrigin

Wo eine Änderung gemacht wurde (#1458): `web` (Weboberfläche, auch über einen öffentlichen Link), `app` (diese API, also auch die Apps) oder `assistant` (KI-Assistent über den MCP-Server).

### LogEntryOut

Ein Eintrag im Änderungsprotokoll der Gruppe (#1458). Er hat alle Felder von [EventOut](#eventout) mit denselben Einzelheiten wie der Verlauf des Objekts, dazu:

| Feld | Typ | Bedeutung |
|---|---|---|
| `module` | Text | Schlüssel des Moduls, zum Beispiel `inventar`; `gruppe` für Einstellungen, Adressbuch und Rollen |
| `kind` | Text | Art des Objekts, zum Beispiel `inventar.item` |
| `kind_label` | Text | Name der Art in der Sprache der Anfrage |
| `object_id` | UUID | Id des Objekts, auch wenn es gelöscht ist |
| `object_name` | Text? | Name des Objekts, bei einem gelöschten der letzte, den der Verlauf kennt; `null`, wenn er keinen kennt |
| `object_exists` | Wahrheitswert | `false`, wenn das Objekt gelöscht ist oder die Gruppe es nicht mehr sieht |
| `object_path` | Text? | Adresse der Webseite des Objekts unterhalb der Gruppe, ohne `/g/{slug}` davor; `null`, wenn der Aufrufer keine öffnen kann |

### ChangeLogPage

Antwort von `GET /g/{slug}/change-log`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [LogEntryOut](#logentryout) | die Einträge der Seite, neueste zuerst |
| `total` | Zahl | Zahl aller Treffer, die der Aufrufer sehen darf |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### ChangeLogFiltersOut

Antwort von `GET /g/{slug}/change-log/filters`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `modules` | Liste von [LogChoiceOut](#logchoiceout) | Module mit einem Verlauf, den der Aufrufer lesen darf |
| `kinds` | Liste von [LogKindOut](#logkindout) | Arten von Objekten |
| `events` | Liste von [LogChoiceOut](#logchoiceout) | Ereignisse dieser Arten |
| `people` | Liste von [LogChoiceOut](#logchoiceout) | wer einen sichtbaren Eintrag gemacht hat; `none` steht am Ende, wenn es Einträge ohne Person gibt |
| `origins` | Liste von [LogChoiceOut](#logchoiceout) | `web`, `app`, `assistant` und `none` (ohne Angabe) |

### LogChoiceOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | Wert für den Filter |
| `label` | Text | Name in der Sprache der Anfrage |

### LogKindOut

Wie [LogChoiceOut](#logchoiceout), dazu das Modul.

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | Wert für den Filter `kind` |
| `label` | Text | Name in der Sprache der Anfrage |
| `module` | Text | Schlüssel des Moduls |

### ModuleInfo

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | stabile Kennung: `noten`, `import`, `inventar`, `organisation` |
| `label` | Text | Name des Moduls für die Oberfläche |

### ModuleOrderIn

Body von `PUT /g/{slug}/modules/order` (#738).

| Feld | Typ | Bedeutung |
|---|---|---|
| `modules` | Liste von Text | Modulschlüssel, erstes zuerst; Schlüssel ausgeschalteter Module sind erlaubt, nicht genannte Module folgen in der Standardreihenfolge |

### ModuleOrderOut

Antwort von `PUT` und `DELETE /g/{slug}/modules/order` (#738).

| Feld | Typ | Bedeutung |
|---|---|---|
| `modules` | Liste von [ModuleInfo](#moduleinfo) | eingeschaltete Module in Anzeigereihenfolge (Seitenleiste, Startseite) |

### OverviewAreaOut

Ein Bereich der Übersicht (#668), siehe `GET /g/{slug}/overview`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | stabile Kennung, z. B. `music`, `inventory`, `organisation`, `mine` (Eigenes) |
| `title` | Text | Überschrift in der Sprache der Anfrage |
| `icon` | Text | Name eines Bootstrap-Icons ohne Präfix |
| `position` | Zahl | Position unter den Bereichen, kleiner zuerst (die Liste ist schon sortiert); maßgeblich ist die Reihenfolge der Liste, `position` steigt in Listenreihenfolge (#735: Position in der Reihenfolge der Seitenleiste, kein fester Wert des Bereichs) |
| `tiles` | Liste von [OverviewTileOut](#overviewtileout) | Kacheln in der Reihenfolge des Mitglieds (#672), nie leer; ausgeblendete nur mit `include_hidden=true`, dann mit `hidden` markiert |

### OverviewTileOut

Eine Kachel der Übersicht (#668).

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | stabile Kennung, z. B. `scores`, `setlists`, `inventory` |
| `title` | Text | Titel in der Sprache der Anfrage |
| `description` | Text? | ein kurzer Satz in der Sprache der Anfrage, kann `null` sein |
| `icon` | Text | Name eines Bootstrap-Icons ohne Präfix, z. B. `file-music`; die App ordnet ihn einem eigenen Symbol zu |
| `path` | Text | Web-Pfad unterhalb der Gruppe, z. B. `/music` oder `/scores?status=incomplete` |
| `hidden` | Wahrheitswert | das Mitglied hat die Kachel ausgeblendet (#672); gesetzt nur mit `include_hidden=true`, die App zeigt sie im Bearbeitungsmodus |

### PersonalTaskOut

Eine offene Aufgabe des Mitglieds aus einem beliebigen Modul (`tasks` in `PersonalTasksOut`, #597).

| Feld | Typ | Bedeutung |
|---|---|---|
| `module` | Text | Schlüssel des Moduls: `organisation` oder `ausschuss` |
| `id` | UUID | Id der Aufgabe in ihrem Modul |
| `title` | Text | Titel |
| `due_on` | Datum? | Frist |
| `status` | Text | `open`, `in_progress` oder `signing` (ein geschlossenes Protokoll wartet auf die Unterschrift des Mitglieds) |
| `status_label` | Text | Name des Status in der Sprache der Anfrage |
| `context` | Text | Herkunft in der Sprache der Anfrage: das Projekt oder der Sitzungstag, nie der Text eines Tagesordnungspunkts |
| `path` | Text | Seite der Aufgabe unter `/g/{slug}` der Web-App, auf der sie bearbeitet wird |
| `overdue` | Bool | die Frist liegt vor heute |

### PersonalTasksOut

Antwort von `GET /g/{slug}/mine/tasks` (#597).

| Feld | Typ | Bedeutung |
|---|---|---|
| `tasks` | Liste von [PersonalTaskOut](#personaltaskout) | die nächste Frist zuerst, ohne Frist zuletzt |

### OverviewPreferencesIn

Eigene Anordnung der Übersicht einer Gruppe (#672), Body von `PUT /g/{slug}/overview/preferences`. Die Reihenfolge der Bereiche ist nicht Teil davon, sie folgt der Seitenleiste (#735).

| Feld | Typ | Bedeutung |
|---|---|---|
| `tiles` | Objekt: Bereichsschlüssel zu Liste von Text | Schlüssel der Kacheln je Bereich in der gewünschten Reihenfolge; nicht genannte folgen hinter ihrem Standard-Vorgänger (höchstens 100 je Bereich) |
| `hidden` | Liste von Text | Schlüssel der auszublendenden Kacheln; leer blendet alles ein (höchstens 500) |

### HomeBlocksOut

Antwort von `GET /g/{slug}/mine/blocks` und der beiden Routen für die Anordnung (#1365).

| Feld | Typ | Bedeutung |
|---|---|---|
| `blocks` | Liste von [HomeBlockOut](#homeblockout) | die Blöcke der Startseite „Für mich“ in der Reihenfolge des Mitglieds, auch leere |

### HomeBlockOut

Ein Block der Startseite „Für mich“ mit eigenen Dingen des Mitglieds (#1365).

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | stabile Kennung: `tasks` (Aufgaben), `shifts` (Schichten), `signatures` (Unterschriften), `expenses` (Auslagen), `part-requests` (fehlende Noten, die der Notenwart besorgen muss), `receipts` (Empfang bestätigen), `my-part-requests` (eigene Notenanfragen) oder `folder` (Mappe); weitere können folgen, eine App zeigt einen unbekannten Block wie die anderen |
| `title` | Text | Überschrift in der Sprache der Anfrage |
| `icon` | Text | Name eines Bootstrap-Icons ohne Präfix |
| `position` | Zahl | Platz in der Reihenfolge des Mitglieds, ab 0 |
| `hidden` | Bool | das Mitglied hat den Block ausgeblendet; `true` nur mit `include_hidden=true` |
| `counted` | Bool | ob die Überschrift `total` zeigt; `false` bei einem Block, der nur etwas anbietet und nichts verlangt (`folder`) |
| `total` | Zahl | Zahl aller Einträge, auch der nicht genannten; `0`, wenn der Block leer ist |
| `more_path` | Text | Seite der Web-App unter `/g/{slug}` mit der ganzen Liste |
| `entries` | Liste von [HomeEntryOut](#homeentryout) | die ersten Einträge, höchstens 5 |

### HomeEntryOut

Eine Zeile eines Blocks der Startseite (#1365).

| Feld | Typ | Bedeutung |
|---|---|---|
| `module` | Text | Schlüssel des Moduls, z. B. `organisation`; im Block `tasks` kommen die Einträge aus mehreren Modulen |
| `id` | UUID | Id des Objekts: Aufgabe, Einteilung oder Dienst, Zeile zum Unterschreiben (wie in `/mine/tasks`), Auslage oder Entwurf, Gegenstand, Notenanfrage, Setlist |
| `label` | Text | Name, z. B. der Titel der Aufgabe |
| `detail` | Text | kurzer Text darunter in der Sprache der Anfrage, kann leer sein |
| `on` | Datum? | ein Tag dazu: Frist, Tag der Schicht oder des Auftritts, Tag der Ausgabe |
| `on_label` | Text | Wort vor dem Tag in der Sprache der Anfrage (`fällig`), kann leer sein |
| `overdue` | Bool | die Frist liegt vor heute |
| `path` | Text | Seite der Web-App unter `/g/{slug}`, auf der man die Sache erledigt |

### HomePreferencesIn

Eigene Anordnung der Startseite „Für mich“ einer Gruppe (#1365), Body von `PUT /g/{slug}/mine/blocks/preferences`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `blocks` | Liste von Text | Schlüssel der Blöcke in der gewünschten Reihenfolge; nicht genannte folgen hinter ihrem Standard-Vorgänger (höchstens 50) |
| `hidden` | Liste von Text | Schlüssel der auszublendenden Blöcke; leer blendet alles ein (höchstens 50) |

### SuggestionOut

Ein vorhandener Wert eines Eingabefelds, siehe `GET /g/{slug}/suggest/{field}`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `value` | Text | der Wert, wie gespeichert; diese Schreibweise übernehmen |
| `count` | Zahl | wie viele Einträge ihn verwenden |

## Kalender-Abo

Kalender-Abo per geheimem Link (#604), Endpunkte unter `/me/calendar` (siehe [Endpunkte](endpunkte.md#get-apiv1mecalendar)).

### CalendarKindInfo

Eine Art von Einträgen, die der Benutzer wählen kann.

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | Schlüssel der Art. Derzeit aus der Organisation: `organisation.tasks` („Meine Aufgaben mit Frist“, Recht `organisation.eigene`, Standard bei neuen Links), `organisation.shifts` („Meine Schichten und Dienste“, `organisation.eigene`), `organisation.events` („Veranstaltungstage der Projekte“, `organisation.lesen`), aus dem Ausschuss: `ausschuss.tasks` („Meine Aufgaben aus Sitzungen mit Frist“, `ausschuss.eigene`, Standard bei neuen Links), `ausschuss.assemblies` („Mitgliederversammlungen“, für jedes Mitglied der Gruppe ohne eigenes Recht, Standard bei neuen Links, #1223), `ausschuss.meetings` („Sitzungen des Ausschusses“, `ausschuss.lesen`), `ausschuss.appointments` („Zugesagte Termine des Ausschusses“, `ausschuss.lesen`). Weitere Module können Arten ergänzen, die App ignoriert unbekannte Schlüssel nicht, sondern zeigt `label` |
| `label` | Text | Name in der Sprache der Anfrage |
| `selected` | Bool | ob der Kalender sie zeigt |

### CalendarInfo

Stand des Kalender-Abos des Benutzers, nie der Link selbst.

| Feld | Typ | Bedeutung |
|---|---|---|
| `exists` | Bool | ob der Benutzer einen Link hat |
| `created_at` | Zeitpunkt oder `null` | wann der aktuelle Link erzeugt wurde |
| `last_fetched_at` | Zeitpunkt oder `null` | letzter Abruf durch einen Kalender, wird höchstens alle 15 Minuten fortgeschrieben, `null` solange nie abgerufen |
| `kinds` | Liste von [CalendarKindInfo](#calendarkindinfo) | die Arten, die dem Benutzer angeboten werden: Module, die eine seiner Gruppen eingeschaltet hat, mit dem Recht dort |

### CalendarLink

Antwort von `POST /me/calendar`: alle Felder von [CalendarInfo](#calendarinfo) und zusätzlich der Link, nur in dieser Antwort.

| Feld | Typ | Bedeutung |
|---|---|---|
| `url` | Text | Adresse des Kalenders (`https://…/calendar/<token>.ics`), für Google Kalender und den Browser |
| `webcal_url` | Text | dieselbe Adresse als `webcal://…`, öffnet die Kalender-App des Systems |

### CalendarKindsInput

Body von `PUT /me/calendar/kinds`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kinds` | Liste von Text, **Pflicht** | Schlüssel der gewählten Arten, leer für keine |

### CalendarLinkInput

Optionaler Body von `POST /me/calendar`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kinds` | Liste von Text, optional | Schlüssel der Arten. Weggelassen: ein neuer Link nimmt nur die eigenen Aufgaben (`organisation.tasks`, `ausschuss.tasks`) und die Mitgliederversammlungen (`ausschuss.assemblies`), soweit sie angeboten werden, ein bestehender behält seine Auswahl |

---

---

## Startseiten der Module

Die Startseiten der Module Noten, Inventar und Organisation als Daten (#969), Endpunkte `GET …/music/overview`, `GET …/inventory/overview` und `GET …/organisation/overview` (siehe [Endpunkte](endpunkte.md#get-apiv1gslugmusicoverview)). Alle Texte stehen in der Sprache der Anfrage, jedes `path` ist eine Seite unterhalb von `/g/{slug}` der Web-App.

### ModuleOverviewOut

Die Startseite eines Moduls.

| Feld | Typ | Bedeutung |
|---|---|---|
| `figures` | Liste von [OverviewFigureOut](#overviewfigureout) | die aktuellen Kennzahlen; die zu Ausleihen, Zustand und Geld nur mit dem Recht dazu |
| `charts` | Liste von [OverviewChartOut](#overviewchartout) | die Diagramme, die der Leser sehen darf |
| `attention` | Liste von [AttentionBlockOut](#attentionblockout) | was Aufmerksamkeit braucht oder ansteht, auch Blöcke ohne Einträge; leer bei einem Modul ohne solche Blöcke |

### OverviewFigureOut

Eine aktuelle Kennzahl.

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | stabiler Name, beginnt mit dem Schlüssel des Moduls, z. B. `noten.sets` |
| `label` | Text | Name |
| `value` | Zahl | die Zahl, bei der Einheit `€` ganze Euro |
| `unit` | Text? | `€` für einen Betrag, `null` für eine Zahl |
| `path` | Text oder `null` | Seite, zu der die Kennzahl führt |

### OverviewChartOut

Ein Säulendiagramm als Daten.

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | stabiler Name, beginnt mit dem Schlüssel des Moduls, z. B. `inventar.costs` |
| `title` | Text | Titel |
| `categories` | Liste von Text | kurze Beschriftungen der Säulen |
| `details` | Liste von Text | lange Beschriftungen derselben Kategorien |
| `series` | Liste von [OverviewSeriesOut](#overviewseriesout) | die Reihen, von unten nach oben gestapelt |
| `unit` | Text? | `€` für Beträge, `null` für Zahlen |
| `path` | Text oder `null` | Seite, zu der der Titel führt |
| `note` | Text? | kurzer Hinweis, was nicht zählt, kann `null` sein |
| `alert_index` | Zahl oder `null` | Nummer der Kategorie, die die Seite als überfällig hervorhebt |

### OverviewSeriesOut

Eine Reihe eines Diagramms.

| Feld | Typ | Bedeutung |
|---|---|---|
| `label` | Text | Name der Reihe |
| `values` | Liste von Dezimalzahl als Text | ein Wert je Kategorie, immer Text: eine Anzahl (`12`) oder Euro (`840.00`). Bisher waren Anzahlen eine Zahl (#1275) |

### AttentionBlockOut

Eine Liste dessen, was Aufmerksamkeit braucht oder ansteht.

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | stabiler Schlüssel des Blocks |
| `title` | Text | Überschrift |
| `soon` | Bool | `true` für „steht an“, `false` für „braucht Aufmerksamkeit“ |
| `total` | Zahl | Zahl aller passenden Einträge |
| `entries` | Liste von [AttentionEntryOut](#attentionentryout) | die ersten Einträge, höchstens fünf |
| `more_path` | Text oder `null` | Seite mit der ganzen Liste |

### AttentionEntryOut

Eine Zeile eines Hinweisblocks.

| Feld | Typ | Bedeutung |
|---|---|---|
| `label` | Text | Name des Objekts |
| `path` | Text | Seite des Objekts |
| `detail` | Text? | kurzer Zusatz (Empfänger, Grund), kann `null` sein |
| `on` | Datum oder `null` | Tag der Frist oder des Termins |
| `on_label` | Text? | Wort vor dem Tag (`fällig seit`), `null` ohne Tag |
| `overdue` | Bool | ob die Seite die Zeile als überfällig markiert |

## Notensätze

### ScoreColumnsIn

Body und Antwort von `PUT /g/{slug}/profile/columns` (#922).

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `columns` | Liste von Text? | ja | Schlüssel der Felder neben dem Titel, siehe `score_columns` in [Me](#me). Unbekannte Schlüssel werden verworfen, eine leere Liste heißt „nur der Titel“, `null` den Standard. In der Antwort: das Gespeicherte in Spaltenreihenfolge |

### PieceOut

Ein Stück (Werk). Stücke teilen sich mehrere Gruppen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Stücks, als `piece_id` beim Anlegen verwendbar |
| `title` | Text | Titel |
| `composer` | Text? | Komponist |
| `arranger` | Text? | Arrangeur |
| `publisher` | Text? | Verlag |
| `genre` | Text? | Genre |
| `gema_work_number` | Text? | GEMA-Werknummer |
| `duration_seconds` | Zahl? | Dauer in Sekunden |
| `difficulty` | Text? | Schwierigkeit, Freitext |
| `tempo_bpm` | Zahl? | Tempo in Schlägen pro Minute, 1 bis 400. Neues optionales Feld |
| `time_signature` | Text? | Taktart, z. B. `6/8`. Neues optionales Feld |
| `musical_key` | Text? | klingende Tonart als Code in englischer Akkordschreibweise, z. B. `Eb`, `F#m`, `Bb`; `B` ist H-Dur, ein `m` am Ende steht für Moll. Neues optionales Feld |
| `musical_key_name` | Text? | Anzeige der Tonart in der Sprache der Anfrage, z. B. `Es-Dur`, `fis-Moll`, `null` ohne `musical_key`. Nur lesend. Neues optionales Feld |
| `tags` | Liste von Text | Schlagworte, alphabetisch, ohne Doppelte; ältere so, wie sie gespeichert sind, bis jemand sie ändert |

### ScoreSetSummary

Ein Notensatz in einer Liste (Element von `ScoreSetPage.items`).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Notensatzes |
| `piece` | [PieceOut](#pieceout) | das Stück |
| `archive_number` | Text? | Archivnummer, in der Gruppe eindeutig |
| `storage_location` | Text? | Lagerort |
| `publisher_url` | Text? | Adresse der Verlagsseite der Ausgabe (`http` oder `https`). Neues optionales Feld (#530) |
| `recording_url` | Text? | Adresse einer Aufnahme zum Anhören, etwa auf YouTube oder Spotify (`http` oder `https`). Neues optionales Feld (#530) |
| `status` | [ScoreSetStatus](#scoresetstatus) | Vollständigkeit |
| `loan` | [ScoreSetLoanOut](#scoresetloanout)? | offene Ausleihe, `null` im Archiv. Neues optionales Feld |

### ScoreSetLoanOut

Die offene Ausleihe eines Notensatzes, soweit die Rolle sie sehen darf.

| Feld | Typ | Bedeutung |
|---|---|---|
| `loan_id` | UUID? | Id der Ausleihe, nur mit `noten.ausleihen`, sonst `null` |
| `recipient_name` | Text? | Empfänger, nur mit `noten.ausleihen`, sonst `null` |
| `issued_on` | Datum | Ausgabe |
| `due_on` | Datum? | geplante Rückgabe, `null` ohne Termin |
| `overdue` | Wahrheitswert | Termin überschritten |

### ScoreSetPage

Antwort von `GET /g/{slug}/scores`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [ScoreSetSummary](#scoresetsummary) | Notensätze dieser Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### ScoreSetDetail

Ein Notensatz mit Stimmen und Kommentaren. Hat alle Felder von [ScoreSetSummary](#scoresetsummary) und zusätzlich:

| Feld | Typ | Bedeutung |
|---|---|---|
| `files` | Liste von [ScoreFileOut](#scorefileout) | Stimmen in der Reihenfolge einer Partitur |
| `lineup` | Liste von [LineupLineOut](#lineuplineout) | Besetzung in der Reihenfolge einer Partitur, leer ohne Besetzung. Mit Besetzung wird `status` aus den Stimmen berechnet |
| `comments` | Liste von [CommentOut](#commentout) | Kommentare, älteste zuerst |
| `purchase` | [PurchaseOut](#purchaseout)? | Kaufdaten, nur mit `noten.schreiben`, sonst `null`. Neues optionales Feld |
| `short_code` | Text? | Code des Kurzlinks (10 Zeichen, Großbuchstaben), Adresse über `short_link_url` aus `GET /server`. `null`, solange es ihn nicht gibt: `GET /scores/{id}` legt ihn an, außer in einem nur lesbaren Konto. Neues optionales Feld |
| `version` | Text | Stand der Angaben, des Stücks und der Besetzung, für [ScoreSetUpdate](#scoresetupdate) und [LineupInputBody](#lineupinputbody). Dateien, Kommentare und Ausleihen ändern sie nicht. Nur vergleichen, nicht auswerten |

### PurchaseOut

Kaufdaten eines Notensatzes, nur für Rollen mit `noten.schreiben`. Antwort von `PUT …/receipt`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `purchase_date` | Datum? | Kaufdatum |
| `purchase_shop` | Text? | Shop oder Verlag, bei dem gekauft wurde |
| `invoice_number` | Text? | Rechnungsnummer |
| `purchase_cost` | Dezimalzahl als Text? | Preis in Euro mit zwei Nachkommastellen |
| `receipt_filename` | Text? | Name des Belegs, `null` ohne Beleg |
| `receipt_content_type` | Text? | Medientyp des Belegs |
| `receipt_size_bytes` | Zahl? | Größe des Belegs in Bytes |

### ScoreFileRole

Was eine PDF-Datei eines Notensatzes enthält.

| Wert | Bedeutung |
|---|---|
| `score` | Partitur |
| `part` | Stimme |
| `other` | Sonstiges |

### ScoreFileOut

Eine Stimme (PDF-Datei).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Datei |
| `role` | [ScoreFileRole](#scorefilerole) | Partitur, Stimme oder Sonstiges |
| `instrument_id` | UUID? | Instrument, `null` bei Sonstigem |
| `tuning` | Text? | Stimmung der Stimme, zum Beispiel `B` oder `Es`, `null` ohne Stimmung (neu, #282) |
| `part` | Text? | Stimmbezeichnung, zum Beispiel `2`, `Solo` oder `1+2`, `null` ohne Bezeichnung (neu, #282) |
| `label` | Text | Anzeigename: Instrument mit Stimmung und Stimmbezeichnung, zum Beispiel `Klarinette in B 2`, oder `Sonstiges` |
| `filename` | Text | Name, den der Download bekommt: `<Archivnr>_<Titel>_<Stimme>.pdf` |
| `page_count` | Zahl | Seitenzahl |
| `size_bytes` | Zahl | Größe der gespeicherten Datei in Bytes |
| `sha256` | Text | SHA-256 der gespeicherten Datei (hex). Gleiche Prüfsumme heißt gleiche Datei (neu, #1064) |
| `own` | Wahrheitswert | gehört zu einem Instrument, das der Benutzer spielt |

### ScoreFilePatch

Anfrage von `PATCH /g/{slug}/scores/{score_set_id}/files/{file_id}`. Alle Felder sind optional, nur gesendete ändern etwas.

| Feld | Typ | Bedeutung |
|---|---|---|
| `instrument_id` | UUID? | neues Instrument, `null` macht die Datei zu Sonstigem (`role` = `other`) |
| `tuning` | Text? | Stimmung, höchstens 20 Zeichen, `null` entfernt sie. Bei Partitur und Sonstigem ignoriert, beide werden geleert |
| `part` | Text? | Stimmbezeichnung, höchstens 20 Zeichen, `null` entfernt sie. Bei Partitur und Sonstigem ignoriert, beide werden geleert |

### LineupLineOut

Eine Zeile der Besetzung und was dafür noch fehlt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `instrument_id` | UUID | Instrument |
| `instrument` | Text | Name des Instruments |
| `tuning` | Text? | Stimmung der Zeile, `null` ohne Stimmung. Ein Instrument kommt einmal je Stimmung vor (neu, #282) |
| `parts` | Liste von Text | Stimmbezeichnungen der Zeile (`["1", "2", "Solo"]`), leer bedeutet eine Stimme (neu, #282) |
| `part_count` | Zahl | Zahl der Stimmen: `max(1, len(parts))`, 1 bis 99 |
| `missing_parts` | Liste von Text | Bezeichnungen der Stimmen, die noch fehlen, leer wenn alles da ist (neu, #282) |

### LineupInputBody

Anfrage von `PUT /g/{slug}/scores/{score_set_id}/lineup`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `lines` | Liste von [LineupLineInput](#lineuplineinput) | ja | die vollständige Besetzung, leer entfernt sie |
| `version` | Text | ja | `version` des Notensatzes aus [ScoreSetDetail](#scoresetdetail), bei einer älteren `409` |

### LineupLineInput

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `instrument_id` | UUID | ja | Instrument, höchstens einmal je Stimmung |
| `tuning` | Text? | nein | Stimmung der Zeile, höchstens 20 Zeichen (neu, #282) |
| `parts` | Liste von Text? | nein | Stimmbezeichnungen, höchstens 99 mit je höchstens 20 Zeichen. Leer oder fehlend bedeutet eine Stimme (neu, #282) |
| `part_count` | Zahl | nein | Anzahl der Stimmen, 1 bis 99, Standard 1 (bei der Partitur immer 1). Kurzform ohne `parts`: Die Stimmen heißen `1` bis `part_count`. Ist `parts` gesetzt, hat `parts` Vorrang |

### CommentOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Kommentars |
| `author_id` | UUID? | Autor, `null`, wenn der Benutzer nicht mehr existiert |
| `author_name` | Text? | Anzeigename des Autors |
| `body` | Text | Text des Kommentars |
| `created_at` | Zeitpunkt | wann geschrieben |

### ScoreSetInput

Anfrage von `POST /g/{slug}/scores`. Mit `piece_id` werden die Stückfelder ignoriert. Zum Ändern dient [ScoreSetUpdate](#scoresetupdate).

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `piece_id` | UUID? | nein | vorhandenes Stück verwenden: ein Stück des eigenen Kontos oder des Referenzkatalogs, ein Stück eines anderen Kontos gibt `404` |
| `title` | Text? | ja, außer mit `piece_id` | Titel des Stücks |
| `composer` | Text? | nein | Komponist |
| `arranger` | Text? | nein | Arrangeur |
| `publisher` | Text? | nein | Verlag |
| `genre` | Text? | nein | Genre |
| `gema_work_number` | Text? | nein | GEMA-Werknummer |
| `duration_seconds` | Zahl? | nein | Dauer in Sekunden, 0 bis 59999 (999:59 Minuten), mehr ist `422`; nur eine längere Dauer, die das Stück schon hat, darf unverändert zurückkommen |
| `difficulty` | Text? | nein | Schwierigkeit |
| `tempo_bpm` | Zahl? | nein | Tempo in Schlägen pro Minute, 1 bis 400, sonst `422` |
| `time_signature` | Text? | nein | Taktart, z. B. `6/8` |
| `musical_key` | Text? | nein | klingende Tonart, nur als Code (`Eb`, `F#m`, `Bb`, `B` = H-Dur), ein unbekannter Code gibt `422` |
| `tags` | Liste von Text | nein | Schlagworte, Standard `[]`. Leere und doppelte Einträge entfallen, gespeichert wird alphabetisch (#1312) |
| `archive_number` | Text? | nein | Archivnummer, in der Gruppe eindeutig |
| `storage_location` | Text? | nein | Lagerort |
| `publisher_url` | Text? | nein | Adresse der Verlagsseite, nur `http` oder `https` mit Host, höchstens 2000 Zeichen, sonst `422`. Leerer Text oder `null` löscht sie |
| `recording_url` | Text? | nein | Adresse einer Aufnahme, Regeln wie bei `publisher_url` |
| `status` | [ScoreSetStatus](#scoresetstatus) | nein | Standard `complete` |
| `purchase` | [PurchaseInput](#purchaseinput)? | nein | Kaufdaten |

### ScoreSetUpdate

Anfrage von `PUT /g/{slug}/scores/{score_set_id}`. Ersetzt alle Felder, was fehlt, wird leer; die Ausnahmen stehen am Feld. `null` löscht einen Wert.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `piece_id` | UUID? | nein | wird ignoriert, ein Notensatz behält sein Stück |
| `title` | Text? | ja | Titel des Stücks |
| `composer` | Text? | nein | Komponist |
| `arranger` | Text? | nein | Arrangeur |
| `publisher` | Text? | nein | Verlag |
| `genre` | Text? | nein | Genre |
| `gema_work_number` | Text? | nein | GEMA-Werknummer |
| `duration_seconds` | Zahl? | nein | Dauer in Sekunden, 0 bis 59999 (999:59 Minuten), mehr ist `422`; nur eine längere Dauer, die das Stück schon hat, darf unverändert zurückkommen |
| `difficulty` | Text? | nein | Schwierigkeit |
| `tempo_bpm` | Zahl? | nein | Tempo in Schlägen pro Minute, 1 bis 400, sonst `422`. Fehlt es, bleibt der Wert |
| `time_signature` | Text? | nein | Taktart, z. B. `6/8`. Fehlt es, bleibt der Wert |
| `musical_key` | Text? | nein | klingende Tonart, nur als Code (`Eb`, `F#m`, `Bb`, `B` = H-Dur), ein unbekannter Code gibt `422`. Fehlt es, bleibt der Wert |
| `tags` | Liste von Text | nein | Schlagworte, Standard `[]`. Leere und doppelte Einträge entfallen, gespeichert wird alphabetisch (#1312) |
| `archive_number` | Text? | nein | Archivnummer, in der Gruppe eindeutig |
| `storage_location` | Text? | nein | Lagerort |
| `publisher_url` | Text? | nein | Adresse der Verlagsseite, nur `http` oder `https` mit Host, höchstens 2000 Zeichen, sonst `422`. Leerer Text oder `null` löscht sie. Fehlt es, bleibt der Wert |
| `recording_url` | Text? | nein | Adresse einer Aufnahme, Regeln wie bei `publisher_url`. Fehlt es, bleibt der Wert |
| `status` | [ScoreSetStatus](#scoresetstatus) | nein | Standard `complete` |
| `purchase` | [PurchaseInput](#purchaseinput)? | nein | Kaufdaten. Weggelassen oder `null` bleiben die gespeicherten unverändert (Ausnahme vom Ersetzen aller Felder). Neues optionales Feld |
| `version` | Text | ja | `version` aus [ScoreSetDetail](#scoresetdetail), bei einer älteren `409`, nichts wird geändert |

### PurchaseInput

Ersetzt alle vier Felder, der Beleg bleibt.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `purchase_date` | Datum? | nein | Kaufdatum |
| `purchase_shop` | Text? | nein | Shop aus der Shop-Liste der Gruppe (`GET /g/{slug}/shops`), höchstens 200 Zeichen. Ein anderer Wert gibt `422`, außer das Objekt hatte ihn schon (#490) |
| `invoice_number` | Text? | nein | Rechnungsnummer, höchstens 200 Zeichen |
| `purchase_cost` | Dezimalzahl als Text? | nein | Preis in Euro, 0 bis 99999999,99, höchstens zwei Nachkommastellen |

### EventOut

Ein Eintrag im Protokoll eines Notensatzes (Art `noten.score_set`) oder im Verlauf eines Gegenstands (Art `inventar.item`). Einträge sind unveränderlich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Eintrags |
| `event` | Text | Notensatz: `created`, `updated`, `deleted`, `files_added`, `files_removed`, `files_changed`, `lineup_changed`, `loaned`, `extended`, `returned`, `correction`. Gegenstand: `created`, `updated`, `retired`, `restored`, `moved`, `loaned`, `extended`, `returned`, `counted` (Inventur), `confirmed` (Empfang bestätigt), `deleted`, `correction` |
| `label` | Text | Name des Ereignisses in der Sprache der Anfrage, deutsch zum Beispiel bei Gegenständen `retired` = „Ausgesondert“, `restored` = „Wieder aufgenommen“, `moved` = „Umgebucht“, `loaned` = „Ausgegeben“, `confirmed` = „Empfang bestätigt“ |
| `occurred_at` | Zeitpunkt | wann |
| `actor_id` | UUID? | wer, `null`, wenn der Benutzer nicht mehr existiert oder einer anderen Gruppe angehört (`confirmed` durch ein Mitglied der ausgebenden Partnergruppe) |
| `actor_name` | Text? | Name zur Zeit des Eintrags, bleibt bestehen; `null` in denselben Fällen wie `actor_id` außer einem gelöschten Benutzer |
| `data` | Objekt | Einzelheiten, alle Schlüssel stehen unter der Tabelle: bei `updated` `{"changes": {Feld: [alt, neu]}}`, bei `files_*` `{"files": [...]}`, bei Ausleihen Empfänger und Daten (Empfänger, Kontakt und Zustand nur mit dem Ausleihrecht; `condition` ist ein Wert von [Condition](#condition), bei Ereignissen vor #492 der damals eingetragene Text). Bei Ausgaben eines Gegenstands durch eine andere Gruppe fehlen `recipient_name`, `recipient_kind`, `recipient_contact` und `note`, dafür steht `lending_group` (Name der ausgebenden Gruppe). `confirmed` hat die Daten der Ausleihe plus `terms` (Bezeichnung des Bereichs der Leihbedingungen oder `null`), ohne Ausleihrecht nur Daten und `terms`. Bei Gegenständen: `created` und `deleted` mit Bezeichnung, Inventarnummer, Kategorie, Menge, Einheit und Standort, `updated` mit `changes` (Schlüssel `name`, `number`, `manufacturer`, `model`, `serial_number`, `quantity`, `unit`, `condition` als deutscher Name, `location`, `last_checked_on`, `replacement_value`, `note`, `purchase_date`, `purchase_shop`, `invoice_number`, `purchase_cost`, `receipt_filename`, `category` als Name und `details.<Schlüssel>` für Felder der Gegenstandsart), `retired` mit `{on, reason}`, `restored` mit `{on}`, `moved` mit `{from, to}` (Gruppennamen), `counted` (Inventur) mit `scope` (Bereich und Ort auf Deutsch, z. B. „Instrumente · Probenraum“ oder „Gesamtes Inventar“), `result` (auf Deutsch: „gefunden“, „fehlt“, „gefunden, nicht auf der Liste“ oder „3 von 5 Stück“), `condition` (deutscher Name) und, falls vorhanden, `note`. Einträge ab #581 haben zusätzlich die Rohwerte `area` (Schlüssel der Gegenstandsart oder `null`), `location` (Text oder `null`), `counted`, `expected` (Zahlen), `unit` (Text) und `single` (Wahrheitswert); diese Felder kommen hinzu, keines fällt weg |
| `note` | Text? | Notiz, bei `correction` der Text |
| `origin` | [EventOrigin](#eventorigin)? | wo die Änderung gemacht wurde; `null` bei automatischen Änderungen und Einträgen aus der Zeit vor #1458 |

Die Schlüssel von `data` je Ereignis. **Schlüssel und Ereignisse können dazukommen, ein Client ignoriert, was er nicht kennt.** Ältere Einträge haben die Schlüssel ihrer Zeit, einzelne können also fehlen. Tage stehen als `JJJJ-MM-TT`, Beträge als Text. `[alt, neu]` ist immer eine Liste mit zwei Werten, `null` für nichts. Eine Notiz (`correction`, `note`, `reopened` einer Kasse) steht in `note`, `data` ist dann leer.

- **Ausleihen** (Notensätze und Gegenstände), immer mit `loan_id`, `recipient_name`, `recipient_kind`, `recipient_contact`, `due_on` und bei einem Bestand `quantity`: `loaned` mit `issued_on` und `condition`; `extended` mit `due_on` als `[alt, neu]`; beide mit `overridden_reservations` (Liste aus `title`, `starts_on`, `ends_on`), wenn eine Reservierung übergangen wurde; `returned` mit `returned_on` und `condition`; `written_off` mit `returned_on`; beide mit `remaining`, wenn ein Teil des Bestands draußen bleibt; `confirmed` mit `terms`. Ohne das Ausleihrecht bleiben `issued_on`, `due_on`, `returned_on`, `terms`, `quantity` und `remaining`.
- **Notensatz:** `created` und `deleted` mit `title`, `composer`, `archive_number`, `storage_location`; `updated` mit `changes` (Namen der Felder wie in [ScoreSetInput](#scoresetinput)); `files_added`, `files_removed`, `files_changed` mit `files` (Bezeichnungen der Stimmen); `lineup_changed` mit `added`, `removed`, `changed` (Listen der Zeilen als Text, nur die vorhandenen).
- **Setlist:** `created` und `deleted` mit `name`, `kind`, `type`, `event_date`, `location`; `created` außerdem mit `origin` (`type` und `name`) und `origin_text`, wenn sie aus einer Vorlage oder Kopie entstand; `updated` mit `changes` (`name`, `type`, `event_date`, `location`, `sort_mode`); `created` und `updated` mit `entries_added`, `entries_removed`, `entries_reordered` und dem Satz dazu in `entries_summary`, wenn sich die Einträge änderten; `played` und `reopened` ohne Angaben.
- **Gegenstand**, zusätzlich zu den oben genannten: `maintenance_added`, `maintenance_changed` und `maintenance_deleted` mit `kind`, `description`, `status`, falls gesetzt `check_kind`, `done_on`, `provider`, `cost` und bei einer Änderung `changes`; `damage_reported` mit denselben und `report` sowie `reported_by` oder `lending_group`; `set_joined`, `set_left`, `part_added` und `part_removed` mit `item` (Bezeichnung des anderen Gegenstands).
- **Projekt:** `created` mit den Feldern des Projekts (`name`, `kind`, `description`, `location`, `starts_on`, `ends_on`, `event_starts_on`, `event_ends_on`, `status`, `closed_on`, `lead_name`); `updated` nennt die geänderten Felder direkt in `data`, je `[alt, neu]`, ohne `changes`; `status` mit `status` und eventuell `closed_on`, je `[alt, neu]`; `shifted` mit `days` und `changes`; `checked` und `unchecked` mit `checklist` und `item`; `reset` mit `checklist` und `cleared` (Zahl der Haken).
- **Aufgabe eines Projekts:** `created` mit `title`, `description`, `package` (Id), `assignee_name`, `starts_on`, `start_time`, `due_on`, `due_time`, `status`, `priority`; `updated`, `assigned` (`assignee_name`), `rescheduled` (Tage und Zeiten) und `status` nennen die geänderten Felder direkt in `data`, je `[alt, neu]`; `deleted` mit `project` (Id); `note` nur mit `note`.
- **Anfrage an einen Helfer:** `created`, `deleted` und `anonymised` mit `project` (Id), `status`, `requested_on`, `shifts`; `status` und `updated` nennen die geänderten Felder direkt in `data`, je `[alt, neu]`.
- **Kasse:** `created` mit `name`, `deleted` mit `name` und `project` (Id), `updated` mit `changes`; `cash_counted` und `count_deleted` mit `count` ([CashCountKind](#cashcountkind)) und `amount`, `count_changed` mit `count` und `changes`; `expense_added` und `expense_deleted` mit `text` und `amount`, `expense_changed` mit `text` und `changes`; `split` und `closed` mit `income` und `amount`; `cash_confirmed` mit `version`. `part` nennt in Worten, worum es geht.
- **Getränke:** `drink_added` und `drink_deleted` mit `name`; `drink_changed` und `rest_counted` mit `name` und `changes`; `drinks_copied` mit `source` (Name des Projekts) und `count`; `delivery_added` mit `delivered_on` und `quantity`, `delivery_changed` mit `delivered_on` und `changes`, `delivery_deleted` mit `delivered_on`. `part` nennt den Artikel, den Tag oder das Projekt.
- **Sitzung des Ausschusses:** `created` mit den Feldern der Sitzung, `updated` mit `changes`; `status` mit `status` als `[alt, neu]`, beim Abschluss auch `snapshot_sha256`; `reopened` mit `status`, `snapshot_sha256`, `revoked_signatures` (Zahl) und `revoked`; `attendance` mit `person` und `status` als `[alt, neu]`; `ordered` mit `sections` (Namen in der neuen Reihenfolge); `sent` mit `recipients`, `what` (`agenda` oder `minutes`) und `attached`; `signed` mit `role`, `assembly`, `person`, `kind`, `snapshot_sha256` und `on_device_of`.
- **Rubrik, Vorlage, Amt und Platz des Ausschusses:** `created` mit den Feldern, `updated` mit `changes`. Rubrik: `deleted` mit `name`, `responsibles` mit `responsibles` als `[alt, neu]`, `archived` und `restored` ohne Angaben. Vorlage: `created`, `copied` (auch `source`) und `from_meeting` mit `sections` (Namen der Rubriken), `sections` mit `sections` als `[alt, neu]`, `deleted` mit `name`. Amt: `deleted` mit den Feldern. Platz: `ended` mit `changes`, `deleted` mit den Feldern.
- **Person der Kartei:** `created`, `deleted` und `erased` mit `member_number`; `updated` nennt die geänderten Felder direkt in `data`, je `[alt, neu]`, geschützte Felder als `["", "geändert"]` (siehe [Verlauf einer Person](endpunkte.md#get-apiv1gslugregisterpeopleperson_idevents)). Dazu gehören auch `statuses`, `areas`, `functions`, `instruments`, `honours`, `qualifications`, `teacher`, `fees` (Text wie „Aktiv (2024-01-01 –)“), `counts_for_honours`, `instrument_rank`, `consent_photo_web`, `consent_photo_tutti`, `consent_association`, `consent_birthday` und `login` (Wahrheitswerte). Nach dem Löschen der Daten sind beide Werte `null`.
- **Buchung:** `created` und `deleted` mit `amount` und `text`, `booked` und `taken_over` (aus einem anderen Programm übernommen) mit `number`, `updated` mit `changes`, `reversed` mit `number` und `reason`, `bank_matched` mit `amount`, `locked` und `bank_released` ohne Angaben.
- **Beleg:** `created` und `deleted` mit `filename`, `updated` mit `changes` (`filename`, `kind`, `document_date`, `amount`, `issuer`).
- **Spende:** `created` und `deleted` mit `amount` und `name`, `updated` mit `changes`, `receipt_issued`, `receipt_cancelled`, `receipt_mailed` und `receipt_mail_failed` mit `part` (Nummer der Bestätigung).
- **Auslage**, immer mit `number`: `created` mit `amount`, `for` und `name` (für wen, leer für einen selbst), `updated` mit `changes`, `asked` mit `question`, `answered` mit `answer`, `approved` mit `amount` und `ledger`, `approved_second`, `reimbursed` und `deleted` mit `amount`, `rejected` mit `reason`, `handed_over` mit `reference`, `approval_taken_back`, `taken_out` und `reopened` ohne weitere. `part` wiederholt den Text des Ereignisses.

### EventPageOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [EventOut](#eventout) | Einträge, neueste zuerst |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### CorrectionInput

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `note` | Text | ja | Text der Korrektur, 1 bis 2000 Zeichen, nicht nur Leerraum |

### CommentInput

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `body` | Text | ja | Text, höchstens 2000 Zeichen, nicht leer |

---

## Ausleihen

### RecipientKind

| Wert | Bedeutung |
|---|---|
| `member` | Empfänger ist ein Mitglied der Gruppe (Name passte genau auf einen Anzeigenamen) |
| `register` | Person des Mitgliederregisters (Modul Mitgliederverwaltung), etwa ein Kind ohne Konto (#721) |
| `text` | Person ohne Konto, als Freitext |

### LoanOut

Eine Ausleihe.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Ausleihe |
| `kind` | Text | Art des Objekts, `<modul>.<objekt>`, zum Beispiel `noten.score_set` oder `inventar.item` |
| `object_id` | UUID | Id des Objekts |
| `object_label` | Text? | Name des Objekts, `null`, wenn es gelöscht ist |
| `recipient_name` | Text | Empfänger |
| `recipient_kind` | [RecipientKind](#recipientkind) | Mitglied, Person des Mitgliederregisters oder Freitext |
| `recipient_membership_id` | UUID? | Mitgliedschaft bei `member`, `null` bei Freitext oder nach dem Austritt |
| `recipient_register_person_id` | UUID? | Person des Mitgliederregisters bei `register`, seit #1152 auch bei einem Mitglied, das die Gruppe danach verlassen hat; sonst `null`, auch nachdem die Person gelöscht wurde (#721) |
| `member_left` | Wahrheitswert | ging an ein Mitglied, das nicht mehr in der Gruppe ist |
| `recipient_contact` | Text? | Kontakt, nur bei Freitext |
| `issued_on` | Datum | Ausgabe |
| `due_on` | Datum? | geplante Rückgabe |
| `returned_on` | Datum? | Rückgabe, `null` solange offen |
| `overdue` | Wahrheitswert | offen und Termin überschritten |
| `condition_out` | [Condition](#condition)? | Zustand bei der Ausgabe, `null` ohne Angabe |
| `condition_in` | [Condition](#condition)? | Zustand bei der Rückgabe, `null` ohne Angabe |
| `note` | Text? | Notiz |
| `confirmed_at` | Zeitpunkt? | Bestätigung des Empfangs durch das Mitglied in der App, `null` vorher und bei Arten, die Mitglieder nicht bestätigen (zum Beispiel Noten). Neues optionales Feld |
| `confirmed_terms` | Text? | Text der Leihbedingungen, wie das Mitglied sie bestätigt hat. Neues optionales Feld |
| `quantity` | Zahl | ausgegebene Einheiten, 1 bei einem Einzelstück. Neues Feld |
| `stock` | Wahrheitswert | Ausleihe eines Bestands, der in Teilen ausgeht und zurückkommt. Neues Feld |
| `written_off` | Wahrheitswert | geschlossen, weil die Einheiten verloren und vom Bestand abgebucht wurden (`…/write-off`), nicht zurückgegeben. Neues Feld |

### LoanPage

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [LoanOut](#loanout) | Ausleihen dieser Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### RecipientOut

Eine Person, an die Ausleihen der Gruppe gingen. Neu in `/api/v1`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | [RecipientKind](#recipientkind) | `member` (auch ein ausgetretenes Mitglied) oder `text` |
| `membership_id` | UUID? | Mitgliedschaft eines aktuellen Mitglieds, `null` bei Freitext und ausgetretenen Mitgliedern |
| `name` | Text | bei einem Mitglied der aktuelle Anzeigename, sonst der gespeicherte Name |
| `contact` | Text? | gespeicherter Kontakt eines Freitext-Empfängers |
| `member_left` | Wahrheitswert | ging an ein Mitglied, das nicht mehr in der Gruppe ist |

### PersonOut

Eine Person mit ihren offenen Ausleihen. Enthält alle Felder von [RecipientOut](#recipientout) und zusätzlich:

| Feld | Typ | Bedeutung |
|---|---|---|
| `open` | Zahl | offene Ausleihen, nur Arten, die der Benutzer ausleihen darf |
| `overdue` | Zahl | davon überfällige |
| `unconfirmed` | Zahl | davon vom Mitglied noch nicht in der App bestätigte; zählt nur Arten mit Bestätigung in der App (Inventar), Noten nie |
| `due_on` | Datum? | frühester Rückgabetermin der offenen Ausleihen |
| `anchor_loan_id` | UUID | neueste offene Ausleihe, adressiert eine Person ohne Mitgliedschaft in `GET /loans/people/loans/{loan_id}` |

### PersonPage

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [PersonOut](#personout) | Personen dieser Seite, nach Name |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### PersonLoansOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `person` | [RecipientOut](#recipientout) | die Person |
| `loans` | Liste von [LoanOut](#loanout) | offene Ausleihen nach Art, dann Rückgabetermin, höchstens 500 |
| `total` | Zahl | Zahl aller offenen Ausleihen der Person (kann größer sein als die Länge von `loans`) |

### LoanTermsOut

Die Leihbedingungen eines Bereichs, Antwort von `GET /g/{slug}/loan-terms` und `PUT /g/{slug}/loan-terms/{scope}`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | Schlüssel des Bereichs, `noten` oder `inventar.<bereich>` (zum Beispiel `inventar.instrument`) |
| `label` | Text | Name des Bereichs in der Sprache der Anfrage, zum Beispiel `Instrumente` |
| `module` | Text | Schlüssel des Moduls, zu dem der Bereich gehört (`noten`, `inventar`) |
| `text` | Text? | schlichter Text, `null` ohne Bedingungen. Leerzeilen trennen Absätze, eine Zeile mit `# ` am Anfang ist eine Überschrift |
| `updated_at` | Zeitpunkt? | letzte Änderung, `null` ohne Bedingungen |
| `editable` | Wahrheitswert | ob der Aufrufer den Text ändern darf (Recht des Bereichs) |

### LoanTermsIn

Anfrage von `PUT /g/{slug}/loan-terms/{scope}`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `text` | Text | ja | schlichter Text, nach dem Kürzen höchstens 20.000 Zeichen (gesendet höchstens 80.000, sonst `422` nach der Prüfung des Rechts). Leer löscht die Bedingungen |

### ShopsOut

Die Shop-Liste einer Gruppe, Antwort von `GET /g/{slug}/shops` und `PUT /g/{slug}/shops`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `values` | Text[] | die Shops in ihrer Reihenfolge, leer ohne Liste |
| `editable` | Wahrheitswert | ob der Aufrufer die Liste ersetzen darf (Schreibrecht eines Moduls mit Kaufdaten) |

### ShopsIn

Anfrage von `PUT /g/{slug}/shops`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `values` | Text[] | ja | die Shops in ihrer Reihenfolge, je höchstens 200 Zeichen, höchstens 200 Werte; mehrfache Werte (auch in anderer Groß- und Kleinschreibung) zählen einmal, leer löscht die Liste |

### SlipSettingsOut

Die Unterschriftszeilen auf dem Schein einer Gruppe, Antwort von `GET /g/{slug}/slip-settings` und `PUT /g/{slug}/slip-settings`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `signatures` | Wahrheitswert | ob der Schein eine Empfangsbestätigung mit Zeilen für Ort und Datum, Empfänger und Ausgebenden druckt |
| `guardian_line` | Wahrheitswert | ob die Zeile für Erziehungsberechtigte eingeschaltet ist |
| `guardian_line_printed` | Wahrheitswert | ob der Schein diese Zeile wirklich druckt, nur zusammen mit `signatures` |
| `editable` | Wahrheitswert | ob der Aufrufer die Schalter ändern darf (`gruppe.verwalten`) |

### SlipSettingsIn

Anfrage von `PUT /g/{slug}/slip-settings`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `signatures` | Wahrheitswert | ja | Empfangsbestätigung und Unterschriftszeilen drucken |
| `guardian_line` | Wahrheitswert | ja | zusätzlich die Zeile „Unterschrift Erziehungsberechtigte/r (bei Minderjährigen)“, gedruckt nur mit `signatures` |

### LoanInput

Anfrage von `POST /g/{slug}/loans`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `kind` | Text | ja | Art des Objekts, höchstens 64 Zeichen, `noten.score_set` oder `inventar.item` |
| `object_id` | UUID | ja | Objekt der eigenen Gruppe |
| `recipient` | Text? | ohne `register_person_id` | Name, höchstens 200 Zeichen, Standard leer. Passt er genau auf ein Mitglied, wird es `member`; passt er genau auf eine Person des Mitgliederregisters (bei eingeschaltetem Modul), wird es `register`, sonst `text`. Fehlen `recipient` und `register_person_id`, antwortet der Server mit `422` „Bitte angeben, wer es bekommt.“ |
| `register_person_id` | UUID? | nein | Person des Mitgliederregisters der Gruppe (`recipient_kind` = `register`). Braucht das Modul Mitgliederverwaltung, sonst und bei einer Person eines anderen Vereins `422`. Ersetzt `recipient`. Neues optionales Feld (#721) |
| `contact` | Text? | nein | Kontakt, höchstens 200 Zeichen, nur für Freitext-Empfänger |
| `issued_on` | Datum? | nein | Standard heute, nicht in der Zukunft |
| `due_on` | Datum? | nein | geplante Rückgabe, nicht vor der Ausgabe |
| `condition` | [Condition](#condition)? | nein | Zustand bei der Ausgabe: Wert oder deutsche Bedeutung (`Gut`), anderes `422` |
| `note` | Text? | nein | Notiz, höchstens 2000 Zeichen |
| `quantity` | Zahl | nein | Einheiten, mindestens 1, Standard 1. Über 1 nur für einen Bestand, höchstens dessen freie Einheiten. Neues optionales Feld |
| `override_reservation` | Wahrheitswert | nein | Standard `false`. `true` gibt auch aus, wenn ein Projekt das Objekt für den Zeitraum vorgemerkt hat (#453). Nur für Nutzer mit `organisation.schreiben` oder `inventar.schreiben` (in der Gruppe, die vorgemerkt hat), sonst `409`. Neues optionales Feld |
### LoanManyInput

Anfrage von `POST /g/{slug}/loans/batch`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `kind` | Text | ja | Art der Objekte, höchstens 64 Zeichen, `noten.score_set` oder `inventar.item` |
| `items` | Liste von [LoanManyLineInput](#loanmanylineinput) | ja | 1 bis 200 Objekte der eigenen Gruppe |
| `recipient` | Text? | ohne `membership_id` | Name, höchstens 200 Zeichen. Passt er genau auf ein Mitglied, wird es `member`, sonst `text`. Mit `membership_id` ignoriert |
| `membership_id` | UUID? | ohne `recipient` | Mitglied der Gruppe, das alles bekommt, auch wenn zwei Mitglieder denselben Namen tragen. Die Ausleihen behalten den aktuellen Anzeigenamen |
| `contact` | Text? | nein | Kontakt, höchstens 200 Zeichen, nur für Freitext-Empfänger |
| `issued_on` | Datum? | nein | Standard heute, nicht in der Zukunft |
| `due_on` | Datum? | nein | geplante Rückgabe, nicht vor der Ausgabe, leer für ohne Termin |
| `note` | Text? | nein | Notiz für jede Ausleihe, höchstens 2000 Zeichen |
| `with_parts` | Wahrheitswert | nein | Standard `false`. `true` gibt die Teile von Sätzen mit ihrem Hauptobjekt aus. Ein Teil, das auch in `items` steht, geht einmal aus, mit eigenem Zustand |
| `override_reservation` | Wahrheitswert | nein | Standard `false`. `true` gibt auch aus, wenn ein Projekt das Objekt für den Zeitraum vorgemerkt hat (#453). Nur für Nutzer mit `organisation.schreiben` oder `inventar.schreiben` (in der Gruppe, die vorgemerkt hat), sonst steht das Objekt in `problems` |
Fehlen `recipient` und `membership_id`, antwortet der Server mit `422`.

### LoanManyLineInput

Ein Objekt in `LoanManyInput.items`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `object_id` | UUID | ja | das Objekt |
| `condition` | [Condition](#condition)? | nein | Zustand bei der Ausgabe für dieses Objekt: Wert oder deutsche Bedeutung (`Gut`), anderes `422` |
| `quantity` | Zahl | nein | Einheiten eines Bestands, mindestens 1, Standard 1, höchstens die freien Einheiten; Einzelstücke nehmen nur 1. Neues optionales Feld |

### IssueInput

Anfrage von `POST /g/{slug}/inventory/items/{item_id}/loans`. Der Gegenstand steht im Pfad, die Art `inventar.item` ist fest.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `recipient` | Text? | ohne `register_person_id` | Name, höchstens 200 Zeichen, Standard leer. Passt er genau auf ein Mitglied, wird es `member`; passt er genau auf eine Person des Mitgliederregisters (bei eingeschaltetem Modul), wird es `register`, sonst `text`. Fehlen `recipient` und `register_person_id`, antwortet der Server mit `422` „Bitte angeben, wer es bekommt.“ |
| `register_person_id` | UUID? | nein | Person des Mitgliederregisters der Gruppe (`recipient_kind` = `register`). Braucht das Modul Mitgliederverwaltung, sonst und bei einer Person eines anderen Vereins `422`. Ersetzt `recipient`. Neues optionales Feld (#721) |
| `contact` | Text? | nein | Kontakt, höchstens 200 Zeichen, nur für Freitext-Empfänger |
| `issued_on` | Datum? | nein | Standard heute, nicht in der Zukunft |
| `due_on` | Datum? | nein | geplante Rückgabe, nicht vor der Ausgabe |
| `condition` | [Condition](#condition)? | nein | Zustand bei der Ausgabe: Wert oder deutsche Bedeutung (`Gut`), anderes `422` |
| `note` | Text? | nein | Notiz, höchstens 2000 Zeichen |
| `with_parts` | Wahrheitswert | nein | Standard `false`. `true` gibt die Teile des Satzes mit aus, jedes mit eigener Ausleihe. Neues optionales Feld |
| `quantity` | Zahl | nein | Einheiten, mindestens 1, Standard 1. Über 1 nur für einen Bestand, höchstens dessen freie Einheiten. Neues optionales Feld |
| `override_reservation` | Wahrheitswert | nein | Standard `false`. `true` gibt auch aus, wenn ein Projekt das Objekt für den Zeitraum vorgemerkt hat (#453). Nur für Nutzer mit `organisation.schreiben` oder `inventar.schreiben` (in der Gruppe, die vorgemerkt hat), sonst `409`. Neues optionales Feld |
### ExtendInput

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `due_on` | Datum? | ja | neuer Termin, `null` für ohne Termin |
| `note` | Text? | nein | Notiz, höchstens 2000 Zeichen |
| `override_reservation` | Boolean | nein | Standard `false`; `true` verschiebt den Termin trotz einer Vormerkung eines Projekts in deren Zeitraum (#453), nur mit `organisation.schreiben` oder `inventar.schreiben` in der vormerkenden Gruppe, sonst `409` |

### ReturnInput

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `returned_on` | Datum? | nein | Standard heute, nicht vor der Ausgabe und nicht in der Zukunft |
| `condition` | [Condition](#condition)? | nein | Zustand bei der Rückgabe: Wert oder deutsche Bedeutung (`Gut`), anderes `422` |
| `note` | Text? | nein | Notiz, höchstens 2000 Zeichen |
| `quantity` | Zahl? | nein | nur für Bestände: Einheiten, die zurückkommen, mindestens 1, höchstens die ausgegebenen der Ausleihe. Leer heißt alle. Bei weniger bleibt der Rest als offene Ausleihe unter der alten Id, die Antwort ist die neue, geschlossene Ausleihe. Neues optionales Feld |

### HandoverReturnInput

Anfrage von `POST /g/{slug}/loans/{loan_id}/handover` (#925).

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `returned_on` | Datum? | nein | Standard heute, nicht vor der Ausgabe und nicht in der Zukunft, gilt für alle Zeilen |
| `note` | Text? | nein | Notiz, höchstens 2000 Zeichen, wird an jede zurückgenommene Ausleihe gehängt |
| `lines` | Liste von [HandoverLineInput](#handoverlineinput) | ja | die Objekte, die zurückkommen, mindestens 1, höchstens 500 |

### HandoverLineInput

Ein Objekt einer Übergabe, das zurückkommt.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `loan_id` | UUID | ja | Ausleihe des Objekts, eine aus `GET …/handover` |
| `condition` | [Condition](#condition)? | nein | Zustand bei der Rückgabe dieses Objekts: Wert oder deutsche Bedeutung (`Gut`), anderes `422`. Leer lässt ihn offen |
| `quantity` | Zahl? | nein | nur für Bestände: zurückkommende Einheiten, mindestens 1, höchstens die ausgegebenen. Leer heißt alle |

### WriteOffInput

Anfrage von `POST /g/{slug}/loans/{loan_id}/write-off` und `POST /g/{slug}/inventory/loans/{item_loan_id}/write-off`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `quantity` | Zahl? | nein | verlorene Einheiten, mindestens 1, höchstens die ausgegebenen der Ausleihe. Leer heißt alle Einheiten der Ausleihe |
| `note` | Text? | nein | Was passiert ist, höchstens 2000 Zeichen, wird an die Notiz der Ausleihe angehängt |

### ItemReturnInput

Anfrage von `POST /g/{slug}/inventory/loans/{item_loan_id}/return`: alle Felder von [ReturnInput](#returninput) und dazu:

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `with_parts` | Wahrheitswert | nein | Standard `false`. `true` nimmt auch die offenen Ausleihen der Teile an denselben Empfänger zurück, am selben Tag |

### ItemLoanOut

Antwort von Ausgabe und Rückgabe eines Gegenstands: alle Felder von [LoanOut](#loanout) und dazu:

| Feld | Typ | Bedeutung |
|---|---|---|
| `parts` | Liste von [LoanOut](#loanout) | Ausleihen der Teile, die im selben Request ausgegeben oder zurückgenommen wurden; leer ohne `with_parts` |
| `skipped` | Liste von Text | nur bei der Ausgabe: je nicht ausgegebenem Teil ein Text (Sprache der Anfrage) aus Bezeichnung und Grund (zum Beispiel schon ausgegeben); leer sonst |

### LoanBatchInput

Anfrage von `POST /g/{slug}/inventory/loans/batch`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `action` | Text | ja | `issue` (ausgeben) oder `return` (zurücknehmen) |
| `items` | Liste von [BatchLineInput](#batchlineinput) | ja | 1 bis 200 Gegenstände, doppelte `item_id` zählen einmal |
| `recipient` | Text? | nur bei `issue` | Name, 1 bis 200 Zeichen. Passt er genau auf ein Mitglied, wird es `member`, sonst `text`. Fehlt er bei `issue`, antwortet der Server mit `422` |
| `contact` | Text? | nein | Kontakt, höchstens 200 Zeichen, nur für Freitext-Empfänger |
| `issued_on` | Datum? | nein | nur bei `issue`, Standard heute, nicht in der Zukunft |
| `due_on` | Datum? | nein | nur bei `issue`, geplante Rückgabe, nicht vor der Ausgabe |
| `condition` | [Condition](#condition)? | nein | nur bei `issue`, Zustand bei der Ausgabe für alle Gegenstände: Wert oder deutsche Bedeutung (`Gut`), anderes `422` |
| `note` | Text? | nein | nur bei `issue`, Notiz für alle Ausleihen, höchstens 2000 Zeichen |
| `returned_on` | Datum? | nein | nur bei `return`, Standard heute, nicht in der Zukunft |
| `with_parts` | Wahrheitswert | nein | Standard `false`. `true` gibt die Teile von Sätzen mit aus bzw. nimmt sie mit zurück |
| `override_reservation` | Wahrheitswert | nein | Standard `false`. nur bei `issue`: `true` gibt auch aus, wenn ein Projekt das Objekt für den Zeitraum vorgemerkt hat (#453). Nur für Nutzer mit `organisation.schreiben` oder `inventar.schreiben` (in der Gruppe, die vorgemerkt hat), sonst steht das Objekt in `problems`. Neues optionales Feld |
### BatchLineInput

Ein Gegenstand in `LoanBatchInput.items`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `item_id` | UUID | ja | der Gegenstand |
| `condition` | [Condition](#condition)? | nein | nur bei `return`: gesehener Zustand, Wert oder deutsche Bedeutung (`Gut`), anderes `422`. Die Ausleihe speichert den Wert, der Gegenstand bekommt den Zustand nur mit `inventar.schreiben` (und bei Freigaben der Stufe `write`) |
| `note` | Text? | nein | nur bei `return`: Notiz zu diesem Gegenstand, höchstens 2000 Zeichen |
| `quantity` | Zahl? | nein | nur für Bestände, mindestens 1: bei `issue` die auszugebenden Einheiten (leer heißt 1, höchstens die freien), bei `return` die zurückkommenden (leer heißt alle). Neues optionales Feld |

### LoanBatchOut

Antwort von `POST /g/{slug}/loans/batch` und `POST /g/{slug}/inventory/loans/batch`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `loans` | Liste von [LoanOut](#loanout) | Ausleihen der gesendeten Objekte, in der Reihenfolge von `items` (ohne Dubletten). Ein gesendetes Teil, dessen Hauptobjekt mit `with_parts` ebenfalls gesendet wurde, steht bei `POST …/inventory/loans/batch` in `parts`, bei `POST …/loans/batch` gleich nach seinem Hauptobjekt |
| `parts` | Liste von [LoanOut](#loanout) | Ausleihen der Teile, die nicht gesendet wurden und mit ausgegeben oder zurückgenommen wurden; leer ohne `with_parts` |
| `skipped` | Liste von Text | nur bei der Ausgabe: je Teil, das niemand gesendet hat und das nicht mitgehen konnte, ein Text (Sprache der Anfrage) aus Bezeichnung und Grund; leer sonst |

Geht mindestens ein gesendetes Objekt nicht, ist nichts gespeichert. Die Antwort ist `422`, `detail` enthält zusätzlich `problems` mit einem Eintrag je Objekt:

| Feld | Typ | Bedeutung |
|---|---|---|
| `object_id` | UUID | das Objekt, wie gesendet |
| `label` | Text | Name des Objekts. Bei einer ID, die die Gruppe nicht sieht (unbekannt oder fremd), leer (`…/inventory/loans/batch`) oder „Unbekanntes Objekt“ (`…/loans/batch`) |
| `error` | Text | Grund in der Sprache der Anfrage, zum Beispiel schon ausgegeben oder ausgesondert |
| `reserved` | Wahrheitswert | `true`, wenn ein Projekt das Objekt für den Zeitraum vorgemerkt hat und der Nutzer es mit `override_reservation` trotzdem ausgeben dürfte; `error` nennt Projekt und Zeitraum |

---

## Setlists

### SetlistSummary

Eine Setlist in einer Liste.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Setlist |
| `name` | Text | Name |
| `event_date` | Datum? | Tag der Veranstaltung |
| `location` | Text? | Ort |
| `kind` | [SetlistKind](#setlistkind) | `event` oder `repertoire` für eine Mappe |
| `type_id` | UUID? | Typ des Auftritts ([SetlistTypeOut](#setlisttypeout)), `null` bei einer Mappe. Neues Feld |
| `type_name` | Text? | Name des Typs, wie die Gruppe ihn schreibt (z. B. Konzert), `null` bei einer Mappe. Neues Feld |
| `status` | [SetlistStatus](#setliststatus) | geplant oder gespielt (eine Mappe ist immer `planned`) |
| `played_at` | Zeitpunkt? | wann als gespielt markiert |
| `sort_mode` | [SetlistSortMode](#setlistsortmode) | Reihenfolge der Stücke. Neues Feld |
| `recordings` | Liste von [RecordingOut](#recordingout) | Aufnahmen zur Setlist, in der gespeicherten Reihenfolge, leer wenn keine, bei einer Mappe immer leer (Aufnahmen gibt es nur für Auftritte). Auch im Sync (`GET /sync`). Neues Feld |

### SetlistPage

Antwort von `GET /g/{slug}/setlists`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [SetlistSummary](#setlistsummary) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### RecordingOut

Eine Aufnahme einer Setlist (etwa ein Video des Auftritts).

| Feld | Typ | Bedeutung |
|---|---|---|
| `label` | Text? | Bezeichnung wie „Teil 1“, `null` ohne |
| `url` | Text | Webadresse (`http` oder `https`), z. B. `https://video.example/auftritt-1` |

### SetlistDetail

Eine Setlist mit Zeilen. Hat alle Felder von [SetlistSummary](#setlistsummary) und zusätzlich:

| Feld | Typ | Bedeutung |
|---|---|---|
| `rows` | Liste von [RowOut](#rowout) | Zeilen in Reihenfolge, bei gespielten Setlists der eingefrorene Stand |
| `total_duration_seconds` | Zahl | Summe der bekannten Dauern, Stücke ohne Dauer zählen 0 |
| `missing_durations` | Zahl | Zahl der Stücke ohne Dauer (die Summe ist dann unvollständig) |
| `sections` | Liste von [SectionOut](#sectionout) | Dauer je Abschnitt (#995), leer, wenn die Setlist keine Überschrift hat |
| `version` | Text | Ändert sich mit jedem Speichern (Angaben, Status, Einträge, Aufnahmen), nicht wenn ein Stück umbenannt wird. Beim nächsten `PUT` mitschicken, der Inhalt hat keine Bedeutung (#1083). Neues Feld |

### SectionOut

Dauer eines Abschnitts einer Setlist: eine Überschrift und die Stücke bis zur nächsten Überschrift. Zeilen, die der forScore-Import als Hinweis in einen Entwurf schreibt („Noch nicht importiert: …“), teilen keinen Abschnitt ab. Die Dauern aller Abschnitte ergeben `total_duration_seconds`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `row_index` | Zahl? | Position der Überschrift in `rows`, ab 0. `null` bei den Stücken vor der ersten Überschrift |
| `text` | Text? | Text der Überschrift, `null` bei den Stücken vor der ersten Überschrift |
| `piece_count` | Zahl | Zahl der Stücke im Abschnitt |
| `duration_seconds` | Zahl | Summe der bekannten Dauern, Stücke ohne Dauer zählen 0 |
| `missing_durations` | Zahl | Zahl der Stücke ohne Dauer (die Summe ist dann unvollständig) |

### RowOut

Eine Zeile einer Setlist, Stück oder Überschrift.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | [SetlistEntryKind](#setlistentrykind) | Stück oder Überschrift |
| `text` | Text? | Text einer Überschrift, bei Stücken `null` |
| `number` | Zahl? | Nummer des Stücks ab 1 (nur Stücke werden gezählt), bei Überschriften `null` |
| `title` | Text? | Titel (nur Stücke) |
| `composer` | Text? | Komponist (nur Stücke) |
| `arranger` | Text? | Arrangeur (nur Stücke) |
| `publisher` | Text? | Verlag (nur Stücke) |
| `gema_work_number` | Text? | GEMA-Werknummer (nur Stücke) |
| `duration_seconds` | Zahl? | Dauer in Sekunden (nur Stücke) |
| `tempo_bpm` | Zahl? | Tempo in Schlägen pro Minute (nur Stücke). Bei gespielten Setlists aus der Zeit vor diesem Feld `null`. Neues optionales Feld |
| `time_signature` | Text? | Taktart (nur Stücke), sonst wie `tempo_bpm`. Neues optionales Feld |
| `musical_key` | Text? | Code der klingenden Tonart (nur Stücke), sonst wie `tempo_bpm`. Neues optionales Feld |
| `archive_number` | Text? | Archivnummer (nur Stücke) |
| `score_set_id` | UUID? | Notensatz des Stücks. Im eingefrorenen Stand einer gespielten Setlist immer `null` |

### SetlistInput

Anfrage von `POST /g/{slug}/setlists`. Zum Ändern dient [SetlistUpdate](#setlistupdate).

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | ja | Name, mindestens ein Zeichen, Leerzeichen am Rand fallen weg |
| `kind` | [SetlistKind](#setlistkind) | ja | `event` oder `repertoire` für eine Mappe. Später nicht mehr änderbar |
| `type_id` | UUID? | nein | Typ des Auftritts, einer der Typen der Gruppe. Weggelassen: der erste Typ. Bei einer Mappe ignoriert. Ein Typ einer anderen Gruppe oder ein unbekannter ergibt `422`. Neues optionales Feld |
| `event_date` | Datum? | nein | Tag der Veranstaltung, bei einer Mappe ignoriert |
| `location` | Text? | nein | Ort, bei einer Mappe ignoriert |
| `sort_mode` | [SetlistSortMode](#setlistsortmode)? | nein | Reihenfolge der Stücke einer Mappe. Weggelassen: `manual`. Andere Setlists sind immer `manual`. Neues optionales Feld |
| `entries` | Liste von [EntryInput](#entryinput)? | nein | alle Einträge in Reihenfolge. Weggelassen oder `null`: keine |
| `template_id` | UUID? | nein | Vorlage, deren Einträge die neue Setlist bekommt (#854). Eine Setlist-Vorlage für `event`, eine Mappen-Vorlage für `repertoire`, sonst `422`; nicht zusammen mit `entries`. Neues optionales Feld |
| `recordings` | Liste von [RecordingInput](#recordinginput)? | nein | alle Aufnahmen, höchstens 10. Weggelassen oder `null`: keine. Nur für Auftritte: nicht leer bei einer Mappe (`kind` = `repertoire`) ergibt `422`. Zum alleinigen Ändern gibt es `PUT …/recordings`. Neues optionales Feld |

### SetlistUpdate

Anfrage von `PUT /g/{slug}/setlists/{setlist_id}`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | ja | Name, mindestens ein Zeichen, Leerzeichen am Rand fallen weg |
| `kind` | [SetlistKind](#setlistkind) | ja | `event` oder `repertoire` für eine Mappe. Muss dem gespeicherten Wert entsprechen, sonst `422` |
| `type_id` | UUID? | nein | Typ des Auftritts, einer der Typen der Gruppe. Weggelassen: Der Typ bleibt. Bei einer Mappe ignoriert. Ein Typ einer anderen Gruppe oder ein unbekannter ergibt `422`, ein anderer Typ bei einer gespielten Setlist `409`. Neues optionales Feld |
| `event_date` | Datum? | nein | Tag der Veranstaltung, bei einer Mappe ignoriert |
| `location` | Text? | nein | Ort, bei einer Mappe ignoriert |
| `sort_mode` | [SetlistSortMode](#setlistsortmode)? | nein | Reihenfolge der Stücke einer Mappe. Weggelassen: behalten. Andere Setlists sind immer `manual`. Neues optionales Feld |
| `entries` | Liste von [EntryInput](#entryinput)? | nein | alle Einträge in Reihenfolge. Weggelassen oder `null`: Einträge unverändert. `[]`: alle entfernen. Bei einer gespielten Setlist muss es fehlen |
| `recordings` | Liste von [RecordingInput](#recordinginput)? | nein | alle Aufnahmen, höchstens 10. Weggelassen oder `null`: unverändert. `[]`: alle löschen. Ersetzt die ganze Liste. Auch bei gespielten Setlists erlaubt. Nur für Auftritte: nicht leer bei einer Mappe (`kind` = `repertoire`) ergibt `422`. Zum alleinigen Ändern gibt es `PUT …/recordings`. Neues optionales Feld |
| `version` | Text | ja | `version` aus [SetlistDetail](#setlistdetail), bei einer älteren `409`, nichts wird geändert (#1083) |

### RecordingInput

Eine Aufnahme beim Speichern einer Setlist.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `label` | Text? | nein | Bezeichnung, höchstens 100 Zeichen, leer bedeutet keine |
| `url` | Text | ja | Webadresse, nur `http` oder `https` mit Host, sonst `422` |

### SetlistShareIn

Anfrage von `PUT /g/{slug}/setlists/{setlist_id}/share` (#925).

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `expires_on` | Datum? | nein | letzter Tag, an dem der Link gilt (bis Tagesende), `null` oder weggelassen: unbefristet |
| `show_recordings` | Boolean | nein | Standard `false`; `true` zeigt die Aufnahmen der Setlist auf der öffentlichen Seite |

### SetlistShareOut

Der Freigabelink einer Setlist (#925).

| Feld | Typ | Bedeutung |
|---|---|---|
| `active` | Boolean | ob die Setlist einen Link hat, der funktioniert; ein abgelaufener zählt nicht |
| `url` | Text? | öffentliche Adresse (`<BASE_URL>/s/<Token>`), `null` ohne Link |
| `expires_at` | Zeitstempel? | Ende des letzten Gültigkeitstags, `null` ohne Befristung oder ohne Link |
| `show_recordings` | Boolean | ob die Seite die Aufnahmen zeigt, `false` ohne Link |

### SetlistCreated

Antwort von `POST /g/{slug}/setlists`. Hat alle Felder von [SetlistDetail](#setlistdetail) und zusätzlich:

| Feld | Typ | Bedeutung |
|---|---|---|
| `dropped_pieces` | Liste von Text | Titel der Stücke der Vorlage, die ausgelassen wurden, weil ihr Notensatz inzwischen gelöscht ist. Leer ohne Vorlage. Neues Feld |

### SetlistTemplateOut

Eine Vorlage für Setlists oder Mappen (#854).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Vorlage |
| `name` | Text | Name, höchstens 100 Zeichen, je Art in der Gruppe eindeutig (Groß- und Kleinschreibung zählen nicht) |
| `kind` | [SetlistKind](#setlistkind) | `event` für eine Setlist-Vorlage, `repertoire` für eine Mappen-Vorlage |
| `entries` | Liste von [TemplateEntryOut](#templateentryout) | Zeilen in Reihenfolge |

### TemplateEntryOut

Eine Zeile einer Vorlage.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | [SetlistEntryKind](#setlistentrykind) | Stück oder Überschrift |
| `score_set_id` | UUID? | Notensatz eines Stücks. `null` bei Überschriften und bei einem Stück, dessen Notensatz gelöscht wurde (es wird beim Anwenden ausgelassen) |
| `title` | Text? | Titel des Stücks beim Speichern der Vorlage |
| `text` | Text? | Text einer Überschrift |

### TemplateNameInput

Anfrage von `POST /g/{slug}/setlists/{setlist_id}/template` und `PUT /g/{slug}/setlist-templates/{setlist_template_id}`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | ja | Name der Vorlage, höchstens 100 Zeichen |

### SetlistCopyInput

Anfrage von `POST /g/{slug}/setlists/{setlist_id}/copy`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text? | nein | Name der Kopie, höchstens 100 Zeichen (sonst 422). Weggelassen: `Kopie von <Name>` |
| `event_date` | Datum? | nein | Datum der Kopie, bei einer Mappe ignoriert |
| `location` | Text? | nein | Ort der Kopie, bei einer Mappe ignoriert |

### SetlistTypeOut

Ein Typ, den eine Setlist haben kann (#853). Jede Gruppe pflegt ihre Liste, neue Gruppen beginnen mit Konzert, Probe und Umzug.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Typs |
| `name` | Text | Name, höchstens 100 Zeichen, in der Gruppe eindeutig (Groß- und Kleinschreibung zählen nicht) |
| `position` | Zahl | Stelle in der Liste, ab 0 |
| `setlist_count` | Zahl | wie viele Setlists den Typ haben |

### SetlistTypeInput

Anfrage von `POST` und `PUT /g/{slug}/setlist-types…`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text? | beim Anlegen | Name. Beim Ändern weggelassen: bleibt |
| `position` | Zahl? | nein | neue Stelle in der Liste ab 0, hinter dem Ende heißt „ans Ende“. Weggelassen: bleibt, beim Anlegen steht der Typ am Ende |

### EntryInput

Eine Zeile beim Speichern einer Setlist.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `kind` | [SetlistEntryKind](#setlistentrykind) | ja | `piece` oder `heading` |
| `score_set_id` | UUID? | bei `piece` | Notensatz **dieser Gruppe** |
| `text` | Text? | bei `heading` | Text der Überschrift, nicht leer |

---

## Offline-Abgleich

### ScoreSyncOut

Antwort von `GET /g/{slug}/sync`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `cursor` | Text | Undurchsichtiger Cursor für den nächsten Aufruf als `since`. Die App speichert ihn erst, wenn sie die Seite übernommen hat |
| `has_more` | Bool | Es folgt sofort eine weitere Seite |
| `full` | Bool | Die Seite gehört zu einem vollständigen Abgleich (ohne `since` begonnen). Nach dessen letzter Seite entfernt die App alles, was in keiner Seite vorkam |
| `score_sets` | Liste von [SyncScoreSet](#syncscoreset) | Neue oder geänderte Notensätze |
| `setlists` | Liste von [SetlistDetail](#setlistdetail) | Neue oder geänderte Setlists mit ihren Zeilen |
| `deleted` | Liste von [DeletedOut](#deletedout) | Gelöschte Notensätze und Setlists |

### SyncScoreSet

Ein Notensatz wie [ScoreSetSummary](#scoresetsummary), dazu:

| Feld | Typ | Bedeutung |
|---|---|---|
| `id`, `piece`, `archive_number`, `storage_location`, `publisher_url`, `recording_url`, `status`, `loan` | | wie bei [ScoreSetSummary](#scoresetsummary). `loan` ist neu und optional, Empfänger und Id nur mit `noten.ausleihen` |
| `files` | Liste von [SyncFile](#syncfile) | **Alle** aktuellen Dateien in Partiturreihenfolge. Eine Datei, die die App kennt und die hier fehlt, ist gelöscht |
| `version` | Text | wie in [ScoreSetDetail](#scoresetdetail), eine Änderung geht damit auch vom offline gehaltenen Stand aus |
| `short_code` | Text? | Code des Kurzlinks im QR-Code eines Etiketts (10 Zeichen, Großbuchstaben), damit die App ein gescanntes Etikett auch ohne Netz öffnet (#1339). `null`, solange es ihn nicht gibt. Neues optionales Feld |

### SyncFile

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Datei |
| `role` | [ScoreFileRole](#scorefilerole) | Partitur, Stimme oder Sonstiges |
| `instrument_id` | UUID? | Instrument der Stimme |
| `tuning` | Text? | Stimmung der Stimme (neu, #282) |
| `part` | Text? | Stimmbezeichnung, zum Beispiel `2`, `Solo`, `1+2` (neu, #282) |
| `label` | Text | Instrument mit Stimmung und Bezeichnung, zum Beispiel `Klarinette in B 2` |
| `filename` | Text | Name zum Speichern |
| `page_count` | Zahl | Seiten |
| `size_bytes` | Zahl | Größe der gespeicherten Datei in Bytes. Der Download ohne `metadata` hat genau diese Größe, mit `metadata=true` kann die Kopie abweichen |
| `sha256` | Text | SHA-256 der gespeicherten Datei (hex). Gleiche Prüfsumme heißt gleiche Datei: Die App speichert nach Inhalt und lädt nur, was sie noch nicht hat. Der Download ohne `metadata` hat genau diese Prüfsumme und lässt sich damit prüfen, die Kopie mit `metadata=true` nicht |
| `own` | Bool | Stimme eines Instruments des Mitglieds |
| `download_path` | Text | Pfad des PDFs, mit demselben Token abrufen. Unterstützt `Range` |

### DeletedOut

Etwas, das weg ist: gelöscht, umgebucht, nicht mehr freigegeben oder nicht mehr für das Mitglied bestimmt (eine Kasse, die es nicht mehr sieht, ein vertraulich gewordener Punkt). Jeder Offline-Abgleich meldet es in derselben Form.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | Text | Art des Objekts, siehe unten |
| `id` | UUID | Id des Objekts |

| Abgleich | Werte von `kind` |
|---|---|
| `GET /g/{slug}/sync` | `score_set`, `setlist` |
| `GET /g/{slug}/inventory/sync` | `item`, `category` |
| `GET /g/{slug}/organisation/sync` | `project`, `package`, `task`, `milestone`, `checklist`, `checklist_item`, `note`, `document`, `shift_day`, `shift_area`, `shift`, `shift_assignment`, `shift_role`, `feedback`, `cash_register` |
| `GET /g/{slug}/committee/sync` | `meeting`, `topic`, `item`, `decision`, `task`, `document`, `appointment`, `bylaw_version` |
| `GET /g/{slug}/register/sync` | `person` |
| `GET /g/{slug}/accounting/sync` | `fiscal_year`, `ledger_group`, `ledger_account`, `money_account`, `cost_center`, `document`, `entry`, `proposal`, `expense` |
| `GET /g/{slug}/accounting/my-expenses/sync` | `expense` |

## Meine Mappe

### ShowRecordingsIn

Body und Antwort von `PUT /g/{slug}/folder/recordings` (#922).

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `show` | Wahrheitswert | ja | `true` zeigt die Links zu den Aufnahmen, `false` verbirgt sie |

### Folder

Antwort von `GET /g/{slug}/folder/{setlist_id}`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `setlist_id` | UUID | Id der Setlist |
| `setlist_name` | Text | Name der Setlist |
| `has_instruments` | Wahrheitswert | der Benutzer hat Instrumente eingetragen. Falsch heißt: alle Stücke fehlen |
| `pieces` | Liste von [FolderPiece](#folderpiece) | alle Stücke der Setlist in Reihenfolge |
| `missing` | Liste von Zahl | Nummern der Stücke ohne Stimme für den Benutzer |
| `page_count` | Zahl | Seiten aller Stimmen zusammen (Länge des zusammengeführten PDFs) |
| `part` | Text oder `null` | Schlüssel der gewählten Stimme (Query `part`), sonst `null` (neu, #392) |
| `since` | Datum oder `null` | nur Stücke, die am oder nach diesem Tag zur Setlist kamen (Query `since`), sonst `null` (neu, #408) |

### FolderPart

Eintrag von `GET /g/{slug}/folder/{setlist_id}/parts` (neu, #392).

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | Schlüssel der Stimme, Wert für den Query-Parameter `part` |
| `instrument_id` | UUID | Instrument der Stimme |
| `tuning` | Text oder `null` | Stimmung, zum Beispiel `B` |
| `part` | Text oder `null` | Stimmbezeichnung, zum Beispiel `2` oder `Solo` |
| `label` | Text | Anzeigename, zum Beispiel `Horn in F 2` |

### FolderExportOut

Auftrag, den der Worker im Hintergrund baut (neu, #408). Antwort `202` von `download` und `forscore` mit `background=true` und von `GET …/exports/{export_id}`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Auftrags |
| `format` | Text | `pdf` (zusammengeführtes PDF), `zip` oder `forscore` (`.4ss` mit PDFs) |
| `part` | Text oder `null` | Schlüssel der gewählten Stimme, sonst `null` (eigene Instrumente) |
| `status` | Text | `queued` (wartet), `running` (wird gebaut), `done` (fertig), `failed` (fehlgeschlagen) |
| `done_files` | Zahl | bisher geschriebene Dateien |
| `total_files` | Zahl | alle Dateien, das Inhaltsverzeichnis zählt als eine |
| `message` | Text oder `null` | Grund eines Fehlers, in der Sprache der Anfrage |
| `created_at` | Zeitstempel | angelegt |
| `finished_at` | Zeitstempel oder `null` | beendet |
| `status_path` | Text | Pfad zum Abfragen, mit demselben Token |
| `file_path` | Text oder `null` | Pfad der Datei, gesetzt sobald sie geholt werden kann |

### FolderExportStatus

Stand eines Auftrags im Hintergrund (neu, #408).

| Wert | Bedeutung |
|---|---|
| `queued` | wartet auf den Worker |
| `running` | wird gebaut, `done_files` zeigt den Fortschritt |
| `done` | fertig, die Datei ist über `file_path` abrufbar, solange sie im Zwischenspeicher liegt |
| `failed` | fehlgeschlagen, `message` nennt den Grund |

### FolderExportFormat

Was ein Auftrag baut (neu, #408).

| Wert | Bedeutung |
|---|---|
| `pdf` | zusammengeführtes PDF der Mappe |
| `zip` | ZIP mit einzelnen PDFs |
| `forscore` | forScore-Setlist (`.4ss`) mit PDFs |

### FolderPiece

| Feld | Typ | Bedeutung |
|---|---|---|
| `number` | Zahl | Nummer des Stücks in der Setlist, ab 1 |
| `score_set_id` | UUID | Notensatz des Stücks |
| `title` | Text | Titel |
| `files` | Liste von [FolderFile](#folderfile) | Stimmen des Benutzers, leer wenn keine passt |

### FolderFile

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Datei |
| `score_set_id` | UUID | Notensatz der Datei |
| `label` | Text | Anzeigename, zum Beispiel `Trompete in B 2` |
| `filename` | Text | Name des Downloads |
| `page_count` | Zahl | Seitenzahl |
| `size_bytes` | Zahl | Größe in Bytes |
| `sha256` | Text | SHA-256 der gespeicherten Datei (hex). Gleiche Prüfsumme heißt gleiche Datei (neu, #1064) |
| `download_path` | Text | Pfad zum Laden des PDFs (`/api/v1/g/{slug}/scores/{id}/files/{file_id}`), mit demselben Token |

---

## Fehlende Noten

### PartRequestReason

Warum jemand eine Stimme auf Papier braucht.

| Wert | Bedeutung |
|---|---|
| `lost` | verloren |
| `no_printer` | kann nicht selbst drucken |
| `never_received` | nie bekommen |
| `other` | anderer Grund, steht in `note` |

### PartRequestStatus

| Wert | Bedeutung |
|---|---|
| `open` | offen, der Notenwart besorgt die Noten noch |
| `ready` | liegt zum Abholen bereit |
| `handed_over` | übergeben |
| `declined` | abgelehnt, der Grund steht in `answer` |

### PartRequestFilter

Werte von `which` in `GET /g/{slug}/part-requests`.

| Wert | Bedeutung |
|---|---|
| `pending` | `open` und `ready` zusammen |
| `open` | nur offene |
| `ready` | nur bereitliegende |
| `handed_over` | nur übergebene |
| `declined` | nur abgelehnte |
| `all` | alle |

### PartRequestSort

Werte von `sort` in `GET /g/{slug}/part-requests`.

| Wert | Bedeutung |
|---|---|
| `person` | nach Person, dann nach Stück |
| `piece` | nach Stück, dann nach Person |

### PartRequestOut

Eine Stimme, die jemand auf Papier braucht (#1467).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Anfrage |
| `membership_id` | UUID? | Mitgliedschaft, `null` bei jemandem ohne Konto |
| `person_name` | Text | wer die Noten braucht |
| `score_set_id` | UUID? | Notensatz, `null` bei einem Stück, das nicht (mehr) im Archiv steht |
| `title` | Text | Titel des Stücks |
| `instrument_id` | UUID? | Instrument, `null` ohne Angabe |
| `tuning` | Text? | Stimmung |
| `part` | Text? | Stimmbezeichnung |
| `part_label` | Text? | Instrument mit Stimmung und Stimme, wie es auf der Seite steht |
| `reason` | [PartRequestReason](#partrequestreason) | Grund |
| `note` | Text? | Bemerkung für den Notenwart |
| `status` | [PartRequestStatus](#partrequeststatus) | wie weit die Anfrage ist |
| `answer` | Text? | Nachricht des Notenwarts zum Status, z. B. wo die Noten liegen |
| `created_by_name` | Text? | wer sie eingetragen hat, `null`, wenn der Benutzer nicht mehr existiert |
| `created_at` | Zeitpunkt | wann angefragt |
| `status_at` | Zeitpunkt | seit wann der Status gilt |
| `files` | Liste von [PartRequestFileOut](#partrequestfileout) | PDFs der Stimme im Archiv, leer ohne eine |

### PartRequestFileOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Datei |
| `label` | Text | Instrument mit Stimmung und Stimme |
| `page_count` | Zahl | Seiten |
| `download_path` | Text | Pfad der PDF, mit demselben Token abrufbar |

### PartRequestPage

Eine Seite der Anfragen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [PartRequestOut](#partrequestout) | Anfragen dieser Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### PartRequestItemIn

Eine Stimme eines Stücks. Nötig ist `score_set_id` oder `title`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `score_set_id` | UUID? | nein | Notensatz der Gruppe |
| `title` | Text? | ohne `score_set_id` | Titel eines Stücks, das nicht im Archiv steht, höchstens 300 Zeichen |
| `instrument_id` | UUID? | nein | Instrument. Fehlt es, gilt bei einem Mitglied das aus dem Profil, samt Stimmung und Stimme, wo `tuning` und `part` fehlen |
| `tuning` | Text? | nein | Stimmung, höchstens 20 Zeichen |
| `part` | Text? | nein | Stimmbezeichnung, höchstens 20 Zeichen |

### MyPartRequestsIn

Body von `POST /g/{slug}/part-requests/mine`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `items` | Liste von [PartRequestItemIn](#partrequestitemin) | ja | 1 bis 100 Stimmen |
| `reason` | [PartRequestReason](#partrequestreason) | ja | Grund, gilt für alle |
| `note` | Text? | nein | Bemerkung, höchstens 500 Zeichen, gilt für alle |

### PartRequestsIn

Body von `POST /g/{slug}/part-requests`. Nötig ist `membership_id` oder `person_name`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `membership_id` | UUID? | nein | Mitglied, das die Noten braucht, hat Vorrang |
| `person_name` | Text? | ohne `membership_id` | Name, höchstens 200 Zeichen; passt er auf genau ein Mitglied, ist es dieses Mitglied |
| `items` | Liste von [PartRequestItemIn](#partrequestitemin) | ja | 1 bis 100 Stimmen |
| `reason` | [PartRequestReason](#partrequestreason) | ja | Grund, gilt für alle |
| `note` | Text? | nein | Bemerkung, höchstens 500 Zeichen, gilt für alle |

### PartRequestStatusIn

Body von `POST /g/{slug}/part-requests/status`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `ids` | Liste von UUID | ja | Anfragen, mindestens eine, höchstens 1000 |
| `status` | [PartRequestStatus](#partrequeststatus) | ja | neuer Status |
| `answer` | Text? | bei `declined` | Nachricht an den Musiker, höchstens 500 Zeichen; fehlt sie, verschwindet die frühere |

## Bestandsimport

### ImportResult

Antwort von `POST /g/{slug}/stock-import`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `headers` | Liste von Text | Spaltenüberschriften der Datei |
| `mapping` | Objekt (Text auf Zahl) | Feldschlüssel auf den Spaltenindex (ab 0), der verwendet wurde |
| `rows` | Liste von [ImportRow](#importrow) | Ergebnis je Zeile |
| `importable` | Zahl | Zeilen, die angelegt würden (`create` und `reuse`) |
| `errors` | Zahl | Zeilen mit `error` |
| `created` | Zahl | tatsächlich angelegte Notensätze, bei `dry_run` immer 0 |

### ImportRow

| Feld | Typ | Bedeutung |
|---|---|---|
| `row` | Zahl | Zeilennummer wie in einer Tabellenkalkulation, die Überschrift ist Zeile 1 |
| `action` | Text | `create`, `reuse`, `skip` oder `error` (Bedeutung bei dem Endpunkt) |
| `messages` | Liste von Text | Gründe und Hinweise, in der Sprache der Anfrage |
| `values` | Objekt (Text auf Text) | die gelesenen Werte je Feldschlüssel, nur nicht leere |

---

## forScore-Abgleich

Modelle von `POST /g/{slug}/forscore-sync/read` und `POST /g/{slug}/forscore-sync`. Die Eingabemodelle ([ForscoreSource](#forscoresource) mit ihren Teilen) sind zugleich die Antwort von `…/read`, die App schickt sie unverändert zurück.

### ForscoreSource

Inhalt einer forScore-Datei.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `kind` | Text | ja | `backup` (`.4sb`) oder `setlist` (`.4ss`) |
| `files` | Liste von [ForscoreFile](#forscorefile) | ja | die PDFs, höchstens 5000 |
| `setlists` | Liste von [ForscoreSetlist](#forscoresetlist) | ja | die Setlists der Datei |

### ForscoreFile

Was forScore zu einem PDF weiß. Texte höchstens 500 Zeichen.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `file_path` | Text | ja | Name des PDFs in forScore, Setlist-Zeilen verweisen darauf |
| `title` | Text | ja | Titel wie in forScore, oft mit der Stimme |
| `composer` | Text? | nein | Komponist |
| `arranger` | Text? | nein | Arrangeur |
| `genre` | Text? | nein | Genre |
| `tags` | Liste von Text | nein | Stichwörter, Standard leer |
| `labels` | Liste von Text | nein | Labels, meist das Instrument |
| `libraries` | Liste von Text | nein | forScore-Bibliotheken des PDFs |
| `difficulty` | Zahl? | nein | 1 (leicht) bis 3 (schwer) |
| `duration_seconds` | Zahl? | nein | Dauer in Sekunden |
| `tempo_bpm` | Zahl? | nein | Tempo in Schlägen pro Minute |
| `time_signature` | Text? | nein | Taktart, höchstens 5 Zeichen, z. B. `6/8` |
| `musical_key` | Text? | nein | Tonart als Kürzel, höchstens 4 Zeichen, z. B. `Eb`, `F#m` |

### ForscoreSetlist

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | ja | Name der Setlist |
| `library` | Text? | nein | Bibliothek der Setlist |
| `items` | Liste von [ForscoreSetlistItem](#forscoresetlistitem) | ja | Zeilen, höchstens 1000 je Setlist und 20000 über alle Setlists der Quelle |

### ForscoreSetlistItem

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `title` | Text | ja | Titel der Zeile |
| `file_path` | Text? | nein | PDF der Zeile, `null` bei einem Trenner |
| `heading` | Wahrheitswert | nein | `true` für einen Trenner, Standard `false` |

### SourceRead

Antwort von `POST /g/{slug}/forscore-sync/read`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `source` | [ForscoreSource](#forscoresource) | Inhalt der Datei |
| `libraries` | Liste von [LibraryOut](#libraryout) | die Bibliotheken der Datei |
| `library` | Text? | vorgeschlagene Bibliothek: wie die Gruppe benannt, sonst die größte |
| `setlists` | Liste von Zahl | vorgeschlagene Setlists (Indexe): bei einem Export seine, bei einem Backup keine |

### LibraryOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Name der Bibliothek |
| `files` | Zahl | PDFs darin |

### SyncRequest

Body von `POST /g/{slug}/forscore-sync`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `source` | [ForscoreSource](#forscoresource) | ja | wie von `…/read` geliefert |
| `library` | Text? | nein | Bibliothek, deren PDFs zählen, `null` (Standard) für alle |
| `setlists` | Liste von Zahl | nein | Indexe der anzulegenden Setlists, Standard leer |
| `decisions` | Objekt (Text auf [WorkDecision](#workdecision)) | nein | Entscheidungen je `WorkOut.key`, Standard leer |
| `prefer_forscore` | Wahrheitswert | nein | forScores Wert für jedes abweichende Feld übernehmen, Standard `false` |
| `seen` | Objekt (UUID auf Objekt (Text auf Text))? | nein | `SyncResultOut.seen` des Berichts, nach dem entschieden wurde (#1304). Ein Wert, den seitdem jemand geändert oder geleert hat, bleibt dann stehen. Weggelassen oder `null`: es zählen die Werte, die jetzt gespeichert sind |
| `dry_run` | Wahrheitswert | nein | `true` (Standard) berichtet nur |

### WorkDecision

Entscheidung für ein Werk.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `score_set_id` | UUID? | nein | Notensatz der Gruppe, dem das Werk entspricht. Weggelassen: automatische Zuordnung. `null`: keinem Notensatz zuordnen |
| `take` | Liste von Text | nein | Feldnamen, deren forScore-Wert einen abweichenden Wert ersetzt (`ChangeOut.field`), Standard leer. Leere Felder werden immer gefüllt |

### SyncResultOut

Antwort von `POST /g/{slug}/forscore-sync`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `library` | Text? | verwendete Bibliothek |
| `setlists` | Liste von [SetlistPlanOut](#setlistplanout) | die Setlists, wie sie angelegt werden |
| `works` | Liste von [WorkOut](#workout) | die Werke der Datei |
| `matched` | Zahl | Werke mit Status `matched` |
| `uncertain` | Zahl | Werke mit Status `uncertain` |
| `missing` | Zahl | Werke mit Status `missing` |
| `fields` | Zahl | Werte, die geschrieben werden (bei `dry_run` würden) |
| `pieces_changed` | Zahl | Stücke, die Werte bekamen, bei `dry_run` 0 |
| `created_setlist_ids` | Liste von UUID | angelegte Entwurfs-Setlists, bei `dry_run` leer |
| `seen` | Objekt (UUID auf Objekt (Text auf Text)) | Stand der Werte je zugeordnetem Notensatz und Feld (leere Felder fehlen), zum unveränderten Zurückschicken in `SyncRequest.seen`. Neues Feld (#1304) |

### WorkOut

Ein Werk der Datei mit allen seinen PDFs.

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | stabile Kennung, Schlüssel in `decisions` |
| `title` | Text | Titel des Werks |
| `composer` | Text? | Komponist |
| `parts` | Liste von Text | Stimmen der PDFs |
| `files` | Zahl | Anzahl der PDFs |
| `status` | Text | `matched` (Notensatz zugeordnet), `uncertain` (Kandidaten, keiner gewählt) oder `missing` (kein Notensatz, das Werk bleibt unberührt) |
| `sure` | Wahrheitswert | ob der beste Kandidat ein eindeutiger Treffer ist |
| `score_set_id` | UUID? | zugeordneter Notensatz |
| `candidates` | Liste von [CandidateOut](#candidateout) | mögliche Notensätze |
| `changes` | Liste von [ChangeOut](#changeout) | Felder, zu denen forScore einen Wert hat. Leer, wenn `same_as` gesetzt ist |
| `same_as` | Text? | Titel eines anderen Werks der Datei mit demselben Notensatz. Dieses andere Werk trägt die Änderungen beider, die Werte werden zusammengeführt und nur einmal gezählt. `null`, wenn es keins gibt |

### CandidateOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `score_set_id` | UUID | Notensatz |
| `title` | Text | Titel |
| `composer` | Text? | Komponist |
| `archive_number` | Text? | Archivnummer |
| `similarity` | Zahl | Ähnlichkeit, 0 bis 100 |

### ChangeOut

Ein Feld, zu dem forScore einen Wert hat.

| Feld | Typ | Bedeutung |
|---|---|---|
| `field` | Text | Feldname, wie er in `take` steht |
| `label` | Text | Bezeichnung für die Anzeige |
| `tutti` | Text? | Wert in Tutti, wie angezeigt, `null` ohne Wert |
| `forscore` | Text | Wert aus forScore, wie angezeigt |
| `action` | Text | `fill` (Feld war leer, wird gefüllt), `keep` (Tutti-Wert bleibt) oder `take` (forScore-Wert ersetzt den Tutti-Wert) |
| `changed` | Wahrheitswert | ob der Wert in Tutti nicht mehr der aus `SyncRequest.seen` ist und deshalb stehen bleibt (`action` ist dann `keep`). Neues Feld (#1304) |

### SetlistPlanOut

Eine Setlist der Datei, wie sie angelegt wird (Entwurf).

| Feld | Typ | Bedeutung |
|---|---|---|
| `index` | Zahl | Index in `source.setlists` |
| `name` | Text | Name der Setlist |
| `lines` | Liste von [PlanLineOut](#planlineout) | die Zeilen |

### PlanLineOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | Text | `piece` oder `heading` |
| `text` | Text | Überschrift oder Hinweis, bei einem Stück der Titel des Werks |
| `score_set_id` | UUID? | Notensatz des Stücks |
| `work_key` | Text? | `WorkOut.key` des Werks |

---

## Import-Assistent

### ImportJobOut

Ein Auftrag des Import-Assistenten.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Auftrags |
| `filename` | Text | Name der hochgeladenen Datei, nur zur Anzeige |
| `status` | [ImportJobStatus](#importjobstatus) | Stand |
| `progress` | Zahl | Fortschritt in Prozent, 0 bis 100 |
| `message` | Text? | kurzer Hinweis zum Schritt oder der Grund eines Fehlers, in der Sprache der Anfrage |
| `page_count` | Zahl | Seiten des PDFs |
| `size_bytes` | Zahl | Größe in Bytes |
| `created_at` | Zeitpunkt | wann hochgeladen |
| `finished_at` | Zeitpunkt? | wann fertig oder fehlgeschlagen |
| `target_score_set_id` | UUID? | Notensatz, zu dem die Stimmen hinzugefügt werden sollen (beim Hochladen gewählt), `null` ohne Ziel |
| `source` | Text | `pdf` (gewöhnlicher Upload) oder `forscore` (PDF aus einem forScore-Setlist-Export, #390), Standard `pdf` |
| `setlist_id` | UUID? | Entwurfs-Setlist des forScore-Exports, in die der Notensatz beim Bestätigen kommt, sonst `null` |
| `queue_position` | Zahl? | Platz unter den wartenden Aufträgen der eigenen Gruppe (`1` ist der nächste), `null` außer bei `queued`. Andere Gruppen zählen nicht mit: Der Server bedient die Gruppen reihum, ein Auftrag wartet höchstens einen Auftrag je anderer wartender Gruppe ab |

### ImportJobPage

Antwort von `GET /g/{slug}/imports`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [ImportJobOut](#importjobout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### Review

Antwort von `GET /g/{slug}/imports/{job_id}/review`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `job` | [ImportJobOut](#importjobout) | der Auftrag |
| `suggested_title` | Text? | vorgeschlagener Titel |
| `suggested_composer` | Text? | vorgeschlagener Komponist |
| `suggested_arranger` | Text? | vorgeschlagener Arrangeur |
| `suggestion_confidence` | Dezimalzahl als Text? | Sicherheit der Vorschläge, 0 bis 1 (`0.9` mit Komponist oder Arrangeur, `0.7` nur Titel, `0.6` nur Komponist oder Arrangeur), `null` ohne Vorschlag, bisher eine Zahl (#1275) |
| `suggested_piece_id` | UUID? | Stück im Katalog, das wahrscheinlich dasselbe ist (als `piece_id` verwendbar) |
| `target_score_sets` | Liste von [ReviewTarget](#reviewtarget) | Notensätze, in die die Stimmen hinzugefügt werden können: das beim Hochladen gewählte Ziel zuerst, dann die der Gruppe zum vorgeschlagenen Stück |
| `parts` | Liste von [ReviewPart](#reviewpart) | gefundene Stimmen in Reihenfolge des PDFs |
| `instruments` | Liste von [ReviewInstrument](#reviewinstrument) | alle Instrumente zur Auswahl |
| `forscore` | [ForscoreFields](#forscorefields)? | Angaben aus forScore, `null` bei einem gewöhnlichen PDF. Beim Bestätigen kommen sie ins Stück, in ein vorhandenes nur in leere Felder |

### ForscoreFields

Was forScore zum PDF eines Setlist-Exports sagt (#390).

| Feld | Typ | Bedeutung |
|---|---|---|
| `title` | Text? | Titel in forScore, oft mit der Stimme darin |
| `composer` | Text? | Komponist |
| `arranger` | Text? | Arrangeur |
| `labels` | Liste von Text | Labels in forScore, meist das Instrument |
| `libraries` | Liste von Text | Bibliotheken in forScore, nur zur Anzeige |
| `genre` | Text? | Genre |
| `tags` | Liste von Text | Stichwörter |
| `difficulty` | Text? | `leicht`, `mittel` oder `schwer` |
| `duration_seconds` | Zahl? | Dauer in Sekunden |
| `tempo_bpm` | Zahl? | Tempo in Schlägen pro Minute |
| `time_signature` | Text? | Taktart, z. B. `6/8` |
| `musical_key` | Text? | Tonart als Code, z. B. `Eb` oder `F#m` |

### ReviewPart

Eine vom Assistenten gefundene Stimme.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der gefundenen Stimme (nur zur Anzeige, `ConfirmBody` kommt ohne sie aus) |
| `position` | Zahl | Reihenfolge im PDF, ab 0 |
| `instrument_id` | UUID? | erkanntes Instrument, `null` wenn nichts erkannt wurde |
| `tuning` | Text? | erkannte Stimmung (neu, #282) |
| `part` | Text? | erkannte Stimmbezeichnung (neu, #282) |
| `pages` | Liste von Zahl | Seiten des PDFs (ab 1), die zur Stimme gehören |
| `confidence` | Dezimalzahl als Text | Sicherheit 0 bis 1, der niedrigste Wert ihrer Seiten, höchstens drei Nachkommastellen, bisher eine Zahl (#1275) |
| `uncertain` | Wahrheitswert | ein Mensch soll hinsehen: kein Instrument oder Sicherheit unter 0,9 |
| `vision_suggested` | Wahrheitswert | das Instrument hat der optionale Bild-Fallback vorgeschlagen (immer auch `uncertain`) |
| `header_text` | Text | gelesener Text des Seitenkopfs der ersten Seite, Zeilen mit Zeilenumbruch. Taugt als Vorbelegung für `learn_synonym` |

### ReviewInstrument

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Instruments |
| `name` | Text | Name |
| `is_score` | Wahrheitswert | ist die Partitur (hat keine Stimmnummern) |

### ReviewTarget

Ein Notensatz der Gruppe, zu dem Stimmen hinzugefügt werden können.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Notensatzes (als `target_score_set_id` verwendbar) |
| `title` | Text | Titel des Stücks |
| `archive_number` | Text? | Archivnummer |

### ConfirmBody

Anfrage von `POST /g/{slug}/imports/{job_id}/confirm`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `title` | Text? | bei neuem Stück | Titel des neuen Stücks, sonst ignoriert. Standard leer |
| `composer` | Text? | nein | Komponist des neuen Stücks |
| `arranger` | Text? | nein | Arrangeur des neuen Stücks |
| `archive_number` | Text? | nein | Archivnummer eines neuen Notensatzes |
| `piece_id` | UUID? | nein | vorhandenes Stück für einen neuen Notensatz |
| `target_score_set_id` | UUID? | nein | vorhandener Notensatz der Gruppe, zu dem die Stimmen kommen. Hat Vorrang vor `piece_id` |
| `parts` | Liste von [PartBody](#partbody) | ja | die Stimmen, so wie sie nach der Prüfung aussehen |

### PartBody

Eine Stimme beim Bestätigen.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `instrument_id` | UUID? | ja, außer bei `discard` | Instrument der Stimme |
| `part` | Text? | nein | Stimmbezeichnung, höchstens 20 Zeichen, bei der Partitur ignoriert (neu, #282) |
| `tuning` | Text? | nein | Stimmung, höchstens 20 Zeichen, bei der Partitur ignoriert (neu, #282) |
| `pages` | Liste von Zahl | ja | Seiten des PDFs (ab 1) für diese Stimme, jede Seite höchstens in einer Stimme |
| `discard` | Wahrheitswert | nein | die Stimme weglassen, Standard `false` |
| `learn_synonym` | Text? | nein | Text (höchstens 60 Zeichen), der als Synonym des Instruments gemerkt wird |

### Confirmed

| Feld | Typ | Bedeutung |
|---|---|---|
| `score_set_id` | UUID | der Notensatz, der die Stimmen bekommen hat (neu oder vorhanden) |

---

## Adressbuch

### AddressOut

Ein Eintrag im Adressbuch der Gruppe, das sich Ausschuss und Buchhaltung teilen (#1435).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `name` | Text | Verein oder Name, erste Zeile der Anschrift |
| `contact_person` | Text? | Ansprechperson |
| `address` | Text? | Anschrift als Zeilen |
| `email` | Text? | E-Mail-Adresse |
| `salutation` | Text? | Anrede als ganze Zeile, etwa `Liebe Erika,` |
| `note` | Text? | nur für die Nutzer des Adressbuchs, nie gedruckt |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### AddressPage

Antwort von `GET /g/{slug}/addresses`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [AddressOut](#addressout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### AddressInput

Body von `POST /g/{slug}/addresses`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | ja | Verein oder Name, 1 bis 200 Zeichen |
| `contact_person` | Text? | nein | Ansprechperson, höchstens 200 Zeichen |
| `address` | Text? | nein | Straße, Postleitzahl und Ort als Zeilen, höchstens 6 Zeilen und 500 Zeichen |
| `email` | Text? | nein | höchstens 254 Zeichen |
| `salutation` | Text? | nein | Anrede als ganze Zeile, etwa `Liebe Erika,`, höchstens 200 Zeichen |
| `note` | Text? | nein | nur für die Nutzer des Adressbuchs, nie gedruckt, höchstens 50000 Zeichen |

### AddressPatch

Body von `PATCH /g/{slug}/addresses/{address_id}`. Alle Felder optional, nur gesendete ändern sich; `null` leert die Felder mit `?`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | 1 bis 200 Zeichen |
| `contact_person` | Text? | Ansprechperson, höchstens 200 Zeichen |
| `address` | Text? | Straße, Postleitzahl und Ort als Zeilen, höchstens 6 Zeilen und 500 Zeichen |
| `email` | Text? | höchstens 254 Zeichen |
| `salutation` | Text? | Anrede als ganze Zeile, etwa `Liebe Erika,`, höchstens 200 Zeichen |
| `note` | Text? | nur für die Nutzer des Adressbuchs, nie gedruckt, höchstens 50000 Zeichen |

## Kurzlinks und Etiketten

### LinkOut

Antwort von `GET /links/{code}`: wohin ein Kurzlink führt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `code` | Text | Der Code in gespeicherter Form, Großbuchstaben |
| `url` | Text | Vollständige Adresse des Kurzlinks, wie im QR-Code |
| `kind` | Text | Art des Objekts, `<modul>.<objekt>`, derzeit `noten.score_set` und `inventar.item` |
| `kind_label` | Text | Name der Art in der Sprache der Anfrage, z. B. `Notensatz` oder `Gegenstand` |
| `group` | Text | Kurzname (`slug`) der Gruppe des Objekts |
| `group_name` | Text | Name der Gruppe |
| `object_id` | UUID | Id des Objekts (bei `noten.score_set` die `score_set_id`, auch für den Offline-Abgleich) |
| `label` | Text | Name des Objekts (bei Notensätzen der Titel) |
| `number` | Text? | Archiv- oder Inventarnummer, `null` ohne |
| `web_path` | Text | Pfad der Seite in der Weboberfläche, z. B. `/g/musterhausen/scores/<id>` |
| `api_path` | Text | Pfad des Objekts in der API, z. B. `/api/v1/g/musterhausen/scores/<id>` |

### LayoutOut

Ein Etikettenformat, Element von `LayoutsOut.items`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | Wert für `layout`, z. B. `a4-3x8` |
| `label` | Text | Name in der Sprache der Anfrage |
| `label_width_mm` | Dezimalzahl als Text | Breite eines Etiketts in Millimetern, z. B. `70.0`, bisher eine Zahl (#1275) |
| `label_height_mm` | Dezimalzahl als Text | Höhe eines Etiketts in Millimetern, z. B. `42.3`, bisher eine Zahl (#1275) |
| `per_page` | Zahl | Etiketten je Seite, `start` liegt zwischen 1 und diesem Wert |
| `sheet` | Wahrheitswert | `true` für einen Bogen mit mehreren Etiketten, `false` für einen Etikettendrucker |

### LayoutsOut

Antwort von `GET /labels/layouts`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [LayoutOut](#layoutout) | Die Formate |
| `default` | Text | `key`, der ohne `layout` gilt |
| `max_labels` | Zahl | Höchstzahl Etiketten in einem PDF (1000) |

### LabelInput

Body von `POST /g/{slug}/scores/labels`. Alle Felder sind optional.

| Feld | Typ | Bedeutung |
|---|---|---|
| `layout` | Text | Schlüssel aus `GET /labels/layouts`, Standard `default` der Liste |
| `start` | Zahl 1 bis 100 | Position des ersten Etiketts auf dem Bogen (Rest eines angebrochenen Bogens), Standard 1; höchstens `per_page` des Formats |
| `score_set_ids` | Liste von UUID | Gewählte Notensätze, höchstens 1000. Sind sie angegeben, gelten die Filter nicht |
| `q` | Text? | Suchbegriff wie `q` der Notenliste, bis 200 Zeichen |
| `composer` | Text? | Nur dieser Komponist |
| `genre` | Text? | Nur dieses Genre |
| `status` | `complete`, `incomplete`, `missing`? | Nur Notensätze mit diesem Status |
| `loan` | `lent`, `overdue`? | Nur ausgeliehene bzw. überfällige |
| `archive_from` | Text? | Erste Archivnummer, einschließlich; gilt nur für die Filter, nicht für `score_set_ids` |
| `archive_to` | Text? | Letzte Archivnummer, einschließlich; gilt nur für die Filter |

---

## Inventar

### ShareLevel

Stufe einer Freigabe des Inventars an eine andere Gruppe, aufsteigend. Wirksam ist die Schnittmenge mit den eigenen Inventar-Berechtigungen des Mitglieds in der empfangenden Gruppe.

| Wert | Bedeutung |
|---|---|
| `read` | Ansehen (höchstens `inventar.lesen`) |
| `issue` | Ansehen und ausgeben (höchstens `inventar.lesen` und `inventar.ausgeben`) |
| `write` | Ansehen, ausgeben und bearbeiten (höchstens `inventar.lesen`, `inventar.ausgeben` und `inventar.schreiben`) |

### ShareOut

Eine Freigabe zwischen zwei Gruppen desselben Kontos. Antwort von `PUT /g/{slug}/inventory/shares`, Element von [SharesOut](#sharesout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Freigabe, für `DELETE /g/{slug}/inventory/shares/{share_id}` |
| `group_id` | UUID | Primäre Gruppe, der die Gegenstände gehören |
| `recipient_group_id` | UUID | Gruppe, die Zugriff bekommt |
| `category_id` | UUID? | Nur diese Kategorie der primären Gruppe, `null` für den ganzen Bestand |
| `level` | [ShareLevel](#sharelevel) | Stufe der Freigabe |

### SharesOut

Antwort von `GET /g/{slug}/inventory/shares`: die Freigaben einer Gruppe in beide Richtungen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `given` | Liste von [ShareOut](#shareout) | Freigaben, die diese Gruppe anderen Gruppen erteilt hat (`group_id` ist diese Gruppe) |
| `received` | Liste von [ShareOut](#shareout) | Wirksame Freigaben anderer Gruppen an diese Gruppe (`recipient_group_id` ist diese Gruppe). Freigaben einer Gruppe, die das Modul ausgeschaltet hat, fehlen |

### ShareInput

Body von `PUT /g/{slug}/inventory/shares`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `recipient_group_id` | UUID | ja | Eine andere Gruppe desselben Kontos |
| `level` | [ShareLevel](#sharelevel) | ja | Stufe der Freigabe |
| `category_id` | UUID? | nein | Eine Kategorie dieser Gruppe; ohne Angabe oder `null` der ganze Bestand |

### Condition

Zustand eines Objekts: eines Gegenstands und jeder Ausleihe bei Ausgabe und Rückgabe (Inventar und Noten, #492). „Ausgemustert“ gehört nicht dazu, ein ausgesonderter Gegenstand hat `retired_on`. Antworten enthalten immer den Wert (Schlüssel). Die Felder `condition` der Ausleihen (`LoanInput`, `ReturnInput`, `IssueInput`, `LoanManyLineInput`, `LoanBatchInput`, `BatchLineInput`) nehmen statt des Werts auch die deutsche Bedeutung an (Groß- und Kleinschreibung, Leerzeichen, `_`, `-` und `.` egal, Umlaute auch ausgeschrieben, zum Beispiel `Gut`, `sehr gut` oder `reparaturbeduerftig`); jeder andere Text antwortet mit `422`.

| Wert | Bedeutung |
|---|---|
| `new` | Neu |
| `very_good` | Sehr gut |
| `good` | Gut |
| `used` | Gebraucht |
| `needs_repair` | Reparaturbedürftig |
| `defective` | Defekt |

### ItemFieldOut

Ein Zusatzfeld eines Bereichs. Sein Wert steht in `details` eines Gegenstands unter `key`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | Schlüssel in `details`, zum Beispiel `tuning` |
| `label` | Text | Beschriftung in der Sprache der Anfrage, zum Beispiel `Stimmung` |
| `max_length` | Zahl | Höchste Länge des Werts in Zeichen |
| `listed` | Wahrheitswert | Das Feld hat je Kategorie eine geschlossene Werteliste (`CategoryOut.value_options`, bei `size` `size_options`). Ein anderer Wert ist nur erlaubt, wenn die Kategorie den Schlüssel in `free_fields` nennt. Neues optionales Feld |
| `default_options` | Liste von Text | Werte, mit denen eine neue Kategorie die Liste des Felds beginnt, wenn sie ohne `value_options` angelegt wird, zum Beispiel `["Herren", "Damen", "Unisex", "Kinder"]` für `cut` (#493). Leer ohne Vorgabe. Neues optionales Feld |

### AreaOut

Ein Bereich des Inventars mit seinen Zusatzfeldern. Die Bereiche sind fest.

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | `instrument`, `clothing` (bis #494 `uniform`), `office`, `technology`, `event` oder `other` |
| `label` | Text | Name in der Sprache der Anfrage, zum Beispiel `Instrumente` |
| `prefix` | Text | Präfix der Inventarnummern von Gegenständen ohne Kategorie |
| `fields` | Liste von [ItemFieldOut](#itemfieldout) | Zusatzfelder des Bereichs in der Reihenfolge des Formulars |

### CategoryOut

Eine Kategorie der Gruppe in einem Bereich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Kategorie |
| `area` | Text | Schlüssel des Bereichs, siehe `AreaOut.key` |
| `name` | Text | Name, im Bereich eindeutig (Groß- und Kleinschreibung zählen nicht) |
| `number_prefix` | Text | Präfix der Inventarnummern, zum Beispiel `BL` |
| `position` | Zahl | Reihenfolge im Bereich |
| `fields` | Liste von [ItemFieldOut](#itemfieldout) | Zusatzfelder des Bereichs der Kategorie |
| `check_interval_months` | Zahl? | Standard-Prüfintervall der Kategorie in Monaten (1 bis 120), einer der Werte aus `check_intervals`, `null` ohne |
| `check_kinds` | Liste von Text | Prüfarten der Kategorie in ihrer Reihenfolge, zum Beispiel `Elektroprüfung (DGUV V3)`, leer ohne. Geschlossene Liste für `ItemOut.check_kind` und `MaintenanceOut.check_kind`. Neues optionales Feld |
| `check_intervals` | Liste von Zahl | Prüfintervalle in Monaten (1 bis 120), aufsteigend, leer ohne. Geschlossene Liste für `ItemOut.check_interval_months`. Hat die Kategorie weder Prüfarten noch Prüfintervalle, werden ihre Gegenstände nicht geprüft (`ItemOut.checks_enabled` ist `false`). Neues optionales Feld |
| `size_options` | Liste von Text | Größen der Kategorie in ihrer Reihenfolge, leer ohne. Geschlossene Liste: Eine andere Größe lehnt der Server bei Gegenständen mit `422` ab, außer `size` steht in `free_fields` |
| `free_fields` | Liste von Text | Schlüssel der Felder mit Werteliste (`size`, `colour`, `cut`, `unit`; `unit` heißt „Andere Einheiten erlauben“, #527), bei denen ein Wert außerhalb der Liste erlaubt ist, leer ohne. Neues optionales Feld |
| `value_options` | Objekt | Feldschlüssel (zum Beispiel `colour`) auf Liste von Texten: Werte, die die Kategorie für dieses Feld erlaubt (geschlossene Liste: Eine andere Farbe lehnt der Server bei Gegenständen mit `422` ab, außer `colour` steht in `free_fields`; ebenso der Schnitt unter `cut`, #493). Unter `unit` stehen die Einheiten außer „Stück“, das immer erlaubt ist (#527). Leer ohne. Die Größen stehen weiter in `size_options`. Neues optionales Feld |

### CategoriesOut

Antwort von `GET /g/{slug}/inventory/categories`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `areas` | Liste von [AreaOut](#areaout) | Alle Bereiche mit Zusatzfeldern |
| `categories` | Liste von [CategoryOut](#categoryout) | Kategorien der Gruppe nach Bereich und `position` |

### CategoryInput

Body von `POST /g/{slug}/inventory/categories`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `area` | Text | ja | Schlüssel des Bereichs, unbekannt gibt `422` |
| `name` | Text | ja | Name, höchstens 100 Zeichen, im Bereich eindeutig (sonst `409`) |
| `number_prefix` | Text? | nein | Präfix der Inventarnummern, höchstens 10 Zeichen: Großbuchstabe, dann Großbuchstaben oder Ziffern. Leer oder `null` nimmt das Präfix des Bereichs |
| `check_interval_months` | Zahl? | nein | Standard-Prüfintervall in Monaten, 1 bis 120, `null` ohne. Fehlt `check_intervals`, kommt der Wert in die Liste (Clients vor #488); sonst muss er in `check_intervals` stehen, sonst `422` |
| `check_kinds` | Liste von Text | nein | Standard `[]`. Prüfarten, höchstens 60 mit je höchstens 100 Zeichen, doppelte (Groß- und Kleinschreibung zählen nicht) fallen weg |
| `check_intervals` | Liste von Zahl | nein | Standard `[]`. Prüfintervalle in Monaten, höchstens 60, je 1 bis 120 (sonst `422`), doppelte fallen weg |
| `size_options` | Liste von Text | nein | Größen in ihrer Reihenfolge, höchstens 60 Einträge mit je höchstens 20 Zeichen. Doppelte (Groß- und Kleinschreibung zählen nicht) fallen weg, die Reihenfolge bleibt. Nur in Bereichen mit Größen, sonst `422` |
| `free_fields` | Liste von Text | nein | Standard `[]` (alle Listen geschlossen). Schlüssel von Feldern mit Werteliste, die Werte außerhalb der Liste erlauben, höchstens 10. Ein Schlüssel, den der Bereich nicht als Feld mit Werteliste kennt (zum Beispiel `size` in einem Bereich ohne Größen), gibt `422` |
| `value_options` | Objekt | nein | Feldschlüssel auf Liste von Texten, höchstens 60 Werte je Feld. Weggelassen beginnt die Kategorie mit `ItemFieldOut.default_options` (bei Bekleidung die Schnitte, #493), gesendet gelten nur diese Listen. Ein Schlüssel, den der Bereich nicht als Feld mit Werteliste kennt, ein zu langer Wert oder zu viele Werte geben `422`. `unit` ist in jedem Bereich erlaubt, ein gesendetes „Stück“ wird verworfen (#527) |

### CategoryPatch

Body von `PATCH /g/{slug}/inventory/categories/{category_id}`. Alle Felder sind optional. Ein fehlendes Feld behält den Wert. `null` löscht nur `check_interval_months`, bei allen anderen Feldern ist es `422`: `name` und `number_prefix` lassen sich nicht leeren, eine Liste leert `[]`, `value_options` leert `{}`. Bestehende Inventarnummern ändern sich nicht, Gegenstände behalten Prüfart und Prüfintervall, auch wenn sie nicht mehr in der Liste stehen.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | nein | Neuer Name, höchstens 100 Zeichen, im Bereich eindeutig (sonst `409`) |
| `number_prefix` | Text | nein | Neues Präfix, Regeln wie bei [CategoryInput](#categoryinput) |
| `check_interval_months` | Zahl? | nein | Standard-Prüfintervall in Monaten, 1 bis 120. Fehlt das Feld, bleibt es, `null` löscht es. Ohne `check_intervals` im Body kommt ein neuer Wert in die Liste, sonst muss er darin stehen (`422`). Fällt das bisherige Standardintervall mit einem neuen `check_intervals` aus der Liste und fehlt `check_interval_months`, wird es geleert |
| `check_kinds` | Liste von Text | nein | Wie bei [CategoryInput](#categoryinput), ersetzt die Liste. Fehlt das Feld, bleibt sie, `[]` leert sie |
| `check_intervals` | Liste von Zahl | nein | Wie bei [CategoryInput](#categoryinput), ersetzt die Liste. Fehlt das Feld, bleibt sie, `[]` leert sie |
| `size_options` | Liste von Text | nein | Wie bei [CategoryInput](#categoryinput). Fehlt das Feld, bleibt es, `[]` leert die Liste. Gegenstände behalten ihre Größen |
| `free_fields` | Liste von Text | nein | Wie bei [CategoryInput](#categoryinput). Ersetzt die gespeicherten Schlüssel. Fehlt das Feld, bleibt es, `[]` leert die Liste (alle Listen geschlossen) |
| `value_options` | Objekt | nein | Wie bei [CategoryInput](#categoryinput). Fehlt das Feld, bleibt es, `{}` leert alle Listen außer der Größe (`size_options`) und den Einheiten. Gesendet ersetzt es die Listen, die Einheiten nur, wenn der Schlüssel `unit` dabei ist (#527) |

### SizesOut

Antwort von `GET /g/{slug}/inventory/sizes`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `area` | Text | Schlüssel des Bereichs, siehe `AreaOut.key` |
| `groups` | Liste von [SizeGroupOut](#sizegroupout) | Je Kategorie, nach Kategoriename, Gegenstände ohne Kategorie zuletzt |

### SizeGroupOut

Bestand einer Kategorie je Bezeichnung und Größe.

| Feld | Typ | Bedeutung |
|---|---|---|
| `category_id` | UUID? | Id der Kategorie, `null` für Gegenstände ohne Kategorie |
| `category_name` | Text? | Name der Kategorie |
| `shared` | Wahrheitswert | Die Kategorie gehört einer Gruppe, die ihre Gegenstände freigibt |
| `rows` | Liste von [SizeRowOut](#sizerowout) | Nach Bezeichnung, dann Größen in der Reihenfolge der Kategorie (`size_options`), andere danach |

### SizeRowOut

Bestand eines Teils (Gegenstände mit gleicher Bezeichnung) in einer Größe.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Bezeichnung der Gegenstände, zum Beispiel `Uniformjacke` |
| `size` | Text? | Die Größe, `null` für Gegenstände ohne |
| `total` | Zahl | Stücke in Benutzung, ein Bestand zählt mit seiner Menge |
| `free` | Zahl? | Verfügbare Stücke: weder ausgegeben noch in Reparatur, nicht nur lesend freigegeben; ein Bestand mit seiner Menge. `null` ohne `inventar.ausgeben` |
| `issued` | Zahl? | Stücke mit offener Ausgabe, egal welche Gruppe ausgegeben hat. `null` ohne `inventar.ausgeben` |
| `in_repair` | Zahl? | Stücke mit offener Reparatur. `null` ohne `inventar.ausgeben` und ohne `inventar.schreiben` |

### ItemPurchaseOut

Kaufdaten eines Gegenstands, nur für Mitglieder, die ihn ändern dürfen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `purchase_date` | Datum? | Kaufdatum |
| `purchase_shop` | Text? | Shop oder Händler |
| `invoice_number` | Text? | Rechnungsnummer |
| `purchase_cost` | Dezimalzahl als Text? | Preis in Euro mit zwei Nachkommastellen |
| `receipt_filename` | Text? | Name des Belegs, `null` ohne Beleg. Der Beleg ist das Dokument, das als Rechnung des Kaufs markiert ist (`AttachmentOut.purchase_receipt`) |
| `receipt_content_type` | Text? | Medientyp des Belegs |
| `receipt_size_bytes` | Zahl? | Größe des Belegs in Bytes |
| `receipt_attachment_id` | UUID? | Id des Belegs unter `attachments`, seine Datei unter `file_path`. `null` ohne Beleg. Neues optionales Feld |

### ItemPurchaseInput

Kaufdaten in `ItemInput` und `ItemPatch`. Ersetzt alle vier Felder, ein weggelassenes Feld wird geleert, der Beleg bleibt. Ein Kaufdatum in der Zukunft gibt `422`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `purchase_date` | Datum? | nein | Kaufdatum |
| `purchase_shop` | Text? | nein | Shop aus der Shop-Liste der Gruppe (`GET /g/{slug}/shops`), höchstens 200 Zeichen. Ein anderer Wert gibt `422`, außer das Objekt hatte ihn schon (#490) |
| `invoice_number` | Text? | nein | Rechnungsnummer, höchstens 200 Zeichen |
| `purchase_cost` | Dezimalzahl als Text? | nein | Preis in Euro, 0 bis 99999999,99, höchstens zwei Nachkommastellen |

### ItemOut

Ein Gegenstand, so wie die Gruppe des Mitglieds ihn sieht, eigen oder freigegeben.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Gegenstands |
| `area` | Text | Schlüssel des Bereichs, siehe `AreaOut.key` |
| `number` | Text | Inventarnummer, in der primären Gruppe eindeutig (Groß- und Kleinschreibung zählen nicht), höchstens 32 Zeichen |
| `name` | Text | Bezeichnung |
| `category_id` | UUID? | Kategorie, `null` ohne. Bei einem freigegebenen Gegenstand eine Kategorie der primären Gruppe |
| `category_name` | Text? | Name der Kategorie |
| `manufacturer` | Text? | Hersteller |
| `model` | Text? | Modell |
| `serial_number` | Text? | Seriennummer |
| `quantity` | Zahl | Menge, 0 bei einem leeren Bestand (alle Einheiten als verloren ausgebucht, #483), sonst mindestens 1 |
| `unit` | Text | Einheit der Menge, Standard `Stück` |
| `condition` | [Condition](#condition)? | Zustand, `null` wenn unbekannt |
| `location` | Text? | Standort |
| `last_checked_on` | Datum? | Letzte Prüfung, von Hand eingetragen oder durch eine abgeschlossene Wartung oder Prüfung gesetzt |
| `check_interval_months` | Zahl? | Prüfintervall des Gegenstands in Monaten, `null` ohne (dann gilt das Standardintervall der Kategorie) |
| `check_kind` | Text? | Prüfart, eine der `check_kinds` der Kategorie, `null` ohne. Neues optionales Feld |
| `checks_enabled` | Wahrheitswert | `true`, wenn die Kategorie Prüfarten oder Prüfintervalle hat und der Gegenstand damit geprüft wird. Ohne Kategorie oder bei `false` sind `next_check_on` immer `null` und `never_checked` immer `false`. Neues optionales Feld |
| `next_check_on` | Datum? | nächste Prüfung (vereinbarter Termin oder `last_checked_on` plus Intervall), `null` ohne Termin oder Intervall und wenn `checks_enabled` `false` ist |
| `never_checked` | Wahrheitswert | `true`, wenn der Gegenstand (oder seine Kategorie) ein Prüfintervall hat, aber noch keine Prüfung (`last_checked_on` leer, kein vereinbarter Termin); immer `false`, wenn `checks_enabled` `false` ist |
| `in_repair` | Wahrheitswert | `true` bei einer offenen oder laufenden Reparatur, auch bei freigegebenen Gegenständen |
| `replacement_value` | Dezimalzahl als Text? | Wiederbeschaffungswert in Euro mit zwei Nachkommastellen |
| `details` | Objekt | Zusatzfelder des Bereichs, Schlüssel aus `AreaOut.fields[].key`, Werte Text |
| `instrument_id` | UUID? | Verweis auf ein Instrument der Instrumentenliste, nur im Bereich `instrument` |
| `note` | Text? | Bemerkung |
| `retired_on` | Datum? | Tag des Aussonderns, `null` solange in Benutzung |
| `retired_reason` | Text? | Grund des Aussonderns |
| `group_id` | UUID | Primäre Gruppe, der der Gegenstand gehört |
| `shared` | Wahrheitswert | `true`, wenn eine andere Gruppe den Gegenstand freigibt |
| `owner_name` | Text? | Name der primären Gruppe, nur bei `shared` |
| `share_level` | [ShareLevel](#sharelevel)? | Stufe der Freigabe, `null` bei eigenen Gegenständen |
| `permissions` | Liste von Text | Inventar-Berechtigungen des Mitglieds an genau diesem Gegenstand, bei freigegebenen die Schnittmenge mit der Stufe, sortiert |
| `purchase` | [ItemPurchaseOut](#itempurchaseout)? | Kaufdaten, nur mit `inventar.schreiben` in `permissions`, sonst `null` |
| `issued` | Wahrheitswert | `true`, wenn der Gegenstand ausgegeben ist, auch wenn eine andere Gruppe ausgegeben hat; bei einem Bestand, wenn mindestens eine Einheit draußen ist |
| `issued_until` | Datum? | geplante Rückgabe der offenen Ausgabe, `null` ohne Ausgabe oder ohne Termin; bei einem Bestand der früheste Termin |
| `issued_quantity` | Zahl | ausgegebene Einheiten über alle Gruppen, bei einem Einzelstück 0 oder 1. Neues Feld |
| `free_quantity` | Zahl | noch freie Einheiten: `quantity` minus `issued_quantity`, nie unter 0. Neues Feld |
| `loan` | [LoanOut](#loanout)? | offene Ausgabe eines Einzelstücks, nur mit `inventar.ausgeben` in `permissions` und nur, wenn die Gruppe des Mitglieds ausgegeben hat, sonst `null`; bei Beständen immer `null`, dort steht `loans` |
| `loans` | Liste von [LoanOut](#loanout) | alle offenen Ausgaben, die die Gruppe des Mitglieds von diesem Gegenstand gemacht hat (bei Beständen mehrere), nur mit `inventar.ausgeben` in `permissions`, sonst leer. Neues Feld |
| `parent_id` | UUID? | Hauptgegenstand des Satzes, zu dem dieser Gegenstand als Teil gehört, `null` ohne Satz und wenn die Gruppe den Hauptgegenstand nicht sieht (Freigabe nur für das Teil). Neues optionales Feld |
| `part_ids` | Liste von UUID | Teile des Satzes, dessen Hauptgegenstand dieser ist, soweit die Gruppe sie sieht, nach Inventarnummer; leer ohne Teile. Neues optionales Feld |
| `short_code` | Text? | Code des Kurzlinks (QR-Code), die Adresse folgt aus `short_link_url` von `GET /server`. Nur eigene Gegenstände haben ihn: der Abruf des einzelnen Gegenstands legt ihn an, andere Antworten zeigen ihn, sobald er existiert; sonst und bei freigegebenen `null`. Neues optionales Feld |
| `attachments` | Liste von [AttachmentOut](#attachmentout) | Fotos für jeden, der den Gegenstand sieht, Dokumente nur mit `inventar.schreiben` in `permissions`; Fotos zuerst, dann nach `position`. Leer ohne Anhänge. Neues optionales Feld |
| `created_at` | Zeitpunkt | Angelegt |
| `updated_at` | Zeitpunkt | Zuletzt geändert |

### AttachmentKind

Art eines Anhangs. Sie bestimmt, wer ihn sieht.

| Wert | Bedeutung |
|---|---|
| `photo` | Foto (JPEG, PNG, WebP, HEIC), sichtbar für jeden, der den Gegenstand sieht, auch bei einer Freigabe |
| `document` | Dokument (PDF oder Bild): Anleitung, Rechnung, Prüfbericht, nur sichtbar mit `inventar.schreiben` am Gegenstand |

### AttachmentOut

Ein Foto oder Dokument eines Gegenstands. Antwort der Anhang-Routen und Element von `ItemOut.attachments`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Anhangs |
| `kind` | Text | `photo` (Foto) oder `document` (Dokument, PDF oder Bild) |
| `title` | Text? | Titel, `null` ohne |
| `filename` | Text | Name beim Herunterladen |
| `content_type` | Text | Medientyp der gespeicherten Datei: `image/jpeg`, `image/png`, `image/webp` oder `application/pdf` |
| `size_bytes` | Zahl | Größe der gespeicherten Datei in Bytes |
| `sha256` | Text | Prüfsumme der gespeicherten Datei, hexadezimal. Gleiche Datei, gleicher Wert |
| `position` | Zahl | Reihenfolge unter den Anhängen derselben Art |
| `is_cover` | Wahrheitswert | Das Titelbild für Listen, höchstens eines je Gegenstand, immer ein Foto |
| `purchase_receipt` | Wahrheitswert | Das Dokument ist die Rechnung des Kaufs, höchstens eines je Gegenstand |
| `maintenance_id` | UUID? | Wartungseintrag, zu dem der Anhang gehört. Bei einem freigegebenen Gegenstand immer `null` |
| `file_path` | Text | Pfad der Datei (`…/attachments/{id}/file`), antwortet auf `Range` |
| `preview_path` | Text? | Pfad der JPEG-Vorschau, `null` ohne Vorschau |
| `created_at` | Zeitpunkt | Hochgeladen |
| `updated_at` | Zeitpunkt | Zuletzt geändert |

### AttachmentPatch

Body von `PATCH …/inventory/items/{item_id}/attachments/{attachment_id}`. Fehlende Felder bleiben unverändert.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `title` | Text? | nein | Titel, höchstens 200 Zeichen, leer oder `null` entfernt ihn |
| `position` | Zahl | nein | Reihenfolge, 0 bis 10000 |
| `is_cover` | Wahrheitswert | nein | `true` macht das Foto zum Titelbild, das bisherige verliert es. Nur für Fotos |
| `purchase_receipt` | Wahrheitswert | nein | `true` markiert das Dokument als Rechnung des Kaufs, `false` hebt auf. `true` nur für Dokumente |
| `maintenance_id` | UUID? | nein | Wartungseintrag desselben Gegenstands, `null` löst die Verknüpfung. Nur die primäre Gruppe darf sie setzen |

### InventorySyncOut

Antwort von `GET /g/{slug}/inventory/sync`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `cursor` | Text | Undurchsichtiger Cursor für den nächsten Aufruf als `since`. Die App speichert ihn erst, wenn sie die Seite übernommen hat |
| `has_more` | Bool | Es folgt sofort eine weitere Seite |
| `full` | Bool | Die Antwort gehört zu einem vollständigen Abgleich (ohne `since` begonnen). Nach dessen letzter Seite (`has_more` falsch) löscht die App alle Gegenstände und Kategorien, die der Vollabgleich nicht genannt hat |
| `items` | Liste von [ItemOut](#itemout) | Neue oder geänderte Gegenstände, eigene und freigegebene, auch ausgesonderte, in der Form der Gegenstandsliste |
| `categories` | Liste von [CategoryOut](#categoryout) | Neue oder geänderte Kategorien, nur die eigenen der Gruppe |
| `deleted` | Liste von [DeletedOut](#deletedout) | Einträge, die für die Gruppe weg sind |

### ItemPage

Eine Seite der Gegenstandsliste, Antwort von `GET /g/{slug}/inventory/items`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [ItemOut](#itemout) | Gegenstände der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### ItemInput

Body von `POST /g/{slug}/inventory/items`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `area` | Text | ja | Schlüssel des Bereichs, unbekannt gibt `422`. Lässt sich später nicht ändern |
| `name` | Text | ja | Bezeichnung, höchstens 200 Zeichen |
| `number` | Text? | nein | Inventarnummer, höchstens 32 Zeichen. Leer oder weggelassen vergibt der Server die nächste Nummer nach dem Präfix der Kategorie. Vergeben gibt `409` |
| `category_id` | UUID? | nein | Kategorie derselben Gruppe im selben Bereich |
| `manufacturer` | Text? | nein | Hersteller aus der Liste seines Bereichs (`GET …/inventory/value-lists`), höchstens 200 Zeichen. Ein anderer Wert gibt `422` (#490) |
| `model` | Text? | nein | Modell aus der Liste seines Herstellers, braucht einen Hersteller, höchstens 200 Zeichen. Ein anderer Wert gibt `422` (#490) |
| `serial_number` | Text? | nein | Höchstens 100 Zeichen |
| `quantity` | Zahl | nein | 0 bis 1000000, Standard 1; 0 ist ein leerer Bestand (#483) |
| `unit` | Text? | nein | Höchstens 20 Zeichen, leer gibt `Stück`. Sonst ein Wert aus `value_options.unit` der Kategorie (gespeichert in deren Schreibweise), außer `unit` steht in `free_fields`; ohne Kategorie nur `Stück`, sonst `422` (#527) |
| `condition` | [Condition](#condition)? | nein | Zustand |
| `location` | Text? | nein | Standort aus der Liste der Gruppe, höchstens 200 Zeichen. Ein anderer Wert gibt `422` (#490) |
| `last_checked_on` | Datum? | nein | Letzte Prüfung, nicht in der Zukunft |
| `check_interval_months` | Zahl? | nein | Prüfintervall in Monaten, eines der `check_intervals` der Kategorie, sonst `422`; leer gilt das Standardintervall der Kategorie |
| `check_kind` | Text? | nein | Prüfart, höchstens 100 Zeichen, eine der `check_kinds` der Kategorie (Schreibweise der Liste), sonst `422` |
| `replacement_value` | Dezimalzahl als Text? | nein | Euro, 0 bis 99999999,99, höchstens zwei Nachkommastellen |
| `details` | Objekt | nein | Zusatzfelder des Bereichs (Schlüssel aus `AreaOut.fields`, Wert Text oder `null`), Standard `{}`. Ein unbekannter Schlüssel gibt `422` |
| `instrument_id` | UUID? | nein | Instrument der Instrumentenliste, nur im Bereich `instrument` |
| `note` | Text? | nein | Bemerkung, höchstens 5000 Zeichen |
| `purchase` | [ItemPurchaseInput](#itempurchaseinput)? | nein | Kaufdaten |
| `parent_id` | UUID? | nein | Hauptgegenstand eines Satzes der Gruppe: der neue Gegenstand wird gleich als Teil in den Satz gelegt, mit den Regeln von `ItemPatch.parent_id`. Lehnt der Satz ab, gibt es `422` und es entsteht nichts (#631). Neues optionales Feld |

### PartsInput

Body von `POST /g/{slug}/inventory/items/{item_id}/parts` (neu, #631).

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `item_ids` | Liste von UUID | ja | Ids der Gegenstände, die Teile des Satzes werden, 1 bis 100, eine doppelte Id zählt einmal. Alles oder nichts: lehnt der Satz eine Id ab, antwortet `422` mit `detail.problems` und nichts ändert sich. Je abgelehnter Id steht in `problems` ein Eintrag `{item_id, label, error}` (`label` ist die Inventarnummer, bei unbekannter oder fremder Id leer). Eine leere Liste oder mehr als 100 Ids gibt `422` als Schema-Fehler |

### ItemPatch

Body von `PATCH /g/{slug}/inventory/items/{item_id}`. Alle Felder sind optional. Ein fehlendes Feld bleibt unverändert, `null` leert das Feld. Ausnahmen: `name`, `number`, `quantity` und `unit` lassen sich nicht leeren (`null` gibt `422`), `details` leert `{}`. Ein `area` gibt es nicht, der Bereich ändert sich nie. Längen und Wertebereiche wie bei [ItemInput](#iteminput).

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | nein | Bezeichnung, höchstens 200 Zeichen |
| `number` | Text | nein | Inventarnummer, höchstens 32 Zeichen, vergeben gibt `409` |
| `category_id` | UUID? | nein | Neue Kategorie, `null` entfernt sie. Bei einem freigegebenen Gegenstand nur, wenn die Freigabe ihn weiter abdeckt, sonst `422` |
| `manufacturer` | Text? | nein | Hersteller, aus der Liste des Bereichs; ein anderer Wert gibt `422`, außer der Gegenstand hatte ihn schon (#490) |
| `model` | Text? | nein | Modell, aus der Liste des Herstellers; ein anderer Wert gibt `422`, außer der Gegenstand hatte Hersteller und Modell schon (#490) |
| `serial_number` | Text? | nein | Seriennummer |
| `quantity` | Zahl | nein | Menge, 0 bis 1000000 (0 ist ein leerer Bestand, #483) |
| `unit` | Text | nein | Einheit, Regeln wie bei [ItemInput](#iteminput); die bisherige Einheit des Gegenstands bleibt erlaubt (#527) |
| `condition` | [Condition](#condition)? | nein | Zustand |
| `location` | Text? | nein | Standort, aus der Liste der Gruppe; ein anderer Wert gibt `422`, außer der Gegenstand hatte ihn schon (#490) |
| `last_checked_on` | Datum? | nein | Letzte Prüfung, nicht in der Zukunft |
| `check_interval_months` | Zahl? | nein | Prüfintervall in Monaten, eines der `check_intervals` der Kategorie, `null` löscht es. Ein unverändert gesendeter Wert, der nicht mehr in der Liste steht, bleibt; ein anderer gibt `422` |
| `check_kind` | Text? | nein | Prüfart aus den `check_kinds` der Kategorie, `null` löscht sie. Ein unverändert gesendeter Wert außerhalb der Liste bleibt, ein anderer gibt `422` |
| `replacement_value` | Dezimalzahl als Text? | nein | Wiederbeschaffungswert in Euro |
| `details` | Objekt | nein | Ersetzt **alle** Zusatzfelder, nicht gesendete werden geleert, `{}` leert alle, kein `null` |
| `instrument_id` | UUID? | nein | Instrument, nur im Bereich `instrument` |
| `note` | Text? | nein | Bemerkung |
| `purchase` | [ItemPurchaseInput](#itempurchaseinput)? | nein | Ersetzt **alle vier** Kaufdatenfelder. Fehlt es oder ist es `null`, bleiben die Kaufdaten unverändert, der Beleg bleibt immer |
| `parent_id` | UUID? | nein | Hauptgegenstand eines Satzes, setzt den Gegenstand als Teil hinein, `null` nimmt ihn heraus. Nur die primäre Gruppe (sonst `403`), Regeln und Fehler beim Endpunkt `PATCH /g/{slug}/inventory/items/{item_id}`. Neues optionales Feld |

### RetireInput

Body von `POST /g/{slug}/inventory/items/{item_id}/retire`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `retired_on` | Datum? | nein | Tag des Aussonderns, nicht in der Zukunft (sonst `422`), ohne Angabe heute |
| `reason` | Text? | nein | Grund, höchstens 200 Zeichen, zum Beispiel `verkauft` |

### MaintenanceKind

Art eines Wartungseintrags.

| Wert | Bedeutung |
|---|---|
| `maintenance` | Wartung |
| `repair` | Reparatur |
| `inspection` | Prüfung |

### MaintenanceStatus

Stand eines Wartungseintrags.

| Wert | Bedeutung |
|---|---|
| `open` | offen (bei einer Reparatur: Gegenstand `in_repair`) |
| `in_progress` | in Arbeit (bei einer Reparatur: Gegenstand `in_repair`) |
| `done` | abgeschlossen, `done_on` ist gesetzt |
| `deferred` | zurückgestellt |

### MaintenanceOut

Ein Wartungs-, Reparatur- oder Prüfeintrag eines Gegenstands.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Eintrags |
| `item_id` | UUID | Gegenstand |
| `kind` | [MaintenanceKind](#maintenancekind) | Art |
| `check_kind` | Text? | Prüfart einer Prüfung (`inspection`), eine der `check_kinds` der Kategorie des Gegenstands, sonst `null`. Neues optionales Feld |
| `status` | [MaintenanceStatus](#maintenancestatus) | Stand |
| `description` | Text | Schaden oder Arbeit |
| `reported_on` | Datum | Tag der Meldung |
| `done_on` | Datum? | Tag der Erledigung, nur bei `done` |
| `result` | Text? | Ergebnis |
| `provider` | Text? | Firma oder Person, die die Arbeit gemacht hat |
| `invoice_number` | Text? | Rechnungsnummer |
| `cost` | Dezimalzahl als Text? | Kosten in Euro mit zwei Nachkommastellen |
| `next_due_on` | Datum? | vereinbarter Termin der nächsten Prüfung, geht dem Intervall vor, solange der Eintrag der jüngste abgeschlossene ist |
| `note` | Text? | Bemerkung |
| `report` | [ReportKind](#reportkind)? | gesetzt, wenn ein Mitglied den Eintrag unter „Meine Ausrüstung“ gemeldet hat, sonst `null` |
| `reported_by` | Text? | Name des meldenden Mitglieds, `null` ohne Meldung, wenn das Mitglied die Gruppe verlassen hat oder einer anderen Gruppe angehört |
| `reported_by_group` | Text? | Name der Gruppe, die den Gegenstand ausgegeben hat, wenn das meldende Mitglied zu einer Partnergruppe gehört (Name dann nicht sichtbar), sonst `null` |
| `report_text` | Text? | Text der Meldung, wie das Mitglied ihn geschickt hat, unveränderlich; `null` ohne Meldung. Das Mitglied sieht nur diesen Text, nie `description` |
| `created_at` | Zeitpunkt | Angelegt |
| `updated_at` | Zeitpunkt | Zuletzt geändert |

### MaintenanceRecordPage

Antwort von `GET /g/{slug}/inventory/items/{item_id}/maintenance`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [MaintenanceOut](#maintenanceout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### ReportKind

Was ein Mitglied zu einem an es ausgegebenen Gegenstand meldet.

| Wert | Bedeutung |
|---|---|
| `damage` | Schaden |
| `loss` | Verlust |

### MaintenanceInput

Body von `POST /g/{slug}/inventory/items/{item_id}/maintenance`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `kind` | [MaintenanceKind](#maintenancekind) | ja | Art |
| `status` | [MaintenanceStatus](#maintenancestatus) | nein | Stand, Standard `open` |
| `description` | Text | ja | Schaden oder Arbeit, 1 bis 500 Zeichen |
| `reported_on` | Datum? | nein | Tag der Meldung, ohne Angabe heute, nicht in der Zukunft |
| `done_on` | Datum? | nein | Pflicht bei `done`, sonst leer, nicht vor `reported_on` |
| `result` | Text? | nein | Höchstens 5000 Zeichen |
| `provider` | Text? | nein | Höchstens 200 Zeichen |
| `invoice_number` | Text? | nein | Höchstens 200 Zeichen |
| `cost` | Dezimalzahl als Text? | nein | Euro, 0 bis 99999999,99, höchstens zwei Nachkommastellen |
| `next_due_on` | Datum? | nein | Vereinbarter Termin der nächsten Prüfung |
| `note` | Text? | nein | Höchstens 5000 Zeichen |
| `check_kind` | Text? | nein | Prüfart, höchstens 100 Zeichen, nur bei `inspection` (bei anderen Arten verworfen): eine der `check_kinds` der Kategorie des Gegenstands, sonst `422` |

### MaintenancePatch

Body von `PATCH /g/{slug}/inventory/maintenance/{maintenance_id}`. Alle Felder optional, Längen und Bereiche wie bei [MaintenanceInput](#maintenanceinput). Ein fehlendes Feld bleibt, `null` leert ein optionales Feld. `kind`, `status`, `description` und `reported_on` lassen sich nicht leeren (`422`). Geprüft wird der Stand nach der Änderung.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `kind` | [MaintenanceKind](#maintenancekind) | nein | Art |
| `status` | [MaintenanceStatus](#maintenancestatus) | nein | Stand |
| `description` | Text | nein | Schaden oder Arbeit |
| `reported_on` | Datum | nein | Tag der Meldung |
| `done_on` | Datum? | nein | Tag der Erledigung |
| `result` | Text? | nein | Ergebnis |
| `provider` | Text? | nein | Firma oder Person |
| `invoice_number` | Text? | nein | Rechnungsnummer |
| `cost` | Dezimalzahl als Text? | nein | Kosten in Euro |
| `next_due_on` | Datum? | nein | Vereinbarter Termin der nächsten Prüfung |
| `note` | Text? | nein | Bemerkung |
| `check_kind` | Text? | nein | Prüfart, Regeln wie bei [MaintenanceInput](#maintenanceinput); ein unverändert gesendeter Wert außerhalb der Liste bleibt |

### DueItemOut

Ein Eintrag der Liste „Fällig“.

| Feld | Typ | Bedeutung |
|---|---|---|
| `urgency` | Text? | `overdue` (überfällig), `due` (in 30 Tagen fällig oder nie geprüft) oder `null`, wenn der Gegenstand nur in Reparatur ist |
| `item` | [ItemOut](#itemout) | der Gegenstand |

### DueListOut

Antwort von `GET /g/{slug}/inventory/maintenance`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [DueItemOut](#dueitemout) | überfällige, fällige, dann nur in Reparatur befindliche eigene Gegenstände |

### InventoryImportResult

Antwort von `POST /g/{slug}/inventory/import/analyze` und `…/apply`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `sheets` | [`SheetOut`](#sheetout)[] | Blätter mit der verwendeten Zuordnung |
| `items` | [`ItemRowOut`](#itemrowout)[] | je Gegenstand, was geschieht |
| `loans` | [`LoanRowOut`](#loanrowout)[] | je Zeile des Ausleihblatts (Rolle `loans`) |
| `maintenance` | [`MaintenanceRowOut`](#maintenancerowout)[] | je Zeile des Wartungsblatts (Rolle `maintenance`) |
| `new_categories` | [`NewCategoryOut`](#newcategoryout)[] | Kategorien, die angelegt werden |
| `new_locations` | Text[] | Standorte, die der Liste der Standorte hinzukommen |
| `new_manufacturers` | Text[] | Hersteller, die der Liste ihres Bereichs hinzukommen, als `Instrumente: Yamaha`. Neues Feld (#490) |
| `new_models` | Text[] | Modelle, die der Liste ihres Herstellers hinzukommen, als `Instrumente · Yamaha: YTR-2330`. Neues Feld (#490) |
| `new_shops` | Text[] | Shops, die der Shop-Liste hinzukommen. Neues Feld (#490) |
| `new_values` | [`NewValueOut`](#newvalueout)[] | Größen, Farben und Schnitte, die der Import der Liste ihrer Kategorie hinzufügt. Der Import lehnt sie nie ab. Neues optionales Feld |
| `importable` | Zahl | neue und zu aktualisierende Gegenstände plus Ausleihen und Wartungseinträge unveränderter Gegenstände |
| `errors` | Zahl | Gegenstände, Ausleih- und Wartungszeilen mit Fehler |
| `outcome` | [`ImportOutcomeOut`](#importoutcomeout)? | geschriebene Mengen, `null` bei `analyze` |

### SheetOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Blattname (bei CSV der Dateiname) |
| `role` | Text | `items`, `area:<key>` (`instrument`, `clothing`, `office`, `technology`, `event`, `other`), `loans`, `maintenance` (Wartung und Reparaturen) oder `skip` |
| `headers` | Text[] | Überschriften der ersten Zeile |
| `columns` | Objekt | Spaltenindex (als Text, ab 0) auf Feldschlüssel, nicht zugeordnete Spalten fehlen |
| `rows` | Zahl | Zeilen ohne Überschrift |
| `note` | Text? | Grund, warum das Blatt übersprungen wird |

Feldschlüssel der Gegenstandsblätter: `number`, `area`, `category`, `name`, `manufacturer`, `model`, `serial_number`, `quantity`, `unit`, `condition`, `location`, `last_checked_on`, `replacement_value`, `purchase_date`, `purchase_cost`, `purchase_shop`, `invoice_number`, `assigned_to`, `issued_on`, `due_on`, `note` und die Zusatzfelder der Bereiche als `details.<key>` (`tuning`, `size`, `colour`, `cut`, `kind`). Ausleihblatt: `number`, `recipient`, `issued_on`, `due_on`, `returned_on`, `checked_by`, `condition_in`, `note`. Wartungsblatt: `number`, `reference`, `kind`, `description`, `reported_on`, `provider`, `cost`, `status`, `done_on`, `next_due_on`, `note`.

### ItemRowOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `number` | Text? | Inventarnummer aus der Datei |
| `area` | Text? | Schlüssel des Bereichs, `null` wenn nicht bestimmbar (dann `error`) |
| `name` | Text | Bezeichnung |
| `action` | Text | `create` (neu), `update` (vorhandene Nummer wird geändert), `unchanged` (nichts zu ändern), `error` (wird nicht übernommen) |
| `sources` | Text[] | Blatt und Zeile, aus denen der Gegenstand entstand (`Blatt, Zeile 5`, Überschrift = Zeile 1) |
| `errors` | Text[] | Gründe für `error`, in der Sprache der Anfrage |
| `warnings` | Text[] | Hinweise, die den Import nicht stoppen, in der Sprache der Anfrage |
| `changes` | Objekt | bei `update`: Feldname in der Sprache der Anfrage auf `[alt, neu]` |
| `retire` | Boolean | der Gegenstand wird ausgesondert |
| `loans` | [`LoanPlanOut`](#loanplanout)[] | Ausleihen, die entstehen |
| `maintenance` | [`MaintenancePlanOut`](#maintenanceplanout)[] | Wartungseinträge, die entstehen |

### LoanPlanOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `recipient` | Text | Name, wie er gespeichert wird (bei einem Mitglied dessen Anzeigename) |
| `member` | Boolean | der Name passte auf genau ein Mitglied |
| `issued_on` | Datum | Tag der Ausgabe |
| `due_on` | Datum? | geplante Rückgabe |
| `returned_on` | Datum? | `null` bei einer offenen Ausleihe |

### LoanRowOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `source` | Text | Blatt und Zeile |
| `number` | Text | Inventarnummer |
| `recipient` | Text | Name wie in der Datei |
| `action` | Text | `create`, `skip` oder `error` |
| `messages` | Text[] | Gründe, in der Sprache der Anfrage |

### MaintenancePlanOut

Ein Wartungseintrag, den der Import für einen Gegenstand anlegt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | [MaintenanceKind](#maintenancekind) | Art |
| `status` | [MaintenanceStatus](#maintenancestatus) | Stand |
| `description` | Text | Schaden oder Arbeit |
| `reported_on` | Datum | Tag der Meldung |
| `done_on` | Datum? | Tag der Erledigung |
| `provider` | Text? | Firma oder Person |
| `cost` | Dezimalzahl als Text? | Euro mit Cent als Text, z. B. `120.50` |
| `next_due_on` | Datum? | Termin der nächsten Wartung |
| `note` | Text? | Bemerkung (mit „Vorgang …“, wenn die Datei eine Vorgangs-Nr. nennt) |

### MaintenanceRowOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `source` | Text | Blatt und Zeile |
| `number` | Text | Inventarnummer |
| `description` | Text | Schaden oder Arbeit |
| `kind` | [MaintenanceKind](#maintenancekind)? | geplante Art, `null` bei `error` |
| `status` | [MaintenanceStatus](#maintenancestatus)? | geplanter Stand, `null` bei `error` |
| `action` | Text | `create`, `skip` (Gegenstand ausgesondert oder mit Fehler, Eintrag schon vorhanden) oder `error` |
| `messages` | Text[] | Gründe und Hinweise, in der Sprache der Anfrage |

### NewCategoryOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `area` | Text | Schlüssel des Bereichs |
| `name` | Text | Name wie in der Datei |
| `prefix` | Text | Präfix der Inventarnummern, aus der Nummer abgeleitet |

### NewValueOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `area` | Text | Schlüssel des Bereichs |
| `category` | Text | Name der Kategorie |
| `field` | Text | Feldschlüssel, zum Beispiel `size` oder `colour` |
| `value` | Text | Wert, der der Liste neu hinzukommt |

### ValueListOut

Eine Liste von Herstellern, Modellen oder Standorten, Antwort von `GET /g/{slug}/inventory/value-lists` (als Liste) und `PUT …/value-lists/{kind}`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | Text | `manufacturer`, `model` oder `location` |
| `area` | Text? | Schlüssel des Bereichs bei Herstellern und Modellen, sonst `null` |
| `manufacturer` | Text? | der Hersteller bei einer Liste von Modellen, sonst `null` |
| `values` | Text[] | die Werte in ihrer Reihenfolge |

### ValueListIn

Anfrage von `PUT /g/{slug}/inventory/value-lists/{kind}`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `area` | Text? | bei `manufacturer` und `model` | Schlüssel des Bereichs; bei `location` weglassen |
| `manufacturer` | Text? | bei `model` | Hersteller, der in der Herstellerliste des Bereichs stehen muss (Groß- und Kleinschreibung zählen nicht, die Schreibweise der Liste gilt) |
| `values` | Text[] | ja | die Werte in ihrer Reihenfolge, je höchstens 200 Zeichen, höchstens 200 Werte; mehrfache Werte zählen einmal, leer löscht die Liste |

### ImportOutcomeOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `created` | Zahl | neue Gegenstände |
| `updated` | Zahl | aktualisierte Gegenstände |
| `retired` | Zahl | ausgesonderte Gegenstände |
| `loans` | Zahl | angelegte Ausleihen |
| `maintenance` | Zahl | angelegte Wartungseinträge |
| `categories` | Zahl | angelegte Kategorien |

### MyItemOut

Ein Gegenstand, der an das anfragende Mitglied ausgegeben ist. Element der Antwort von `GET /g/{slug}/inventory/mine` und `POST /g/{slug}/inventory/mine/confirm`. Enthält nur, was ein Mitglied sehen darf, nie Kaufdaten, Notizen oder Standort.

| Feld | Typ | Bedeutung |
|---|---|---|
| `item_id` | UUID | Id des Gegenstands |
| `number` | Text | Inventarnummer |
| `name` | Text | Bezeichnung |
| `area` | Text | Schlüssel des Bereichs, siehe `AreaOut.key` |
| `area_label` | Text | Name des Bereichs in der Sprache der Anfrage |
| `category_name` | Text oder `null` | Name der Kategorie |
| `manufacturer` | Text oder `null` | Hersteller |
| `model` | Text oder `null` | Modell |
| `serial_number` | Text oder `null` | Seriennummer |
| `details` | Liste von [MyItemDetailOut](#myitemdetailout) | ausgefüllte Zusatzfelder des Bereichs, in der Reihenfolge des Bereichs, leer ohne Angaben |
| `quantity` | Zahl | Einheiten, die das Mitglied vom Gegenstand hat, über alle Übergaben summiert; über 1 nur bei Beständen. `issued_on`, `due_on` und `condition_out` sind die der Ausleihe mit dem frühesten Termin. Neues Feld |
| `unit` | Text | Einheit der Menge, zum Beispiel „Stück“. Neues Feld |
| `issued_on` | Datum | Tag der Ausgabe |
| `due_on` | Datum oder `null` | vereinbarte Rückgabe, `null` ohne Vereinbarung |
| `overdue` | Wahrheitswert | `true`, wenn `due_on` vor heute liegt (Ortszeit der Instanz) |
| `condition_out` | [Condition](#condition) oder `null` | Zustand bei der Ausgabe |
| `confirmed_at` | Zeitpunkt oder `null` | wann das Mitglied Empfang und Leihbedingungen bestätigt hat, `null` vorher und solange bei einem Bestand eine von mehreren Ausgaben unbestätigt ist |
| `confirmed_terms` | Text oder `null` | bestätigter Text der Leihbedingungen, wie damals; leer vor der Bestätigung und ohne Bedingungen |
| `terms` | [MyItemTermsOut](#myitemtermsout) oder `null` | Leihbedingungen des Bereichs, die jetzt gelten, `null`, wenn die Gruppe keine führt |
| `terms_digest` | Text | SHA-256 von `terms.text` (ohne Bedingungen des leeren Textes) als 64 Hex-Zeichen, kommt unverändert in `ConfirmLineInput` zurück |
| `reports` | Liste von [MyReportOut](#myreportout) | eigene Meldungen von Schaden oder Verlust zu diesem Gegenstand, die neueste zuerst, leer ohne Meldung |

### MyReportOut

Eine Meldung von Schaden oder Verlust, wie das Mitglied sie sieht, das sie gemacht hat. Antwort von `POST /g/{slug}/inventory/mine/{item_id}/reports` und Element von `MyItemOut.reports`. Enthält nie Kosten, Firma, Rechnung, Ergebnis oder Bemerkung.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Wartungseintrags |
| `kind` | [ReportKind](#reportkind) | Schaden oder Verlust |
| `kind_label` | Text | `Schaden` oder `Verlust` |
| `description` | Text | Text der Meldung, wie das Mitglied ihn geschickt hat (nie die Arbeit, die der Inventarwart einträgt) |
| `reported_on` | Datum | Tag der Meldung |
| `status` | [MaintenanceStatus](#maintenancestatus) | Stand |
| `status_label` | Text | Name des Stands in der Sprache der Anfrage, z. B. `Offen` |
| `done_on` | Datum oder `null` | Tag der Erledigung, `null` vorher |

### MyItemTermsOut

Leihbedingungen in `MyItemOut.terms`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `label` | Text | Bezeichnung des Bereichs, für den die Bedingungen gelten |
| `text` | Text? | schlichter Text der Bedingungen, nie leer |

### ConfirmInput

Body von `POST /g/{slug}/inventory/mine/confirm`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `items` | Liste von [ConfirmLineInput](#confirmlineinput) | ja | 1 bis 200 Gegenstände |

### ConfirmLineInput

Ein Gegenstand, den das Mitglied bestätigt.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `item_id` | UUID | ja | Id des Gegenstands, offen an das Mitglied ausgegeben |
| `terms_digest` | Text | ja | `terms_digest` aus `MyItemOut`, wie zuletzt gelesen, 64 Hex-Zeichen |

### MyItemDetailOut

Ein ausgefülltes Zusatzfeld in `MyItemOut.details`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `label` | Text | Name des Feldes in der Sprache der Anfrage, zum Beispiel `Größe` |
| `value` | Text | eingetragener Wert |

## Inventar: Inventur

### CountSummaryOut

Stand einer Inventur.

| Feld | Typ | Bedeutung |
|---|---|---|
| `total` | Zahl | Einträge auf der Liste |
| `checked` | Zahl | abgehakte Einträge |
| `unchecked` | Zahl | noch offene Einträge |
| `found` | Zahl | abgehakte, von denen etwas gefunden wurde |
| `missing` | Zahl | abgehakte, von denen nichts gefunden wurde |
| `deviations` | Zahl | abgehakte mit abweichender Menge |
| `added` | Zahl | Einträge, die beim Start nicht auf der Liste standen |

### CountOut

Eine Inventur ohne Einträge.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | |
| `area` | Text? | Schlüssel des Bereichs, `null` für alle |
| `location` | Text? | Ort, `null` für alle |
| `scope` | Text | Beschreibung von Bereich und Ort in der Sprache der Anfrage |
| `note` | Text? | Bemerkung |
| `started_at` | Zeitpunkt | Beginn |
| `started_by_id` | UUID? | Benutzer, der sie begonnen hat |
| `finished_at` | Zeitpunkt? | `null`, solange die Inventur offen ist |
| `finished_by_id` | UUID? | Benutzer, der sie abgeschlossen hat |
| `summary` | [CountSummaryOut](#countsummaryout) | Stand |

### CountPage

Antwort von `GET /g/{slug}/inventory/counts`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [CountOut](#countout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### CountEntryPage

Antwort von `GET /g/{slug}/inventory/counts/{count_id}/entries`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [CountEntryOut](#countentryout) | die Einträge der Seite, nach Inventarnummer |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### CountEntryOut

Ein Gegenstand einer Inventur.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Eintrags (`count_entry_id`) |
| `item_id` | UUID? | `null`, wenn der Gegenstand inzwischen gelöscht wurde |
| `number` | Text | Inventarnummer beim Start |
| `name` | Text | Bezeichnung beim Start |
| `unit` | Text | Einheit |
| `single` | Wahrheitswert | Einzelstück (gefunden = 1, fehlt = 0), sonst Bestand |
| `listed` | Wahrheitswert | stand von Anfang an auf der Liste; `false` für einen Gegenstand, der beim Zählen gefunden und ergänzt wurde |
| `expected_quantity` | Zahl | Soll-Menge ohne ausgegebene Einheiten: beim Beginn, sobald gezählt ist in diesem Moment; 0 für einen zunächst nicht gelisteten Gegenstand und solange ein Bestand komplett ausgegeben ist |
| `counted_quantity` | Zahl? | `null`, bis der Eintrag abgehakt ist, 0 für fehlt |
| `state` | Text | `open` (offen), `found` (gefunden), `missing` (fehlt), `deviation` (Menge weicht ab) |
| `condition` | [Condition](#condition)? | gesehener Zustand, wird beim Abschließen bei allen gefundenen Gegenständen geschrieben; bei fehlenden und offenen Einträgen `null` |
| `note` | Text? | Bemerkung |
| `checked_at` | Zeitpunkt? | wann abgehakt |
| `checked_by_id` | UUID? | wer abgehakt hat |

### CountInput

Body von `POST /g/{slug}/inventory/counts`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `area` | Text? | nein | Schlüssel eines Bereichs ([AreaOut](#areaout)), `null` für alle |
| `location` | Text? | nein | Ort wie bei den Gegenständen (Groß- und Kleinschreibung zählen nicht), höchstens 200 Zeichen |
| `note` | Text? | nein | Bemerkung, höchstens 5000 Zeichen |

### CountEntryPatch

Body von `PATCH …/counts/{count_id}/entries/{count_entry_id}`. Nur gesendete Felder ändern sich.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `counted_quantity` | Zahl? | nein | gezählte Menge, mindestens 0; 0 heißt fehlt, `null` nimmt das Abhaken zurück; Einzelstücke nur 0 oder 1 (sonst `422`) |
| `condition` | [Condition](#condition)? | nein | gesehener Zustand; nur für gefundene Einträge, sonst `422`. Ein fehlender oder nicht abgehakter Eintrag hat keinen Zustand |
| `note` | Text? | nein | Bemerkung, höchstens 5000 Zeichen |

### ItemLabelInput

Body von `POST /g/{slug}/inventory/labels`. Alle Felder sind optional.

| Feld | Typ | Bedeutung |
|---|---|---|
| `layout` | Text | Schlüssel aus `GET /labels/layouts`, Standard `default` der Liste |
| `start` | Zahl 1 bis 100 | Position des ersten Etiketts auf dem Bogen, Standard 1; höchstens `per_page` des Formats |
| `item_ids` | Liste von UUID | Gewählte Gegenstände, höchstens 1000. Sind sie angegeben, gelten Bereich, Filter und Nummernbereich nicht. Freigegebene und fremde Gegenstände bleiben weg |
| `area` | Text? | Schlüssel des Bereichs (`instrument`, `clothing`, …), leer für alle; unbekannt ergibt `422` |
| `q` | Text? | Suchbegriff der Gegenstandsliste, bis 200 Zeichen |
| `category_id` | UUID? | Nur diese Kategorie |
| `condition` | [Condition](#condition)? | Nur dieser Zustand |
| `location` | Text? | Nur dieser Ort, bis 200 Zeichen |
| `size` | Text? | Nur diese Größe, nur in Bereichen mit Größen, bis 100 Zeichen |
| `cut` | Text? | Nur dieser Schnitt (#493), nur in Bereichen mit Schnitt (Bekleidung), bis 100 Zeichen |
| `name` | Text? | Genauer Name, Groß- und Kleinschreibung zählen nicht, bis 200 Zeichen |
| `status` | `issued`, `available`, `repair`, `retired`, `all`? | wie die Gegenstandsliste; leer gibt die Gegenstände in Benutzung |
| `number_from` | Text? | Erste Inventarnummer, einschließlich; gilt nur für die Filter, bis 64 Zeichen |
| `number_to` | Text? | Letzte Inventarnummer, einschließlich; gilt nur für die Filter, bis 64 Zeichen |

### CountScanInput

Body von `POST …/counts/{count_id}/scan`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `inventory_number` | Text | ja | Inventarnummer, Adresse eines gescannten QR-Codes oder bloßer Code eines eigenen Gegenstands, 1 bis 300 Zeichen (vorher 32) |

### CountScanOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `outcome` | Text | `found` (abgehakt), `added` (nicht auf der Liste, mit Soll-Menge 0 ergänzt), `already` (schon als gefunden abgehakt, unverändert; ein zuvor fehlender Eintrag zählt als gefunden), `quantity` (Bestand, Menge noch einzutragen) |
| `entry` | [CountEntryOut](#countentryout) | der Eintrag |

### CountFinishInput

Body von `POST …/counts/{count_id}/finish`, optional.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `adopt_quantities` | Wahrheitswert | nein | ob sich Bestände um die gefundene Abweichung ändern, Standard `false` |

### CountRetireInput

Body von `POST …/counts/{count_id}/retire`, optional. Nicht zu verwechseln mit [RetireInput](#retireinput) der Gegenstände.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `entry_ids` | Liste von UUID? | nein | fehlende Einträge, deren Gegenstände ausgesondert werden; `null` für alle fehlenden |

### CountRetireProblemOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `entry_id` | UUID | Eintrag, dessen Gegenstand sich nicht aussondern ließ |
| `message` | Text | Grund in der Sprache der Anfrage, zum Beispiel ausgegeben |

### CountRetireOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `retired` | Liste von UUID | Einträge, deren Gegenstand ausgesondert wurde |
| `problems` | Liste von [CountRetireProblemOut](#countretireproblemout) | Einträge, die sich nicht aussondern ließen |

## Organisation

### ProjectKind

Art eines Projekts im Modul Organisation.

| Wert | Bedeutung |
|---|---|
| `event` | Veranstaltung, mit Veranstaltungstagen (`event_starts_on`, `event_ends_on`) |
| `project` | Projekt ohne Veranstaltungstage |

### ProjectStatus

Stand eines Projekts.

| Wert | Bedeutung |
|---|---|
| `draft` | Entwurf |
| `planning` | in Planung |
| `running` | läuft |
| `done` | abgeschlossen |
| `cancelled` | abgesagt |

### MemberChoiceOut

Ein Mitglied der Gruppe, das für etwas zuständig werden kann (#455).

| Feld | Typ | Bedeutung |
|---|---|---|
| `membership_id` | UUID | Mitgliedschaft in der Gruppe |
| `name` | Text | Anzeigename des Mitglieds |

### ProjectOut

Ein Projekt oder eine Veranstaltung der Gruppe.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Projekts |
| `name` | Text | Name |
| `kind` | [ProjectKind](#projectkind) | Veranstaltung oder Projekt |
| `description` | Text? | Beschreibung |
| `location` | Text? | Ort |
| `starts_on` | Datum? | erster Tag der Planung |
| `ends_on` | Datum? | letzter Tag der Planung |
| `event_starts_on` | Datum? | erster Tag der Veranstaltung, nur bei `event` |
| `event_ends_on` | Datum? | letzter Tag der Veranstaltung, `null` bei einem Tag |
| `status` | [ProjectStatus](#projectstatus) | Stand |
| `closed_on` | Datum? | Tag des Abschlusses oder der Absage, genau bei `done` und `cancelled` gesetzt |
| `lead_membership_id` | UUID? | Leitung als Mitglied der Gruppe |
| `lead_name` | Text? | Name der Leitung, der des Mitglieds oder frei eingetragen |
| `origin_project_id` | UUID? | Vorgängerprojekt: das, aus dem dieses kopiert wurde, oder das letzte Projekt seiner Vorlage |
| `origin_template_id` | UUID? | Vorlage, aus der es entstand, `null` ohne Vorlage oder wenn sie gelöscht wurde |
| `progress` | [ProgressOut](#progressout) | Fortschritt der Aufgaben |
| `next_milestone` | [MilestoneBriefOut](#milestonebriefout)? | frühester Meilenstein, der noch nicht erreicht ist |

### ProjectPage

Antwort von `GET /g/{slug}/organisation/projects`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [ProjectOut](#projectout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### ProgressOut

Wie weit die Aufgaben eines Projekts sind. Verworfene Aufgaben zählen nicht.

| Feld | Typ | Bedeutung |
|---|---|---|
| `done` | Zahl | erledigte Aufgaben |
| `open` | Zahl | noch offene Aufgaben |
| `total` | Zahl | Aufgaben, die zählen |
| `percent` | Zahl | Anteil der erledigten in ganzen Prozent, 0 ohne Aufgaben |

### MilestoneBriefOut

Der nächste Meilenstein eines Projekts.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Meilensteins |
| `name` | Text | Name |
| `due_on` | Datum | Tag |
| `due_time` | Uhrzeit? | Uhrzeit `HH:MM`, auf eine Viertelstunde |

### ProjectInput

Body von `POST /g/{slug}/organisation/projects`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | ja | 1 bis 200 Zeichen |
| `kind` | [ProjectKind](#projectkind) | nein | Standard `event` |
| `description` | Text? | nein | Beschreibung, höchstens 40000 Zeichen |
| `location` | Text? | nein | Ort, höchstens 200 Zeichen |
| `starts_on`, `ends_on` | Datum? | nein | Planungszeitraum, das Ende nicht vor dem Beginn |
| `event_starts_on`, `event_ends_on` | Datum? | nein | Veranstaltungstage, nur bei `event`, das Ende braucht einen Beginn und liegt nicht davor |
| `status` | [ProjectStatus](#projectstatus) | nein | Standard `draft` |
| `closed_on` | Datum? | nein | nur mit `done` oder `cancelled`, nicht in der Zukunft; leer nimmt heute |
| `lead_membership_id` | UUID? | nein | Mitgliedschaft der Gruppe; der Name des Mitglieds geht `lead_name` vor |
| `lead_name` | Text? | nein | frei eingetragener Name für jemanden ohne Konto, höchstens 200 Zeichen |

### ProjectPatch

Body von `PATCH /g/{slug}/organisation/projects/{project_id}`. Alle Felder sind optional, nur gesendete ändern sich, `null` leert ein optionales Feld.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | neuer Name, nicht leer |
| `kind` | [ProjectKind](#projectkind) | neue Art, kein `null` |
| `description`, `location` | Text? | wie in `ProjectInput` |
| `starts_on`, `ends_on`, `event_starts_on`, `event_ends_on` | Datum? | wie in `ProjectInput` |
| `status` | [ProjectStatus](#projectstatus) | neuer Stand, kein `null`; `done` oder `cancelled` schließt das Projekt ab |
| `closed_on` | Datum? | nur mit `done` oder `cancelled`; leer behält den Tag oder nimmt heute |
| `lead_membership_id`, `lead_name` | UUID?, Text? | ersetzen die Leitung gemeinsam, siehe `PATCH`-Endpunkt |

### TaskStatus

Stand einer Aufgabe.

| Wert | Bedeutung |
|---|---|
| `open` | offen |
| `in_progress` | in Arbeit |
| `done` | erledigt |
| `dropped` | verworfen, zählt nicht im Fortschritt; setzen nur die Organisatoren |

### TaskPriority

Wichtigkeit einer Aufgabe.

| Wert | Bedeutung |
|---|---|
| `low` | niedrig |
| `normal` | normal (Standard) |
| `high` | hoch |

### NoteOut

Eine Notiz an einer Aufgabe.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Ereignisses `note` |
| `note` | Text? | Text der Notiz |
| `author` | Text? | Name des Schreibenden zum Zeitpunkt der Notiz |
| `written_at` | Zeitpunkt | wann sie geschrieben wurde |

### PackageOut

Ein Arbeitspaket eines Projekts.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Pakets |
| `project_id` | UUID | Projekt |
| `name` | Text | Name |
| `description` | Text? | Beschreibung |
| `position` | Zahl | Platz unter den Paketen des Projekts, ab 0 |
| `assignee_membership_id` | UUID? | verantwortliches Mitglied |
| `assignee_name` | Text? | Name der verantwortlichen Person, Mitglied oder Text |
| `starts_on` | Datum? | erster Tag, von Hand gesetzt |
| `ends_on` | Datum? | letzter Tag, von Hand gesetzt |
| `progress` | [ProgressOut](#progressout) | Fortschritt der Aufgaben des Pakets |

### PackageInput

Body von `POST /g/{slug}/organisation/projects/{project_id}/packages`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | ja | 1 bis 200 Zeichen |
| `description` | Text? | nein | höchstens 40000 Zeichen |
| `assignee_membership_id` | UUID? | nein | Mitgliedschaft der Gruppe; der Name des Mitglieds geht `assignee_name` vor |
| `assignee_name` | Text? | nein | frei eingetragener Name für jemanden ohne Konto, höchstens 200 Zeichen |
| `starts_on`, `ends_on` | Datum? | nein | das Ende nicht vor dem Beginn |

### PackagePatch

Body von `PATCH /g/{slug}/organisation/packages/{package_id}`. Alle Felder optional, nur gesendete ändern sich, `null` leert ein optionales Feld.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | neuer Name, nicht leer, kein `null` |
| `description`, `starts_on`, `ends_on` | Text?, Datum? | wie in `PackageInput` |
| `assignee_membership_id`, `assignee_name` | UUID?, Text? | ersetzen die Person gemeinsam |
| `position` | Zahl | neuer Platz unter den Paketen ab 0, hinter das Ende geht ans Ende, kein `null` |

### PlannedTaskOut

Eine Aufgabe eines Projekts mit dem, worauf sie wartet (#445), für Leser des ganzen Plans. Bis #445 hieß das Modell ohne die letzten beiden Felder `TaskOut`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Aufgabe |
| `project_id` | UUID | Projekt |
| `package_id` | UUID? | Arbeitspaket, `null` ohne |
| `title` | Text | Titel |
| `description` | Text? | Beschreibung |
| `position` | Zahl | Platz unter den Aufgaben ihres Pakets, aufsteigend |
| `assignee_membership_id` | UUID? | verantwortliches Mitglied |
| `assignee_name` | Text? | Name der verantwortlichen Person, Mitglied oder Text |
| `starts_on` | Datum? | erster Tag |
| `start_time` | Uhrzeit? | Uhrzeit `HH:MM`, auf eine Viertelstunde |
| `due_on` | Datum? | fällig am |
| `due_time` | Uhrzeit? | Uhrzeit `HH:MM`, auf eine Viertelstunde |
| `status` | [TaskStatus](#taskstatus) | Stand |
| `priority` | [TaskPriority](#taskpriority) | Wichtigkeit |
| `overdue` | Bool | offen oder in Arbeit und vor heute fällig |
| `completed_at` | Zeitpunkt? | wann erledigt, nur bei `done` gesetzt |
| `depends_on` | Liste von [DependencyOut](#dependencyout) | worauf die Aufgabe wartet, in der eingetragenen Reihenfolge |
| `schedule_conflict` | Liste von Text | Namen noch nicht erledigter Vorgänger, die erst nach dem Beginn der Aufgabe fertig werden (Beginn ist `starts_on`, sonst `due_on`); nur ein Hinweis, Termine verschieben sich nie |

### TaskDetailOut

Alle Felder von [PlannedTaskOut](#plannedtaskout) (`id`, `project_id`, `package_id`, `title`, `description`, `position`, `assignee_membership_id`, `assignee_name`, `starts_on`, `start_time`, `due_on`, `due_time`, `status`, `priority`, `overdue`, `completed_at`, `depends_on`, `schedule_conflict`), dazu:

| Feld | Typ | Bedeutung |
|---|---|---|
| `notes` | Liste von [NoteOut](#noteout) | Notizen der Aufgabe, die neueste zuerst |

### OpenTaskOut

Alle Felder von [PlannedTaskOut](#plannedtaskout) (`id`, `project_id`, `package_id`, `title`, `description`, `position`, `assignee_membership_id`, `assignee_name`, `starts_on`, `start_time`, `due_on`, `due_time`, `status`, `priority`, `overdue`, `completed_at`, `depends_on`, `schedule_conflict`), dazu:

| Feld | Typ | Bedeutung |
|---|---|---|
| `project_name` | Text | Name des Projekts |

### OpenTaskPage

Antwort von `GET /g/{slug}/organisation/tasks`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [OpenTaskOut](#opentaskout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### TaskInput

Body von `POST /g/{slug}/organisation/projects/{project_id}/tasks`. Die Aufgabe entsteht offen.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `title` | Text | ja | 1 bis 200 Zeichen |
| `description` | Text? | nein | höchstens 40000 Zeichen |
| `package_id` | UUID? | nein | Paket desselben Projekts; die Aufgabe kommt ans Ende |
| `assignee_membership_id` | UUID? | nein | Mitgliedschaft der Gruppe; der Name des Mitglieds geht `assignee_name` vor |
| `assignee_name` | Text? | nein | frei eingetragener Name, höchstens 200 Zeichen |
| `starts_on`, `due_on` | Datum? | nein | das Ende nicht vor dem Beginn |
| `start_time`, `due_time` | Uhrzeit? | nein | `HH:MM` auf einer Viertelstunde, braucht den zugehörigen Tag |
| `priority` | [TaskPriority](#taskpriority) | nein | Standard `normal` |
| `depends_on` | Liste von [DependencyIn](#dependencyin) | nein | worauf die Aufgabe wartet, nur Aufgaben und Meilensteine desselben Projekts, ohne Kreis; Standard leer |

### TaskPatch

Body von `PATCH /g/{slug}/organisation/tasks/{task_id}`. Alle Felder optional, nur gesendete ändern sich, `null` leert ein optionales Feld.

| Feld | Typ | Bedeutung |
|---|---|---|
| `title` | Text | neuer Titel, kein `null` |
| `description`, `starts_on`, `start_time`, `due_on`, `due_time` | wie in `TaskInput`? | Uhrzeiten außerhalb der Viertelstunde antworten mit `422` |
| `package_id` | UUID? | anderes Paket des Projekts: die Aufgabe kommt ans Ende dieses Pakets; `null` nimmt sie aus dem Paket |
| `assignee_membership_id`, `assignee_name` | UUID?, Text? | ersetzen die Person gemeinsam |
| `priority` | [TaskPriority](#taskpriority) | kein `null` |
| `status` | [TaskStatus](#taskstatus) | kein `null`; `done` merkt sich Zeitpunkt und Person |
| `position` | Zahl | neuer Platz unter den Aufgaben ihres Pakets ab 0, kein `null` |
| `depends_on` | Liste von [DependencyIn](#dependencyin) | ersetzt die ganze Liste, `[]` leert sie, kein `null` |

### NoteInput

Body der Routen `…/notes`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `note` | Text | ja | Text der Notiz, nicht leer, höchstens 2000 Zeichen |

### DependencyKind

Worauf ein Eintrag von `depends_on` zeigt (#445).

| Wert | Bedeutung |
|---|---|
| `task` | eine Aufgabe |
| `milestone` | ein Meilenstein |

### DependencyIn

Ein Eintrag von `depends_on` beim Senden: eine Aufgabe oder ein Meilenstein desselben Projekts.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `kind` | [DependencyKind](#dependencykind) | ja | `task` oder `milestone` |
| `id` | UUID | ja | Id der Aufgabe oder des Meilensteins |

### DependencyOut

Ein Eintrag von `depends_on` in Antworten. Alle Felder von [DependencyIn](#dependencyin) (`kind`, `id`), dazu:

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Titel der Aufgabe oder Name des Meilensteins |
| `finished` | Bool | Aufgabe erledigt oder entfallen, Meilenstein erreicht |

### MilestoneState

Zustand eines Meilensteins (#445).

| Wert | Bedeutung |
|---|---|
| `open` | offen, der Tag ist noch nicht vorbei |
| `reached` | erreicht (`reached_on` gesetzt; beim Veranstaltungstag: der Tag ist da) |
| `overdue` | nicht erreicht und der Tag ist vorbei |

### MilestoneOut

Ein Meilenstein eines Projekts oder der feste Veranstaltungstag.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID? | Id, `null` beim Veranstaltungstag |
| `project_id` | UUID | Projekt |
| `package_id` | UUID? | Arbeitspaket, `null` ohne |
| `name` | Text | Name, beim Veranstaltungstag „Veranstaltungstag“ |
| `due_on` | Datum | Tag |
| `due_time` | Uhrzeit? | Uhrzeit `HH:MM`, auf eine Viertelstunde |
| `reached_on` | Datum? | Tag, an dem er erreicht wurde, `null` solange offen |
| `state` | [MilestoneState](#milestonestate) | Zustand |
| `fixed` | Bool | `true` beim Veranstaltungstag: kommt aus dem Projekt, lässt sich hier weder ändern noch löschen |
| `depends_on` | Liste von [DependencyOut](#dependencyout) | worauf er wartet |
| `open_task_ids` | Liste von UUID | offene Aufgaben, die zu ihm führen, die zuerst fällige zuerst |
| `schedule_conflict` | Liste von Text | Namen noch nicht erledigter Vorgänger, die erst nach seinem Tag fertig werden; nur ein Hinweis |

### MilestoneInput

Body von `POST /g/{slug}/organisation/projects/{project_id}/milestones`. Der Meilenstein entsteht offen.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | ja | 1 bis 200 Zeichen |
| `due_on` | Datum | ja | Tag |
| `due_time` | Uhrzeit? | nein | `HH:MM` auf einer Viertelstunde |
| `package_id` | UUID? | nein | Paket desselben Projekts |
| `depends_on` | Liste von [DependencyIn](#dependencyin) | nein | worauf er wartet, Standard leer |

### MilestonePatch

Body von `PATCH /g/{slug}/organisation/milestones/{milestone_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | neuer Name, kein `null` |
| `due_on` | Datum | neuer Tag, kein `null` |
| `due_time` | Uhrzeit? | `null` entfernt die Uhrzeit |
| `package_id` | UUID? | anderes Paket des Projekts, `null` ohne |
| `reached_on` | Datum? | Tag, an dem er erreicht wurde, nicht in der Zukunft; `null` öffnet ihn wieder |
| `depends_on` | Liste von [DependencyIn](#dependencyin) | ersetzt die ganze Liste, `[]` leert sie, kein `null` |

### TimelineScale

Einheit der Achse des Zeitplans (#446).

| Wert | Bedeutung |
|---|---|
| `day` | Tage, bis 31 Tage Spanne |
| `week` | Wochen, bis 180 Tage |
| `month` | Monate, darüber |

### RowState

Zustand einer Zeile des Zeitplans.

| Wert | Bedeutung |
|---|---|
| `done` | Aufgabe erledigt; Paket, dessen gezählte Aufgaben alle erledigt sind |
| `in_progress` | Aufgabe in Arbeit; Paket, bei dem etwas erledigt ist oder läuft |
| `open` | offen |
| `overdue` | noch zu tun und der Tag ist vorbei; Paket mit überfälliger Aufgabe oder abgelaufenem Ende |
| `dropped` | Aufgabe entfallen (nur Aufgaben) |
| `reached` | Meilenstein erreicht (nur Meilensteine) |

### TimelineRowOut

Eine Zeile des Zeitplans: Arbeitspaket, Aufgabe oder Meilenstein mit berechnetem Zeitraum.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | Text | `package`, `task` oder `milestone` |
| `id` | UUID | Id des Pakets, der Aufgabe oder des Meilensteins |
| `name` | Text | Name, bei Aufgaben der Titel |
| `level` | Zahl | 0 für Pakete und Einträge ohne Paket, 1 innerhalb eines Pakets |
| `package_id` | UUID? | Paket einer Aufgabe oder eines Meilensteins, `null` ohne und bei Paketen |
| `starts_on` | Datum? | erster Tag: bei Aufgaben der Starttag, sonst der Fälligkeitstag; bei Meilensteinen der Tag; bei Paketen der gesetzte Tag, sonst der früheste Tag ihrer Aufgaben und Meilensteine; `null` ohne Tag |
| `ends_on` | Datum? | letzter Tag einschließlich: bei Aufgaben der Fälligkeitstag, sonst der Starttag; bei Paketen der gesetzte Tag, sonst der späteste Tag der Inhalte; `null` ohne Tag |
| `start_time` | Uhrzeit? | Uhrzeit des ersten Tages einer Aufgabe, `HH:MM` |
| `end_time` | Uhrzeit? | Uhrzeit des Fälligkeitstags einer Aufgabe oder des Tags eines Meilensteins, `HH:MM` |
| `state` | [RowState](#rowstate) | Zustand; bei Aufgaben `done`, `in_progress`, `open`, `overdue`, `dropped`, bei Meilensteinen `reached`, `open`, `overdue` |
| `assignee` | Text? | Verantwortliche Person eines Pakets oder einer Aufgabe |
| `progress` | [ProgressOut](#progressout)? | erledigte und gezählte Aufgaben eines Pakets, `null` bei Aufgaben und Meilensteinen |
| `schedule_conflict` | Liste von Text | Namen unerledigter Vorgänger, die enden, nachdem die Zeile beginnt; nur ein Hinweis |

### TimelineLinkOut

Eine Abhängigkeit zwischen zwei Zeilen, in der App ein Pfeil.

| Feld | Typ | Bedeutung |
|---|---|---|
| `predecessor` | [DependencyIn](#dependencyin) | worauf gewartet wird (`kind` `task` oder `milestone`, `id`) |
| `successor` | [DependencyIn](#dependencyin) | was wartet |
| `violated` | Bool | der Nachfolger beginnt, bevor der unerledigte Vorgänger endet |

### TimelineOut

Antwort von `GET /g/{slug}/organisation/projects/{project_id}/timeline`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `project_id` | UUID | Projekt |
| `today` | Datum | heute in der Zeitzone der Instanz |
| `starts_on` | Datum? | erster Tag der Achse: frühester Tag aus Zeilen, Veranstaltung und Planungszeitraum; `null`, wenn nichts einen Tag hat |
| `ends_on` | Datum? | letzter Tag der Achse; bis heute, solange das Projekt nicht abgeschlossen oder abgesagt ist |
| `scale` | [TimelineScale](#timelinescale)? | Einheit der Achse, `null`, wenn nichts einen Tag hat |
| `event_starts_on` | Datum? | erster Veranstaltungstag |
| `event_ends_on` | Datum? | letzter Veranstaltungstag |
| `rows` | Liste von [TimelineRowOut](#timelinerowout) | Zeilen in Diagrammreihenfolge |
| `dependencies` | Liste von [TimelineLinkOut](#timelinelinkout) | Abhängigkeiten als Pfeile |

### MyTaskOut

Eine Aufgabe des Mitglieds. Alle Felder von [PlannedTaskOut](#plannedtaskout) außer `depends_on` und `schedule_conflict` (`id`, `project_id`, `package_id`, `title`, `description`, `position`, `assignee_membership_id`, `assignee_name`, `starts_on`, `start_time`, `due_on`, `due_time`, `status`, `priority`, `overdue`, `completed_at`): wer nur die eigenen Aufgaben sieht, sieht die übrigen Aufgaben des Plans nicht. Dazu:

| Feld | Typ | Bedeutung |
|---|---|---|
| `project_name` | Text | Name des Projekts |
| `notes` | Liste von [NoteOut](#noteout) | Notizen der Aufgabe, die neueste zuerst |

### MyTasksOut

Antwort von `GET /g/{slug}/organisation/mine`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `open` | Liste von [MyTaskOut](#mytaskout) | offene und laufende Aufgaben von Projekten, die nicht vorbei sind, die als Nächstes fällige zuerst |
| `recently_done` | Liste von [MyTaskOut](#mytaskout) | in den letzten 14 Tagen erledigte Aufgaben, die zuletzt erledigte zuerst |
| `checklist_items` | Liste von [MyChecklistItemOut](#mychecklistitemout) | dem Mitglied zugewiesene Checklistenpunkte von Projekten, die nicht vorbei sind, offene zuerst (neu, #447) |
| `shifts` | Liste von [MyShiftOut](#myshiftout) | Schichten und Zuständigkeiten des Mitglieds in den Schichtplänen von Projekten, die nicht vorbei sind, ab heute nach Tag und Uhrzeit, eine Nachtschicht von gestern bis zu ihrem Ende (neu, #541) |

### OrganisationSyncOut

Antwort von `GET /g/{slug}/organisation/sync` (#451).

| Feld | Typ | Bedeutung |
|---|---|---|
| `cursor` | Text | Undurchsichtiger Cursor für den nächsten Aufruf als `since`. Die App speichert ihn erst, wenn sie die Seite übernommen hat |
| `has_more` | Bool | Es folgt sofort eine weitere Seite |
| `full` | Bool | Die Antwort gehört zu einem vollständigen Abgleich. Nach dessen letzter Seite (`has_more` falsch) löscht die App alle Objekte der Planung, die der Vollabgleich nicht genannt hat |
| `projects` | Liste von [SyncProjectOut](#syncprojectout) | Neue oder geänderte Projekte |
| `packages` | Liste von [SyncPackageOut](#syncpackageout) | Neue oder geänderte Arbeitspakete |
| `tasks` | Liste von [SyncTaskOut](#synctaskout) | Neue oder geänderte Aufgaben |
| `milestones` | Liste von [SyncMilestoneOut](#syncmilestoneout) | Neue oder geänderte Meilensteine (ohne den festen Veranstaltungstag, der aus dem Projekt kommt) |
| `checklists` | Liste von [SyncChecklistOut](#syncchecklistout) | Neue oder geänderte Checklisten |
| `checklist_items` | Liste von [ChecklistItemOut](#checklistitemout) | Neue oder geänderte Punkte von Checklisten, auch nach einem Haken |
| `notes` | Liste von [ProjectNoteOut](#projectnoteout) | Neue oder geänderte Notizen |
| `documents` | Liste von [DocumentOut](#documentout) | Neue oder geänderte Dokumente und Fotos, die Dateien über `file_path` |
| `shift_days` | Liste von [SyncShiftDayOut](#syncshiftdayout) | Neue oder geänderte Tage des Schichtplans |
| `shift_areas` | Liste von [SyncShiftAreaOut](#syncshiftareaout) | Neue oder geänderte Bereiche des Schichtplans |
| `shifts` | Liste von [SyncShiftOut](#syncshiftout) | Neue oder geänderte Schichten |
| `shift_assignments` | Liste von [SyncShiftAssignmentOut](#syncshiftassignmentout) | Neue oder geänderte Plätze in Schichten, nur mit Namen; kommen auch wieder, wenn sich der angezeigte Name ändert |
| `shift_roles` | Liste von [SyncShiftRoleOut](#syncshiftroleout) | Neue oder geänderte Verantwortliche, Erste und Letzte, nur mit Namen; kommen auch wieder, wenn sich der angezeigte Name ändert |
| `feedback` | Liste von [SyncFeedbackOut](#syncfeedbackout) | Neue oder geänderte Feedback-Einträge (#620), nur die, die das Konto selbst notiert hat, nie die anderer Mitglieder |
| `cash_registers` | Liste von [CashRegisterOut](#cashregisterout) | Neue oder geänderte Kassen (#706), auch nach einer Zählung, Ausgabe oder Bestätigung; nur die, die das Mitglied sehen darf |
| `deleted` | Liste von [DeletedOut](#deletedout) | Gelöschte Objekte; ein gelöschtes Projekt nimmt alles mit, was darin lag, eine gelöschte Checkliste ihre Punkte; Zeilen des Schichtplans stehen immer einzeln da |

### SyncProjectOut

Ein Projekt, wie die App es offline hält, ohne die Zahlen der Seiten (Fortschritt, nächster Meilenstein).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Projekts |
| `name` | Text | Name |
| `kind` | [ProjectKind](#projectkind) | `event` mit Veranstaltungstagen, `project` ohne |
| `description` | Text? | Beschreibung |
| `location` | Text? | Ort |
| `starts_on` | Datum? | erster Tag der Planung |
| `ends_on` | Datum? | letzter Tag der Planung |
| `event_starts_on` | Datum? | erster Tag der Veranstaltung, nur bei `event` |
| `event_ends_on` | Datum? | letzter Tag der Veranstaltung, `null` bei einem Tag |
| `status` | [ProjectStatus](#projectstatus) | Stand |
| `closed_on` | Datum? | Tag des Abschlusses oder der Absage |
| `lead_membership_id` | UUID? | Leitung als Mitglied der Gruppe |
| `lead_name` | Text? | Name der Leitung, Mitglied oder frei eingetragen |
| `updated_at` | Zeitpunkt | letzte Änderung |

### SyncPackageOut

Ein Arbeitspaket, wie die App es offline hält, ohne Fortschritt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Pakets |
| `project_id` | UUID | Projekt |
| `name` | Text | Name |
| `description` | Text? | Beschreibung |
| `position` | Zahl | Platz unter den Paketen des Projekts, ab 0 |
| `assignee_membership_id` | UUID? | verantwortliches Mitglied |
| `assignee_name` | Text? | Name der verantwortlichen Person, Mitglied oder Text |
| `starts_on` | Datum? | erster Tag, von Hand gesetzt |
| `ends_on` | Datum? | letzter Tag, von Hand gesetzt |

### SyncTaskOut

Aufgabe der Planung.

Eine Aufgabe, wie die App sie offline hält. Ohne `overdue`: Das hängt vom Tag ab und würde offline veralten, die App leitet es aus `status` und `due_on` ab.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Aufgabe |
| `project_id` | UUID | Projekt |
| `package_id` | UUID? | Arbeitspaket, `null` ohne |
| `title` | Text | Titel |
| `description` | Text? | Beschreibung |
| `position` | Zahl | Platz unter den Aufgaben ihres Pakets, aufsteigend |
| `assignee_membership_id` | UUID? | verantwortliches Mitglied |
| `assignee_name` | Text? | Name der verantwortlichen Person, Mitglied oder Text |
| `starts_on` | Datum? | erster Tag |
| `start_time` | Uhrzeit? | Uhrzeit `HH:MM`, auf eine Viertelstunde |
| `due_on` | Datum? | fällig am |
| `due_time` | Uhrzeit? | Uhrzeit `HH:MM`, auf eine Viertelstunde |
| `status` | [TaskStatus](#taskstatus) | Stand |
| `priority` | [TaskPriority](#taskpriority) | Wichtigkeit |
| `completed_at` | Zeitpunkt? | wann erledigt, nur bei `done` gesetzt |
| `depends_on` | Liste von [SyncDependencyOut](#syncdependencyout) | worauf die Aufgabe wartet, in der eingetragenen Reihenfolge |

### SyncDependencyOut

Eine Aufgabe oder ein Meilenstein desselben Projekts, auf den eine Aufgabe oder ein Meilenstein im Offline-Abgleich wartet.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | [DependencyKind](#dependencykind) | `task` oder `milestone` |
| `id` | UUID | Id der Aufgabe bzw. des Meilensteins, auf den gewartet wird |

### SyncMilestoneOut

Ein gespeicherter Meilenstein, wie die App ihn offline hält, ohne Zustand und Konflikte.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `project_id` | UUID | Projekt |
| `package_id` | UUID? | Arbeitspaket, `null` ohne |
| `name` | Text | Name |
| `due_on` | Datum | Tag |
| `due_time` | Uhrzeit? | Uhrzeit `HH:MM`, auf eine Viertelstunde |
| `reached_on` | Datum? | Tag, an dem er erreicht wurde, `null` solange offen |
| `depends_on` | Liste von [SyncDependencyOut](#syncdependencyout) | worauf er wartet |

### SyncChecklistOut

Eine Checkliste, wie die App sie offline hält; ihre Punkte kommen als eigene Einträge in `checklist_items`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `project_id` | UUID | Projekt |
| `package_id` | UUID? | Arbeitspaket, `null` für das Projekt |
| `name` | Text | Name |
| `position` | Zahl | Platz unter den Listen des Projekts ab 0 |

### SyncShiftDayOut

Ein Tag des Schichtplans eines Projekts, wie die App ihn offline hält.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Tages |
| `project_id` | UUID | Projekt |
| `day` | Datum | Tag |
| `kind` | [ShiftDayKind](#shiftdaykind) | `setup` (Aufbau), `event` oder `teardown` (Abbau) |
| `title` | Text? | Titel des Tages |

### SyncShiftAreaOut

Ein Bereich des Schichtplans, z. B. Kasse oder Spülen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Bereichs |
| `project_id` | UUID | Projekt |
| `name` | Text | Name |
| `position` | Zahl | Platz in der Reihenfolge der Spalten |
| `color` | Text? | `blau`, `orange`, `gruen`, `akzent` oder `null` |
| `location` | Text? | Ort für die Infozettel (#607), `null`: der Ort des Projekts |
| `hint` | Text? | Hinweis für die Infozettel (#607) |

### SyncShiftOut

Eine Schicht eines Bereichs an einem Tag; ihre Plätze kommen als eigene Einträge in `shift_assignments`. Ohne die Zahlen der Seite (besetzte Plätze, Lücken), die App rechnet sie aus den Plätzen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Schicht |
| `project_id` | UUID | Projekt |
| `day_id` | UUID | Tag |
| `area_id` | UUID | Bereich |
| `start_time` | Uhrzeit | Beginn |
| `end_time` | Uhrzeit? | Ende; früher als der Beginn heißt am nächsten Tag, `null` bei `until_close` |
| `until_close` | Bool | dauert „bis Schluss“ |
| `needed` | Zahl | gebrauchte Helfer |
| `label` | Text? | Name der Schicht, z. B. `Aufbau Zelt` |
| `version` | Zahl | Version der Schicht; bei Änderungen zurücksenden, veraltet antwortet der Server mit `409` |

### SyncShiftAssignmentOut

Ein besetzter Platz einer Schicht: eine Person mit Namen oder ein Platzhalter einer Gruppe. Ohne Telefon, E-Mail und Notizen der Helferkartei.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Platzes |
| `shift_id` | UUID | Schicht |
| `kind` | Text | `person`, `placeholder` oder `deleted` (Person aus der Helferkartei gelöscht) |
| `name` | Text | Name der Person (bei einem verbundenen Mitglied dessen Anzeigename), des Platzhalters oder `Person gelöscht` |
| `person_id` | UUID? | Person der Helferkartei, sonst `null` |
| `membership_id` | UUID? | Mitglied, mit dem die Person verbunden ist |
| `placeholder` | Text? | Name der Gruppe, für die ein Platzhalter steht |
| `places` | Zahl | belegte Plätze, mehr als 1 nur bei einem Platzhalter |
| `start_time` | Uhrzeit? | eigener Beginn innerhalb der Schicht, `null` für die ganze |
| `end_time` | Uhrzeit? | eigenes Ende innerhalb der Schicht, `null` für die ganze |
| `tentative` | Bool | als „vorläufig“ eingeteilt (mit „?“ angezeigt) |

### SyncShiftRoleOut

Eine Zuständigkeit an einem Tag: verantwortlich für einen Bereich, Erste oder Letzte, nur mit Namen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `project_id` | UUID | Projekt |
| `day_id` | UUID | Tag |
| `area_id` | UUID? | Bereich, `null` für die ganze Veranstaltung |
| `kind` | [ShiftRoleKind](#shiftrolekind) | `lead` (verantwortlich), `first` oder `last` |
| `name` | Text? | Name der Person oder des Mitglieds; `null`, solange nur eine Funktion genannt ist (auch wenn die Person gelöscht wurde oder das Mitglied gegangen ist und die Funktion bleibt), `Person gelöscht`, wenn nichts davon bleibt |
| `person_id` | UUID? | Person der Helferkartei |
| `membership_id` | UUID? | genanntes Mitglied oder das, mit dem die Person verbunden ist |
| `role` | Text? | Funktion, z. B. `Thekenchef` |

### SyncFeedbackOut

Ein Feedback-Eintrag des Kontos, das abgleicht (#620), ohne Fotos und zusammengeführte Einträge: Fotos kommen in `documents` mit `feedback_id` (nur wenn das Konto den Eintrag sehen darf), ein zusammengeführter Eintrag nennt sein Ziel in `merged_into_id`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id`, `project_id` | UUID | Eintrag und Projekt |
| `client_id` | UUID? | Id, die die App gewählt hat |
| `text` | Text | Der Eintrag |
| `category`, `importance`, `status`, `phase` | wie in [FeedbackOut](#feedbackout)? | |
| `package_id`, `task_id`, `shift_id` | UUID? | Verknüpfungen |
| `merged_into_id` | UUID? | Eintrag, in den dieser aufging |
| `author_name` | Text? | Wer ihn notiert hat |
| `noted_at` | Zeitpunkt | Wann notiert |
| `applied_template_id`, `applied_at`, `applied_change_summary` | wie in [FeedbackOut](#feedbackout)? | Änderung der Vorlage aus dem Eintrag |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### MyChecklistItemOut

Ein Checklistenpunkt des Mitglieds. Alle Felder von [ChecklistItemOut](#checklistitemout) (`id`, `checklist_id`, `title`, `position`, `at_time`, `assignee_membership_id`, `assignee_name`, `checked`, `checked_at`, `checked_by_name`), dazu:

| Feld | Typ | Bedeutung |
|---|---|---|
| `checklist_name` | Text | Name der Checkliste |
| `project_id` | UUID | Projekt |
| `project_name` | Text | Name des Projekts |

### MyShiftOut

Eine Schicht oder Zuständigkeit des Mitglieds im Schichtplan (#541), nur zum Lesen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `project_id` | UUID | Projekt |
| `project_name` | Text | Name des Projekts |
| `day` | Datum | Tag des Plans |
| `kind` | Text | `shift` für einen Platz in einer Schicht, sonst die Zuständigkeit: `lead`, `first` oder `last` |
| `title` | Text | Bereich der Schicht oder Name der Zuständigkeit, wie auf der Seite |
| `time_text` | Text? | Zeit der Schicht (die eigene, falls gesetzt), bei einer Zuständigkeit `null` |
| `shift_id` | UUID? | die Schicht, `null` bei einer Zuständigkeit |
| `tentative` | Wahrheitswert | als „vorläufig“ eingeteilt |

### ShiftDayKind

Art eines Tages im Schichtplan.

| Wert | Bedeutung |
|---|---|
| `setup` | Aufbau |
| `event` | Veranstaltung |
| `teardown` | Abbau |

### SheetFormat

Papierformat der Infozettel (Query `format`).

| Wert | Bedeutung |
|---|---|
| `a5` | A5, zwei Blätter auf A4 quer mit Schnittmarken (Standard) |
| `a4` | A4, eines je Seite |

### ShiftRoleKind

Art einer Zuständigkeit an einem Tag.

| Wert | Bedeutung |
|---|---|
| `lead` | verantwortlich für einen Bereich |
| `first` | Erster |
| `last` | Letzter |

### ShiftFiguresOut

Gezählte Plätze (#541).

| Feld | Typ | Bedeutung |
|---|---|---|
| `needed` | Zahl | gebrauchte Plätze |
| `firm` | Zahl | Plätze, die Personen fest besetzen |
| `tentative` | Zahl | Plätze, die Personen „vorläufig“ besetzen |
| `placeholders` | Zahl | Plätze, die Platzhalter einer Gruppe halten |
| `open` | Zahl | noch freie Plätze |
| `over` | Zahl | Plätze, die über den Bedarf hinaus besetzt sind |
| `shifts` | Zahl | Zahl der gezählten Schichten |

### ShiftDayOut

Ein Tag des Schichtplans.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `day` | Datum | Tag |
| `kind` | [ShiftDayKind](#shiftdaykind) | Aufbau, Veranstaltung oder Abbau |
| `title` | Text? | Titel des Tages |

### ShiftAreaOut

Ein Bereich des Schichtplans, zum Beispiel Kasse oder Spülen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `name` | Text | Name |
| `position` | Zahl | Stelle in der Reihenfolge der Spalten |
| `color` | Text? | `blau`, `orange`, `gruen`, `akzent` oder `null` |
| `location` | Text? | Ort auf den Infozetteln (#607), `null` für den Ort des Projekts |
| `hint` | Text? | Hinweis auf den Infozetteln, z. B. „Eingang über den Hof“ |

### ShiftAssignmentOut

Ein besetzter Platz: eine Person der Kartei oder ein Platzhalter.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Einteilung |
| `person_id` | UUID? | Person der Kartei, `null` bei einem Platzhalter oder einer inzwischen gelöschten Person |
| `name` | Text | Name der Person oder des Platzhalters, „Person gelöscht“ nach dem Löschen |
| `kind` | Text | `person`, `placeholder` oder `deleted` |
| `placeholder` | Text? | Name der Gruppe, für die ein Platzhalter steht |
| `places` | Zahl | belegte Plätze, mehr als 1 nur bei einem Platzhalter |
| `start_time` | Uhrzeit? | eigener Beginn innerhalb der Schicht, `null` für die ganze Schicht |
| `end_time` | Uhrzeit? | eigenes Ende innerhalb der Schicht, `null` für die ganze Schicht |
| `tentative` | Wahrheitswert | als „vorläufig“ eingeteilt (die Oberfläche zeigt ein „?“) |

### ShiftOut

Eine Schicht eines Bereichs an einem Tag mit ihren Plätzen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `day_id` | UUID | Tag |
| `area_id` | UUID | Bereich |
| `start_time` | Uhrzeit | Beginn |
| `end_time` | Uhrzeit? | Ende; früher als der Beginn heißt am nächsten Tag, `null` bei `until_close` |
| `until_close` | Wahrheitswert | dauert „bis Schluss“ |
| `needed` | Zahl | gebrauchte Plätze |
| `label` | Text? | Name der Schicht, zum Beispiel „Aufbau Zelt“ |
| `version` | Zahl | bei Änderungen zurücksenden, eine andere ergibt `409` |
| `assignments` | Liste von [ShiftAssignmentOut](#shiftassignmentout) | besetzte Plätze |
| `figures` | [ShiftFiguresOut](#shiftfiguresout) | Zahlen dieser Schicht |

### ShiftRoleOut

Eine Zuständigkeit eines Tages: verantwortlich für einen Bereich, Erster oder Letzter.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `day_id` | UUID | Tag |
| `area_id` | UUID? | Bereich, `null` für die ganze Veranstaltung |
| `kind` | [ShiftRoleKind](#shiftrolekind) | `lead` (verantwortlich), `first` oder `last` |
| `person_id` | UUID? | Person der Kartei |
| `membership_id` | UUID? | Mitglied |
| `name` | Text? | Name der Person oder des Mitglieds, `null` solange offen |
| `role` | Text? | Funktion, zum Beispiel „Thekenchef“ |

### ShiftSummaryOut

Zahlen des Plans insgesamt, je Tag und je Bereich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `total` | [ShiftFiguresOut](#shiftfiguresout) | insgesamt |
| `by_day` | Objekt | Zahlen je Id eines Tages, Werte [ShiftFiguresOut](#shiftfiguresout) |
| `by_area` | Objekt | Zahlen je Id eines Bereichs, Werte [ShiftFiguresOut](#shiftfiguresout) |

### ShiftPlanOut

Der ganze Schichtplan eines Projekts, Antwort von `GET …/projects/{project_id}/shift-plan`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `project_id` | UUID | Projekt |
| `days` | Liste von [ShiftDayOut](#shiftdayout) | Tage |
| `areas` | Liste von [ShiftAreaOut](#shiftareaout) | Bereiche |
| `shifts` | Liste von [ShiftOut](#shiftout) | Schichten nach Tag und Beginn |
| `roles` | Liste von [ShiftRoleOut](#shiftroleout) | Zuständigkeiten |
| `summary` | [ShiftSummaryOut](#shiftsummaryout) | Zahlen |

### ShiftDutyOut

Eine Schicht oder Zuständigkeit einer Person.

| Feld | Typ | Bedeutung |
|---|---|---|
| `day` | Datum | Tag |
| `title` | Text | Bereich der Schicht oder Name der Zuständigkeit |
| `time_text` | Text? | Zeit, die eigene falls gesetzt, bei einer Zuständigkeit `null` |
| `shift_id` | UUID? | die Schicht, `null` bei einer Zuständigkeit |
| `shift_role_id` | UUID? | die Zuständigkeit, `null` bei einer Schicht |
| `tentative` | Wahrheitswert | als „vorläufig“ eingeteilt |
| `overlaps` | Wahrheitswert | überschneidet sich mit einer anderen Schicht derselben Person in diesem Projekt |
| `overlaps_elsewhere` | Liste von [ShiftElsewhereOut](#shiftelsewhereout) | Schichten derselben Person zur selben Zeit in anderen Projekten der Gruppe, die nicht abgeschlossen oder abgesagt sind, nach Beginn; leer bei einer Zuständigkeit |

### ShiftElsewhereOut

Eine Schicht derselben Person zur selben Zeit in einem anderen Projekt der Gruppe.

| Feld | Typ | Bedeutung |
|---|---|---|
| `project_id` | UUID | das andere Projekt |
| `project_name` | Text | Name des anderen Projekts |
| `shift_id` | UUID | die Schicht dort |
| `day` | Datum | Tag der Schicht |
| `title` | Text | Bereich der Schicht, mit ihrer Bezeichnung |
| `time_text` | Text | Zeit, die eigene falls gesetzt |
| `tentative` | Wahrheitswert | dort nur als „vorläufig“ eingeteilt (#1260) |

### PersonShiftElsewhereOut

Eine Schicht einer Person in einem anderen offenen Projekt der Gruppe mit ihrer Zeitspanne, Antwort von `GET …/projects/{project_id}/shift-plan/elsewhere`. Tage und Uhrzeiten in Ortszeit.

| Feld | Typ | Bedeutung |
|---|---|---|
| `project_id` | UUID | das andere Projekt |
| `project_name` | Text | Name des anderen Projekts |
| `shift_id` | UUID | die Schicht dort |
| `day` | Datum | Tag der Schicht |
| `title` | Text | Bereich der Schicht, mit ihrer Bezeichnung |
| `time_text` | Text | Zeit, die eigene falls gesetzt |
| `tentative` | Wahrheitswert | dort nur als „vorläufig“ eingeteilt (#1260) |
| `person_id` | UUID | Person der Kartei |
| `starts_on` | Datum | Tag, an dem die Person beginnt; nach Mitternacht der Tag nach `day` |
| `start_time` | Uhrzeit | Beginn der Person, der eigene falls gesetzt |
| `ends_on` | Datum | Tag, an dem die Person aufhört |
| `end_time` | Uhrzeit | Ende der Person, das eigene falls gesetzt; „bis Schluss“ zählt bis 03:00 am Folgetag |

### ShiftPersonOut

Eine Person des Plans mit ihren Schichten und Zuständigkeiten.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Name |
| `person_id` | UUID? | Person der Kartei, `null` bei einem Mitglied |
| `shifts` | Zahl | Zahl der Schichten, Zuständigkeiten nicht mitgezählt |
| `duties` | Liste von [ShiftDutyOut](#shiftdutyout) | Schichten und Zuständigkeiten |

### ShiftDayInput

Body von `POST …/projects/{project_id}/shift-days`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `day` | Datum | ja | Tag |
| `kind` | [ShiftDayKind](#shiftdaykind) | nein | Standard `event` |
| `title` | Text? | nein | Titel |

### ShiftDayPatch

Body von `PATCH …/shift-days/{shift_day_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `day` | Datum | Tag |
| `kind` | [ShiftDayKind](#shiftdaykind) | Art |
| `title` | Text? | Titel |

### ShiftAreaInput

Body von `POST …/projects/{project_id}/shift-areas`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | ja | Name, im Plan eindeutig |
| `position` | Zahl? | nein | Stelle, 0 bis 999, ohne Angabe zuletzt |
| `color` | Text? | nein | `blau`, `orange`, `gruen` oder `akzent` |
| `location` | Text? | nein | Ort auf den Infozetteln, höchstens 200 Zeichen; ohne Angabe steht der Ort des Projekts dort |
| `hint` | Text? | nein | Hinweis auf den Infozetteln, höchstens 500 Zeichen |

### ShiftAreaPatch

Body von `PATCH …/shift-areas/{shift_area_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Name |
| `position` | Zahl | Stelle, 0 bis 999 |
| `color` | Text? | Farbe wie beim Anlegen |
| `location` | Text? | Ort auf den Infozetteln, `null` leert |
| `hint` | Text? | Hinweis auf den Infozetteln, `null` leert |

### InfoSheetFields

Inhalt des Infozettels für Helfer (#607) und Body von `PUT …/projects/{project_id}/info-sheet`. Alle Felder sind optional; was fehlt, wird leer gespeichert, die Schalter sind dann an.

| Feld | Typ | Bedeutung |
|---|---|---|
| `intro` | Text? | Begrüßung oben auf der Vorderseite, höchstens 2000 Zeichen |
| `plan_note` | Text? | Hinweis „Zum Einteilungsplan“, höchstens 2000 Zeichen |
| `work_note` | Text? | Hinweis zu Auf- und Abbau und Verpflegung, höchstens 2000 Zeichen |
| `closing` | Text? | Dank und Absender, höchstens 2000 Zeichen |
| `contact_name` | Text? | Wen man fragen kann, unter „Fragen?“ |
| `contact_phone` | Text? | Telefonnummer des Ansprechpartners, die einzige auf dem Blatt; nur Ziffern, Leerzeichen und `+ ( ) / . -`, höchstens 50 Zeichen, braucht `contact_name` |
| `image_id` | UUID? | Foto aus den Dokumenten des Projekts (PNG, JPEG oder WebP), kein Foto aus dem Feedback |
| `show_setup_days` | Bool | Tabelle der Auf- und Abbautage, Standard `true` |
| `show_team` | Bool | „Wer ist dabei?“ je Schicht, Standard `true` |
| `show_pledges` | Bool | Zusagen der Mitbringliste, Standard `true` |
| `show_tentative` | Bool | als „vorläufig“ markierte Schichten; sonst weggelassen, Standard `true` |

In den vier Texten gelten die Platzhalter `{vorname}`, `{name}`, `{fest}`, `{verein}` und `{datum}`.

### InfoSheetOut

Antwort von `GET`, `PUT` und `DELETE …/projects/{project_id}/info-sheet`: alle Felder von [InfoSheetFields](#infosheetfields) und

| Feld | Typ | Bedeutung |
|---|---|---|
| `project_id` | UUID | Projekt |
| `own` | Bool | `false`, solange das Projekt die Texte der Druckvorlage der Gruppe nutzt |

### PrintTemplateOut

Die Standardtexte einer Gruppe für eine Art von Blatt, Antwort von `GET …/print-templates` (als Liste), `PUT` und `DELETE …/print-templates/{print_kind}`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | Schlüssel der Art, zum Beispiel `info_sheet` (der Wert für `{print_kind}`) |
| `label` | Text | Name der Art, in der Sprache der Anfrage |
| `description` | Text | kurze Beschreibung, wofür die Art gedruckt wird |
| `own` | Bool | `false`, solange die eingebauten Texte gelten |
| `max_length` | Zahl | höchste Zeichenzahl eines Textes (2000) |
| `fields` | Liste von [PrintTextFieldOut](#printtextfieldout) | die Texte der Art |

### PrintTextFieldOut

Ein Text einer Art von Blatt, in [PrintTemplateOut](#printtemplateout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | Schlüssel des Textes, zum Beispiel `intro`; derselbe Schlüssel steht im Body von `PUT` |
| `label` | Text | Name des Textes |
| `builtin` | Text | eingebauter Text, in der Sprache der Anfrage |
| `value` | Text? | Text, der gilt; `null`, wenn er leer gespeichert wurde (entfällt auf dem Blatt) |

### PrintTemplateIn

Body von `PUT …/print-templates/{print_kind}`. Ersetzt alles.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `texts` | Objekt Schlüssel zu Text | ja | Text je Schlüssel aus `fields`, höchstens `max_length` Zeichen; weggelassene Schlüssel und `null` werden leer gespeichert, unbekannte Schlüssel ignoriert. Es gelten die Platzhalter wie beim Infozettel |

### ShiftCreateInput

Body von `POST …/projects/{project_id}/shift-plan/shifts`. Zeiten liegen auf Viertelstunden.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `day_id` | UUID | ja | Tag des Projekts |
| `area_id` | UUID | ja | Bereich des Projekts |
| `start_time` | Uhrzeit | ja | Beginn |
| `end_time` | Uhrzeit? | nein | Ende; früher als der Beginn heißt am nächsten Tag |
| `until_close` | Wahrheitswert | nein | Standard `false`: „bis Schluss“, dann ohne `end_time` |
| `needed` | Zahl | nein | gebrauchte Plätze, Standard 1, mindestens 1 |
| `label` | Text? | nein | Name der Schicht |

### ShiftPatch

Body von `PATCH …/shifts/{shift_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `day_id` | UUID | Tag |
| `area_id` | UUID | Bereich |
| `start_time` | Uhrzeit | Beginn |
| `end_time` | Uhrzeit? | Ende |
| `until_close` | Wahrheitswert | „bis Schluss“; `true` ohne gesendetes `end_time` leert das Ende |
| `needed` | Zahl | gebrauchte Plätze, mindestens 1 |
| `label` | Text? | Name |
| `version` | Zahl | gelesene Version; eine andere ergibt `409`, ohne Angabe entfällt die Prüfung |

### ShiftAssignmentInput

Body von `POST …/shifts/{shift_id}/assignments`. Entweder `person_id` oder `placeholder`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `person_id` | UUID? | nein | Person der Kartei |
| `placeholder` | Text? | nein | Gruppe, für die ein Platzhalter steht |
| `places` | Zahl | nein | Plätze eines Platzhalters, Standard 1, mindestens 1 |
| `start_time` | Uhrzeit? | nein | eigener Beginn innerhalb der Schicht |
| `end_time` | Uhrzeit? | nein | eigenes Ende innerhalb der Schicht |
| `tentative` | Wahrheitswert | nein | Standard `false`: „vorläufig“ |
| `version` | Zahl? | nein | gelesene Version der Schicht; eine andere ergibt `409` |

### ShiftAssignmentPatch

Body von `PATCH …/shift-assignments/{shift_assignment_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `placeholder` | Text? | Gruppe des Platzhalters |
| `places` | Zahl | Plätze eines Platzhalters, mindestens 1 |
| `start_time` | Uhrzeit? | eigener Beginn |
| `end_time` | Uhrzeit? | eigenes Ende |
| `tentative` | Wahrheitswert | „vorläufig“ |
| `version` | Zahl | gelesene Version der Schicht; eine andere ergibt `409` |

### ShiftRoleInput

Body von `POST …/projects/{project_id}/shift-roles`. Person und Mitglied schließen sich aus; ohne beide steht nur die Funktion in `role`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `day_id` | UUID | ja | Tag |
| `kind` | [ShiftRoleKind](#shiftrolekind) | nein | Standard `lead` |
| `area_id` | UUID? | nein | Bereich, Pflicht bei `lead` |
| `person_id` | UUID? | nein | Person der Kartei |
| `membership_id` | UUID? | nein | Mitglied |
| `role` | Text? | nein | Funktion, zum Beispiel „Thekenchef“ |

### BringFiguresOut

Gezählte Stücke einer Kategorie, eines Tages oder der ganzen Mitbringliste (#544).

| Feld | Typ | Bedeutung |
|---|---|---|
| `needed` | Zahl | Bedarf, `0` ohne Ziel |
| `firm` | Zahl | fest zugesagte Stücke |
| `tentative` | Zahl | als „unsicher“ zugesagte Stücke, zählen nicht zum Bedarf |
| `missing` | Zahl | fehlende Stücke; je Tag die Summe der Kategorien |
| `surplus` | Zahl | fest zugesagte Stücke über dem Bedarf, nur bei Kategorien mit Bedarf |
| `pledges` | Zahl | Zahl der Zusagen |

### BringPledgeOut

Eine Zusage der Mitbringliste: wer was mitbringt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `category_id` | UUID | Kategorie |
| `name` | Text | Name der Person aus der Kartei, der frei eingetragene Name oder „Person gelöscht“ |
| `person_id` | UUID? | Person der Helferkartei, `null` bei einem Namen oder einer gelöschten Person |
| `variety` | Text? | Sorte, zum Beispiel „Käsekuchen“ |
| `quantity` | Zahl | Anzahl, 1 bis 99 |
| `hint` | Text? | Hinweis, zum Beispiel „glutenfrei“ oder „für Kinder“ |
| `tentative` | Bool | „unsicher“, das „?“ hinter dem Namen |
| `slip_numbers` | Liste von Zahlen | Nummern ihrer Zettel, eine je Stück, beim ersten Druck vergeben und danach unverändert, vorher leer |

### BringCategoryOut

Eine Kategorie eines Tages mit Zusagen und Zahlen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `day_id` | UUID | Tag des Schichtplans |
| `day` | Datum | Datum des Tages |
| `name` | Text | Name, zum Beispiel „Kuchen“ |
| `needed` | Zahl | Bedarf, `0` ohne Ziel |
| `position` | Zahl | Stelle in der Reihenfolge des Tages |
| `slip_template_id` | UUID? | Zettelvorlage der Gruppe, `null` ohne |
| `drop_off_place` | Text? | Abgabeort, für `{ort}` |
| `drop_off_time` | Uhrzeit? | Abgabe ab (`HH:MM`), für `{uhrzeit}` |
| `next_slip_number` | Zahl | Nummer, die der nächste Zettel der Kategorie bekommt |
| `figures` | [BringFiguresOut](#bringfiguresout) | Zahlen |
| `pledges` | Liste von [BringPledgeOut](#bringpledgeout) | Zusagen, feste vor unsicheren, nach Name |
| `last_year` | [BringFiguresOut](#bringfiguresout)? | Zahlen der gleichnamigen Kategorie am selben Tag des Vorgängerprojekts, `null` ohne |

### BringDayOut

Ein Tag des Schichtplans mit seinen Kategorien.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Tages |
| `day` | Datum | Tag |
| `kind` | [ShiftDayKind](#shiftdaykind) | Aufbau, Veranstaltung oder Abbau |
| `title` | Text? | Titel des Tages |
| `figures` | [BringFiguresOut](#bringfiguresout) | Summen der Kategorien des Tages |
| `categories` | Liste von [BringCategoryOut](#bringcategoryout) | Kategorien in ihrer Reihenfolge |

### BringListOut

Die Mitbringliste eines Projekts, Antwort von `GET …/projects/{project_id}/bring-list`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `project_id` | UUID | Projekt |
| `previous_project_id` | UUID? | Vorgängerprojekt („Vorjahr“), aus dem `last_year` stammt, `null` ohne |
| `figures` | [BringFiguresOut](#bringfiguresout) | Summen aller Kategorien |
| `days` | Liste von [BringDayOut](#bringdayout) | alle Tage des Schichtplans nach Datum, auch ohne Kategorien |

### BringCategoryInput

Body von `POST …/projects/{project_id}/bring-categories`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `day_id` | UUID | ja | Tag des Schichtplans des Projekts |
| `name` | Text | ja | 1 bis 200 Zeichen, je Tag eindeutig |
| `needed` | Zahl | nein | Bedarf 0 bis 999, Standard `0` |
| `position` | Zahl? | nein | Stelle 0 bis 999, leer ans Ende |
| `slip_template_id` | UUID? | nein | Zettelvorlage der Gruppe, eine fremde ergibt `422` |
| `drop_off_place` | Text? | nein | Abgabeort, höchstens 200 Zeichen |
| `drop_off_time` | Uhrzeit? | nein | Abgabe ab, auf einer Viertelstunde (`HH:MM`), sonst `422` |

### BringCategoryPatch

Body von `PATCH …/bring-categories/{bring_category_id}`, nur gesendete Felder ändern sich.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `day_id` | UUID | nein | anderer Tag desselben Projekts |
| `name` | Text | nein | 1 bis 200 Zeichen |
| `needed` | Zahl | nein | 0 bis 999 |
| `position` | Zahl | nein | 0 bis 999; fehlt sie, bleibt der Platz (kein `null`), an einem neuen Tag kommt die Kategorie ans Ende |
| `slip_template_id` | UUID? | nein | andere Zettelvorlage, `null` entfernt sie |
| `drop_off_place` | Text? | nein | Abgabeort, höchstens 200 Zeichen, `null` leert ihn |
| `drop_off_time` | Uhrzeit? | nein | Abgabe ab auf einer Viertelstunde, `null` leert sie |

### BringPledgeInput

Body von `POST …/bring-categories/{bring_category_id}/pledges`. Eine Person der Kartei oder ein Name ist Pflicht; mit Person fällt der Name weg.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `person_id` | UUID? | nein | Person der Helferkartei |
| `name` | Text? | nein | Name ohne Person, höchstens 200 Zeichen |
| `variety` | Text? | nein | Sorte, höchstens 200 Zeichen |
| `quantity` | Zahl | nein | 1 bis 99, Standard `1` |
| `hint` | Text? | nein | Hinweis, höchstens 200 Zeichen |
| `tentative` | Bool | nein | „unsicher“, Standard `false` |

### BringPledgePatch

Body von `PATCH …/bring-pledges/{bring_pledge_id}`, nur gesendete Felder ändern sich. `name` ohne `person_id` löst die Person.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `person_id` | UUID? | nein | Person der Helferkartei |
| `name` | Text | nein | Name ohne Person |
| `variety` | Text? | nein | Sorte |
| `quantity` | Zahl | nein | 1 bis 99 |
| `hint` | Text? | nein | Hinweis |
| `tentative` | Bool | nein | „unsicher“ |

### SlipIngredient

Eine Zutat auf der Rückseite eines Zettels zum Abhaken.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Name, höchstens 60 Zeichen, zum Beispiel „Mehl“ |
| `variety` | Bool | danach folgt eine Zeile „Sorte“, Standard `false` |

### SlipTemplateOut

Eine Zettelvorlage der Gruppe (#608).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `name` | Text | Name in den Listen, zum Beispiel „Kuchen“ |
| `title` | Text? | Überschrift der Vorderseite |
| `body` | Text? | Text der Vorderseite mit den Platzhaltern `{vorname}`, `{fest}`, `{tag}`, `{ort}`, `{uhrzeit}`, `{verein}` |
| `ingredients` | Liste von [SlipIngredient](#slipingredient) | Zutaten der Rückseite |
| `has_image` | Bool | ob ein Bild gesetzt ist, abrufbar unter `…/image` |

### SlipTemplateInput

Body von `POST …/bring-slip-templates`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | ja | höchstens 200 Zeichen, je Gruppe eindeutig |
| `title` | Text? | nein | Überschrift, höchstens 200 Zeichen |
| `body` | Text? | nein | Text, höchstens 2000 Zeichen |
| `ingredients` | Liste von [SlipIngredient](#slipingredient) | nein | höchstens 40, Standard leer |

### SlipTemplatePatch

Body von `PATCH …/bring-slip-templates/{slip_template_id}`, nur gesendete Felder ändern sich.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | nein | höchstens 200 Zeichen, nicht `null` |
| `title` | Text? | nein | Überschrift, `null` leert sie |
| `body` | Text? | nein | Text, `null` leert ihn |
| `ingredients` | Liste von [SlipIngredient](#slipingredient) | nein | ersetzt die Liste, höchstens 40 |

### MyStatusInput

Body von `POST /g/{slug}/organisation/mine/{task_id}/status`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `status` | [TaskStatus](#taskstatus) | ja | `open`, `in_progress` oder `done`; `dropped` antwortet mit `422` |

### ChecklistItemOut

Ein Punkt einer Checkliste (#447).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `checklist_id` | UUID | Checkliste |
| `title` | Text | Titel |
| `position` | Zahl | Platz in der Liste ab 0 |
| `at_time` | Uhrzeit? | Uhrzeit `HH:MM` auf einer Viertelstunde, `null` ohne |
| `assignee_membership_id` | UUID? | zuständiges Mitglied |
| `assignee_name` | Text? | Name des Zuständigen, Mitglied oder Freitext |
| `checked` | Bool | abgehakt |
| `checked_at` | Zeitpunkt? | wann abgehakt, `null` solange offen |
| `checked_by_name` | Text? | wer abgehakt hat, `null` solange offen |

### ChecklistOut

Eine Checkliste eines Projekts mit ihren Punkten.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `project_id` | UUID | Projekt |
| `package_id` | UUID? | Arbeitspaket, `null` für das Projekt |
| `name` | Text | Name |
| `position` | Zahl | Platz unter den Listen des Projekts ab 0 |
| `checked` | Zahl | abgehakte Punkte |
| `total` | Zahl | alle Punkte |
| `items` | Liste von [ChecklistItemOut](#checklistitemout) | Punkte in ihrer Reihenfolge |

### ChecklistItemInput

Ein neuer Punkt, Body von `POST …/checklists/{checklist_id}/items` und Element von `items` in [ChecklistInput](#checklistinput).

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `title` | Text | ja | 1 bis 200 Zeichen |
| `at_time` | Uhrzeit? | nein | `HH:MM` auf einer Viertelstunde |
| `assignee_membership_id` | UUID? | nein | zuständiges Mitglied der Gruppe |
| `assignee_name` | Text? | nein | Name ohne Konto, höchstens 200 Zeichen, falls kein Mitglied |

### ChecklistItemPatch

Body von `PATCH /g/{slug}/organisation/checklist-items/{checklist_item_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `title` | Text | neuer Titel, kein `null` |
| `at_time` | Uhrzeit? | neue Uhrzeit, `null` entfernt sie |
| `assignee_membership_id` | UUID? | anderes Mitglied, `null` entfernt es |
| `assignee_name` | Text? | anderer Name, `null` entfernt ihn |
| `position` | Zahl | neuer Platz ab 0, kein `null` |

### ChecklistInput

Body von `POST /g/{slug}/organisation/projects/{project_id}/checklists`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | ja | 1 bis 200 Zeichen |
| `package_id` | UUID? | nein | Paket desselben Projekts |
| `items` | Liste von [ChecklistItemInput](#checklistiteminput) | nein | Punkte in ihrer Reihenfolge, höchstens 500, Standard leer |

### ChecklistPatch

Body von `PATCH /g/{slug}/organisation/checklists/{checklist_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | neuer Name, kein `null` |
| `package_id` | UUID? | anderes Paket des Projekts, `null` ohne |
| `position` | Zahl | neuer Platz im Projekt ab 0, kein `null` |

### CheckInput

Body der Routen `…/check`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `checked` | Bool | nein | `true` (Standard) hakt ab, `false` nimmt den Haken zurück |

### ProjectNoteOut

Eine Notiz eines Projekts (#449), nicht zu verwechseln mit der Notiz an einer Aufgabe ([`NoteOut`](#noteout)).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `project_id` | UUID | Projekt |
| `package_id` | UUID? | Arbeitspaket, `null` für das Projekt |
| `title` | Text | Titel |
| `body` | Text? | Klartext: Leerzeilen trennen Absätze, `# ` am Zeilenanfang ist eine Überschrift |
| `noted_on` | Datum | Tag, um den es in der Notiz geht |
| `author_name` | Text? | wer sie geschrieben hat, `null` wenn unbekannt |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### ProjectNoteInput

Body von `POST /g/{slug}/organisation/projects/{project_id}/notes`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `title` | Text | ja | 1 bis 200 Zeichen |
| `body` | Text? | nein | Klartext mit Überschriften, höchstens 40000 Zeichen |
| `noted_on` | Datum? | nein | Tag der Notiz, leer heißt heute |
| `package_id` | UUID? | nein | Arbeitspaket desselben Projekts |

### ProjectNotePatch

Body von `PATCH /g/{slug}/organisation/notes/{note_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `title` | Text | neuer Titel, kein `null` |
| `body` | Text? | neuer Text, `null` entfernt ihn |
| `noted_on` | Datum | neuer Tag, kein `null` |
| `package_id` | UUID? | anderes Paket des Projekts, `null` ohne |

### ReviewOut

Der Rückblick eines Projekts (#449).

| Feld | Typ | Bedeutung |
|---|---|---|
| `project_id` | UUID | Projekt |
| `text` | Text? | Klartext mit Überschriften, `null` ohne Rückblick |
| `updated_at` | Zeitpunkt? | wann zuletzt geschrieben, `null` ohne Rückblick |
| `updated_by_name` | Text? | wer zuletzt geschrieben hat |

### ReviewInput

Body von `PUT /g/{slug}/organisation/projects/{project_id}/review`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `text` | Text? | nein | Klartext mit Überschriften, höchstens 40000 Zeichen. Leer oder `null` entfernt den Rückblick |

### DocumentOut

Ein Dokument oder Foto eines Projekts (#449).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `project_id` | UUID | Projekt |
| `task_id` | UUID? | Aufgabe desselben Projekts, `null` ohne |
| `feedback_id` | UUID? | Feedback-Eintrag, zu dem das Foto gehört (#620), `null` ohne; so ein Foto sehen nur Verfasser und Auswertende des Eintrags |
| `kind` | [AttachmentKind](#attachmentkind) | `photo` oder `document` |
| `title` | Text? | Titel, `null` ohne (dann zeigt die App den Dateinamen) |
| `filename` | Text | Name beim Herunterladen |
| `content_type` | Text | Medientyp der gespeicherten Datei |
| `size_bytes` | Zahl | Größe der gespeicherten Datei |
| `sha256` | Text | Prüfsumme der gespeicherten Datei, hexadezimal |
| `file_path` | Text | Pfad zur Datei (`…/documents/{id}/file`), beantwortet `Range` |
| `preview_path` | Text? | Pfad zur JPEG-Vorschau, `null` ohne Vorschau |
| `created_at` | Zeitpunkt | hochgeladen |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### DocumentPatch

Body von `PATCH /g/{slug}/organisation/documents/{document_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `title` | Text? | neuer Titel, höchstens 200 Zeichen, leer oder `null` entfernt ihn |
| `task_id` | UUID? | Aufgabe desselben Projekts, `null` löst die Aufgabe |

### CashRegisterStatus

`open` (offen) oder `closed` (abgeschlossen).

### CashCountKind

`float` (Wechselgeld am Anfang), `skim` (zwischendurch abgeschöpft) oder `final` (Endstand).

### CashRegisterOut

Eine Kasse einer Veranstaltung mit ihren Zahlen (#698).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id`, `project_id` | UUID | Kasse und ihr Projekt |
| `project_name`, `name` | Text | Name des Projekts und der Kasse |
| `status` | [CashRegisterStatus](#cashregisterstatus) | Stand |
| `area_id` | UUID? | Bereich im Schichtplan |
| `area_name` | Text | Sein Name, leer ohne |
| `money_account_id` | UUID? | Geldkonto der Buchhaltung, auf das das Geld kommt |
| `people` | Liste von [CashPersonOut](#cashpersonout) | Wer zuständig ist |
| `lines` | Liste von [CashLineOut](#cashlineout) | Arten von Einnahmen, mindestens eine |
| `counts` | Liste von [CashCountOut](#cashcountout) | Zählungen |
| `expenses` | Liste von [CashExpenseOut](#cashexpenseout) | Bar bezahlte Ausgaben |
| `confirmations` | Liste von [CashConfirmationOut](#cashconfirmationout) | Wer bestätigt hat, jede Änderung leert die Liste |
| `start` | Dezimalzahl als Text | Wechselgeld |
| `counted` | Dezimalzahl als Text | Abschöpfungen und Endstand |
| `paid` | Dezimalzahl als Text | Summe der Ausgaben |
| `earned` | Dezimalzahl als Text | `counted` ohne `start`, negativ, wenn die Kasse Geld gekostet hat |
| `income` | Dezimalzahl als Text | Einnahmen: `earned` und `paid` |
| `split_basis` | Text? | Grundlage der Aufteilung |
| `missing` | Text? | Was vor dem Bestätigen fehlt: `count` (Endstand), `negative` (weniger gezählt als Wechselgeld abzüglich Ausgaben) oder `split` (Aufteilung), sonst `null` |
| `can_manage` | Bool | Der Aufrufende darf sie einrichten und wieder öffnen |
| `can_confirm` | Bool | Der Aufrufende kann jetzt bestätigen |
| `confirmed` | Bool | Der Aufrufende hat schon bestätigt |
| `closed_at` | Zeitpunkt? | Wann abgeschlossen |
| `sheet` | [CashFileOut](#cashfileout)? | Gespeicherte Abrechnung, `null` solange die Kasse offen ist |
| `version` | Zahl | Zählt die Änderungen, geht mit der nächsten zurück |

### CashPersonOut

Jemand, der für eine Kasse zuständig ist oder gezählt hat.

| Feld | Typ | Bedeutung |
|---|---|---|
| `membership_id` | UUID? | Mitgliedschaft, `null` bei einem frei eingetragenen Namen |
| `name` | Text | Name |

### CashLineOut

Eine Art von Einnahmen einer Kasse. Konto, Bereich und Steuerschlüssel sind Vorschläge für die Buchhaltung.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `text` | Text | Bezeichnung, z. B. „Speisen“ |
| `ledger_account_id` | UUID? | Sachkonto |
| `sphere` | [Sphere](#sphere)? | Steuerlicher Bereich |
| `tax_key` | [TaxKey](#taxkey)? | Steuerschlüssel |
| `share` | Dezimalzahl als Text? | Anteil an den Einnahmen, `null` vor dem Aufteilen; eine einzige Zeile bekommt alles |

### CashCountOut

Eine Zählung.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `client_id` | UUID? | Id, die die App beim Erfassen vergeben hat |
| `kind` | [CashCountKind](#cashcountkind) | Art |
| `pieces` | Objekt | Anzahl je Schein und Münze, Schlüssel ist der Wert in Cent (`"5000": 3` sind drei 50-€-Scheine); leer, wenn nur die Summe des Wechselgelds eingetragen oder nichts übrig ist |
| `amount` | Dezimalzahl als Text | Summe |
| `counted_at` | Zeitpunkt | Wann gezählt |
| `people` | Liste von [CashPersonOut](#cashpersonout) | Wer gezählt hat |
| `note` | Text? | Notiz |

### CashExpenseOut

Etwas, das aus der Kasse bezahlt wurde.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `client_id` | UUID? | Id, die die App beim Erfassen vergeben hat |
| `text` | Text | Wofür |
| `amount` | Dezimalzahl als Text | Betrag |
| `receipt` | [CashFileOut](#cashfileout)? | Beleg |

### CashConfirmationOut

Ein Mitglied, das die Zahlen bestätigt hat.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Name |
| `counted` | Bool | War an der Zählung beteiligt: hatte gezählt oder eine Zählung eingetragen oder geändert |
| `confirmed_at` | Zeitpunkt | Wann bestätigt |

### CashFileOut

Ein Beleg oder die Abrechnung, zu laden mit `GET …/cash-registers/{cash_register_id}/files/{cash_file_id}`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Datei |
| `filename`, `content_type` | Text | Name und MIME-Typ |
| `size_bytes` | Zahl | Größe |

### CashChoicesOut

Was die Buchhaltung des Vereins für die Einnahmen einer Kasse anbietet.

| Feld | Typ | Bedeutung |
|---|---|---|
| `keeps_books` | Bool | `false` ohne Buchhaltung, dann sind die Listen leer |
| `ledger_accounts`, `money_accounts` | Liste von [CashChoiceOut](#cashchoiceout) | Ertragskonten und Geldkonten |
| `spheres`, `tax_keys` | Liste von [CashKeyOut](#cashkeyout) | Steuerliche Bereiche und Steuerschlüssel für Einnahmen |

### CashChoiceOut

Ein Konto zur Auswahl.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `label` | Text | Nummer und Name |

### CashKeyOut

Ein Bereich oder Steuerschlüssel zur Auswahl.

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | Gespeicherter Wert |
| `label` | Text | Name in der Sprache des Aufrufenden |

### CashPersonInput

Jemand als Mitglied oder mit Namen, genau eines von beiden.

| Feld | Typ | Bedeutung |
|---|---|---|
| `membership_id` | UUID? | Mitgliedschaft der Gruppe |
| `name` | Text? | Für jemanden ohne Konto, höchstens 100 Zeichen |

### CashLineInput

Eine Art von Einnahmen im Body einer Kasse.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID? | Zeile, die sich ändert, weglassen für eine neue |
| `text` | Text | 1 bis 100 Zeichen |
| `ledger_account_id` | UUID? | Sachkonto aus `GET …/cash-choices` |
| `sphere` | [Sphere](#sphere)? | Steuerlicher Bereich |
| `tax_key` | [TaxKey](#taxkey)? | Steuerschlüssel für Einnahmen |

### CashRegisterInput

Body von `POST …/projects/{project_id}/cash-registers`. Nur `name` ist Pflicht.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | 1 bis 100 Zeichen |
| `area_id` | UUID? | Bereich im Schichtplan des Projekts |
| `money_account_id` | UUID? | Geldkonto aus `GET …/cash-choices` |
| `people` | Liste von [CashPersonInput](#cashpersoninput) | Zuständige, höchstens 6 |
| `lines` | Liste von [CashLineInput](#cashlineinput) | Arten von Einnahmen, höchstens 12 |

### CashRegisterUpdate

Body von `PUT …/cash-registers/{cash_register_id}`: die Felder von [CashRegisterInput](#cashregisterinput), dazu `version`. Er beschreibt die ganze Kasse.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | 1 bis 100 Zeichen |
| `area_id` | UUID? | Bereich im Schichtplan des Projekts |
| `money_account_id` | UUID? | Geldkonto aus `GET …/cash-choices` |
| `people` | Liste von [CashPersonInput](#cashpersoninput) | Zuständige, höchstens 6 |
| `lines` | Liste von [CashLineInput](#cashlineinput) | Arten von Einnahmen, höchstens 12 |
| `version` | Zahl | Pflicht: `version`, die die App zuletzt gelesen hat, bei einer älteren `409` |

### CashCountInput

Body von `POST …/cash-registers/{cash_register_id}/counts`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | [CashCountKind](#cashcountkind) | Art, Pflicht |
| `pieces` | Objekt | Anzahl je Wert in Cent: `50000`, `20000`, `10000`, `5000`, `2000`, `1000`, `500`, `200`, `100`, `50`, `20`, `10`, `5`, `2`, `1` |
| `amount` | Dezimalzahl als Text? | Nur ohne `pieces`: die Summe des Wechselgelds (`float`) oder 0, wenn nichts übrig ist; mit `pieces` muss sie zur Summe passen |
| `counted_at` | Zeitpunkt? | Mit Zeitzone, ohne Angabe jetzt |
| `people` | Liste von [CashPersonInput](#cashpersoninput) | Wer gezählt hat, höchstens 6; Pflicht außer bei `float` |
| `note` | Text? | Höchstens 300 Zeichen |
| `client_id` | UUID? | Von der App vergeben, damit ein wiederholtes Senden nichts doppelt anlegt |

### CashCountUpdate

Body von `PUT …/counts/{cash_count_id}`: die Felder von [CashCountInput](#cashcountinput) ohne `client_id`, dazu `version`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | [CashCountKind](#cashcountkind) | Art, Pflicht |
| `pieces` | Objekt | Anzahl je Wert in Cent: `50000`, `20000`, `10000`, `5000`, `2000`, `1000`, `500`, `200`, `100`, `50`, `20`, `10`, `5`, `2`, `1` |
| `amount` | Dezimalzahl als Text? | Nur ohne `pieces`: die Summe des Wechselgelds (`float`) oder 0, wenn nichts übrig ist; mit `pieces` muss sie zur Summe passen |
| `counted_at` | Zeitpunkt? | Mit Zeitzone, ohne Angabe jetzt |
| `people` | Liste von [CashPersonInput](#cashpersoninput) | Wer gezählt hat, höchstens 6; Pflicht außer bei `float` |
| `note` | Text? | Höchstens 300 Zeichen |
| `version` | Zahl | Pflicht: `version`, die die App zuletzt gelesen hat, bei einer älteren `409` |

### CashExpenseInput

Body von `POST …/cash-registers/{cash_register_id}/expenses`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `text` | Text | Wofür, 1 bis 200 Zeichen |
| `amount` | Dezimalzahl als Text | Größer als 0 |
| `client_id` | UUID? | Von der App vergeben, damit ein wiederholtes Senden nichts doppelt anlegt |

### CashExpenseUpdate

Body von `PUT …/expenses/{cash_expense_id}`: die Felder von [CashExpenseInput](#cashexpenseinput) ohne `client_id`, dazu `version`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `text` | Text | Wofür, 1 bis 200 Zeichen |
| `amount` | Dezimalzahl als Text | Größer als 0 |
| `version` | Zahl | Pflicht: `version`, die die App zuletzt gelesen hat, bei einer älteren `409` |

### CashShareInput

Der Anteil einer Zeile an den Einnahmen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `line_id` | UUID | Zeile der Kasse |
| `amount` | Dezimalzahl als Text | Anteil, 0 oder mehr |

### CashSplitInput

Body von `POST …/cash-registers/{cash_register_id}/split`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `shares` | Liste von [CashShareInput](#cashshareinput) | Eine weggelassene Zeile bekommt nichts |
| `basis` | Text? | Grundlage der Aufteilung, steht auf dem PDF, höchstens 300 Zeichen |
| `version` | Zahl? | wie bei [CashRegisterUpdate](#cashregisterupdate) |

### CashConfirmInput

Body von `POST …/cash-registers/{cash_register_id}/confirm`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `version` | Zahl | Stand, den der Aufrufende gesehen hat, Pflicht |

### CashReopenInput

Body von `POST …/cash-registers/{cash_register_id}/reopen`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `reason` | Text | Grund, 1 bis 300 Zeichen |

### DrinkContainer

`keg` (Fass), `crate` (Kiste) oder `bottle` (Flasche).

### DrinksOut

Die Getränke einer Veranstaltung mit Verbrauch und Ergebnis (#1005).

| Feld | Typ | Bedeutung |
|---|---|---|
| `project_id` | UUID | Projekt |
| `articles` | Liste von [DrinkArticleOut](#drinkarticleout) | Artikel in ihrer Reihenfolge |
| `deliveries` | Liste von [DrinkDeliveryOut](#drinkdeliveryout) | Lieferungen, die älteste zuerst |
| `expected` | Dezimalzahl als Text | Soll-Einnahmen aller Artikel |
| `cost` | Dezimalzahl als Text? | Wareneinsatz ohne Pfand, `null` ohne einen Einkaufspreis |
| `cost_complete` | Bool | Alle Artikel haben einen Einkaufspreis |
| `deposit` | Dezimalzahl als Text | Pfand, das mit dem Leergut zurückkommt |
| `unassigned` | Dezimalzahl als Text | Soll der Artikel ohne Kasse und Bereich, wird nicht verglichen |
| `comparisons` | Liste von [DrinkComparisonOut](#drinkcomparisonout) | Vergleich je Kasse, Einnahmenzeile oder Bereich |
| `total` | [DrinkComparisonOut](#drinkcomparisonout)? | Alle Vergleiche zusammen, `null` ohne einen |

### DrinkArticleOut

Ein Artikel mit seinen Mengen und Zahlen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `name` | Text | Name, einmalig im Projekt, 1 bis 100 Zeichen |
| `container` | [DrinkContainer](#drinkcontainer) | Gebinde |
| `portions` | Dezimalzahl als Text | Portionen je Gebinde, größer als 0 |
| `price` | Dezimalzahl als Text | Verkaufspreis je Portion, 0 oder mehr |
| `purchase_price` | Dezimalzahl als Text? | Einkaufspreis je Gebinde ohne Pfand |
| `deposit` | Dezimalzahl als Text? | Pfand je Gebinde |
| `register_id` | UUID? | Kasse des Projekts, mit der verglichen wird |
| `line_id` | UUID? | Nur diese Einnahmenzeile von `register_id` |
| `area_id` | UUID? | Bereich des Schichtplans, statt `register_id` |
| `delivered` | Zahl | Gebinde aus allen Lieferungen |
| `returned` | Zahl | Voll zurückgegebene Gebinde |
| `leftover`, `free`, `broken` | Dezimalzahl als Text | Angebrochener Rest, Freigetränke und Bruch in Portionen |
| `used` | Dezimalzahl als Text | Verbrauch in Portionen |
| `sold` | Dezimalzahl als Text | `used` ohne `free` und `broken` |
| `expected` | Dezimalzahl als Text | Soll-Einnahmen |
| `cost` | Dezimalzahl als Text? | Nicht zurückgegebene Gebinde zum Einkaufspreis, `null` ohne ihn |
| `deposit_open` | Dezimalzahl als Text | Pfand, das mit dem Leergut zurückkommt |
| `problem` | Text? | Zahlen, die nicht stimmen können: `returned` (mehr zurück als geliefert) oder `used` (Rest, Freigetränke und Bruch sind mehr, als da war), sonst `null` |
| `version` | Zahl | Zählt die Änderungen, geht mit der nächsten zurück |

### DrinkDeliveryOut

Eine Lieferung.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `delivered_on` | Datum | Tag der Lieferung |
| `note` | Text? | Lieferant oder Nummer des Lieferscheins |
| `items` | Liste von [DrinkQuantityOut](#drinkquantityout) | Gelieferte Artikel |
| `version` | Zahl | Zählt die Änderungen, geht mit der nächsten zurück |

### DrinkQuantityOut

Wie viel von einem Artikel kam.

| Feld | Typ | Bedeutung |
|---|---|---|
| `article_id` | UUID | Artikel |
| `quantity` | Zahl | Gebinde |

### DrinkComparisonOut

Soll und Ist einer Kasse, einer Einnahmenzeile oder eines Bereichs.

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | `register:<id>`, `line:<id>`, `area:<id>` oder `total` |
| `label` | Text | Name |
| `expected` | Dezimalzahl als Text | Soll |
| `actual` | Dezimalzahl als Text? | Einnahmen der Kassen, `null` solange nicht bekannt |
| `difference` | Dezimalzahl als Text? | `actual` − `expected`, negativ fehlt Geld |
| `percent` | Dezimalzahl als Text? | Differenz in Prozent des Solls |
| `missing` | Text? | Warum `actual` fehlt: `count` (nicht gezählt), `split` (nicht aufgeteilt) oder `register` (keine Kasse im Bereich), sonst `null` |
| `provisional` | Bool | Eine der Kassen ist noch offen |

### DrinkSourceOut

Ein Projekt, dessen Artikel sich übernehmen lassen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `project_id` | UUID | Projekt |
| `name` | Text | Name |
| `articles` | Zahl | Anzahl der Artikel |

### DrinkSourcePage

Antwort von `GET /g/{slug}/organisation/projects/{project_id}/drinks/sources` (#1275).

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [DrinkSourceOut](#drinksourceout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### DrinksCopiedOut

Antwort von `POST …/drinks/copy`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `added` | Zahl | Neue Artikel, ohne die, deren Namen es schon gab |
| `drinks` | [DrinksOut](#drinksout) | Die Getränke danach |

### DrinkArticleInput

Body von `POST …/projects/{project_id}/drinks/articles`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Name, einmalig im Projekt, 1 bis 100 Zeichen |
| `container` | [DrinkContainer](#drinkcontainer) | Gebinde |
| `portions` | Dezimalzahl als Text | Portionen je Gebinde, größer als 0 |
| `price` | Dezimalzahl als Text | Verkaufspreis je Portion, 0 oder mehr |
| `purchase_price` | Dezimalzahl als Text? | Einkaufspreis je Gebinde ohne Pfand |
| `deposit` | Dezimalzahl als Text? | Pfand je Gebinde |
| `register_id` | UUID? | Kasse des Projekts, mit der verglichen wird |
| `line_id` | UUID? | Nur diese Einnahmenzeile von `register_id` |
| `area_id` | UUID? | Bereich des Schichtplans, statt `register_id` |

### DrinkArticleUpdate

Body von `PUT …/drink-articles/{drink_article_id}`: der ganze Artikel, dazu `version`. Ein weggelassenes Feld wird leer.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Name, einmalig im Projekt, 1 bis 100 Zeichen |
| `container` | [DrinkContainer](#drinkcontainer) | Gebinde |
| `portions` | Dezimalzahl als Text | Portionen je Gebinde, größer als 0 |
| `price` | Dezimalzahl als Text | Verkaufspreis je Portion, 0 oder mehr |
| `purchase_price` | Dezimalzahl als Text? | Einkaufspreis je Gebinde ohne Pfand |
| `deposit` | Dezimalzahl als Text? | Pfand je Gebinde |
| `register_id` | UUID? | Kasse des Projekts, mit der verglichen wird |
| `line_id` | UUID? | Nur diese Einnahmenzeile von `register_id` |
| `area_id` | UUID? | Bereich des Schichtplans, statt `register_id` |
| `version` | Zahl | Pflicht: `version`, die die App zuletzt gelesen hat, bei einer älteren `409` |

### DrinkQuantityInput

Wie viel von einem Artikel geliefert wurde.

| Feld | Typ | Bedeutung |
|---|---|---|
| `article_id` | UUID | Artikel des Projekts |
| `quantity` | Zahl | Gebinde, 0 bis 9999 |

### DrinkDeliveryInput

Body von `POST …/projects/{project_id}/drinks/deliveries`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `delivered_on` | Datum | Tag der Lieferung |
| `note` | Text? | Lieferant oder Nummer des Lieferscheins, höchstens 300 Zeichen, Standard leer |
| `items` | Liste von [DrinkQuantityInput](#drinkquantityinput) | Gelieferte Artikel, 1 bis 100 |

### DrinkDeliveryUpdate

Body von `PUT …/drink-deliveries/{drink_delivery_id}`: die ganze Lieferung, dazu `version`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `delivered_on` | Datum | Tag der Lieferung |
| `note` | Text? | Lieferant oder Nummer des Lieferscheins, höchstens 300 Zeichen, Standard leer |
| `items` | Liste von [DrinkQuantityInput](#drinkquantityinput) | Gelieferte Artikel, 1 bis 100 |
| `version` | Zahl | Pflicht: `version`, die die App zuletzt gelesen hat, bei einer älteren `409` |

### DrinkRestInput

Was von einem Artikel übrig blieb. Weggelassene Zahlen sind 0.

| Feld | Typ | Bedeutung |
|---|---|---|
| `article_id` | UUID | Artikel des Projekts |
| `returned` | Zahl | Voll zurückgegebene Gebinde |
| `leftover`, `free`, `broken` | Dezimalzahl als Text | Angebrochener Rest, Freigetränke und Bruch in Portionen |
| `version` | Zahl | Pflicht: `version`, die die App zuletzt gelesen hat, bei einer älteren `409` |

### DrinksRestInput

Body von `PUT …/projects/{project_id}/drinks/rest`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `articles` | Liste von [DrinkRestInput](#drinkrestinput) | 1 bis 100 Artikel, die übrigen behalten ihre Zahlen |

### DrinksCopyInput

Body von `POST …/projects/{project_id}/drinks/copy`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `project_id` | UUID | Projekt der Gruppe, dessen Artikel übernommen werden |

### FeedbackCategory

`setup` (Aufbau), `technology` (Technik), `catering` (Verpflegung), `staff` (Personal), `process` (Ablauf), `other` (Sonstiges).

### FeedbackImportance

`low`, `normal`, `high`.

### FeedbackStatus

`new` (neu), `adopt` (übernehmen), `later` (später), `rejected` (abgelehnt), `done` (erledigt).

### FeedbackPhase

Wann ein Eintrag entstand, gemessen an den Veranstaltungstagen des Projekts: `before`, `during`, `after`.

### FeedbackOut

Ein Feedback-Eintrag eines Projekts (#620).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `project_id` | UUID | Projekt |
| `client_id` | UUID? | Id, die die App bei der Erfassung gewählt hat |
| `text` | Text | Der Eintrag, einfacher Text |
| `category` | [FeedbackCategory](#feedbackcategory)? | Kategorie, `null` ohne |
| `importance` | [FeedbackImportance](#feedbackimportance)? | Wichtigkeit, `null` ohne |
| `status` | [FeedbackStatus](#feedbackstatus) | Stand der Auswertung |
| `phase` | [FeedbackPhase](#feedbackphase)? | `null` bei einem Projekt ohne Veranstaltungstage |
| `package_id`, `task_id`, `shift_id` | UUID? | Arbeitspaket, Aufgabe, Schicht desselben Projekts, zu der der Eintrag gehört |
| `merged_into_id` | UUID? | Eintrag, in den dieser aufging, `null` solange er einzeln steht |
| `merged` | Liste von [FeedbackMergedOut](#feedbackmergedout) | In diesen Eintrag zusammengeführte Einträge, die der Aufrufende sehen darf, älteste zuerst |
| `author_name` | Text? | Wer ihn notiert hat, bleibt nach dem Löschen des Kontos stehen |
| `own` | Bool | Vom Aufrufenden notiert |
| `noted_at` | Zeitpunkt | Wann notiert, bei Offline-Erfassung der Zeitpunkt in der App |
| `can_evaluate` | Bool | Der Aufrufende wertet das Feedback des Projekts aus (`organisation.feedback` oder Projektleitung): sieht alle Einträge und setzt den Status; bei jedem Eintrag gleich |
| `photos` | Liste von [DocumentOut](#documentout) | Fotos des Eintrags (Dokumente des Projekts mit `feedback_id`); `file_path` und `preview_path` zeigen auf `…/feedback/{feedback_id}/photos/{photo_id}/…` |
| `applied_template_id` | UUID? | Vorlage, die aus dem Eintrag geändert wurde, `null` ohne oder wenn sie gelöscht ist |
| `applied_at` | Zeitpunkt? | Wann die Vorlage geändert wurde |
| `applied_change_summary` | Text? | Was sich geändert hat, eine Zeile in der Sprache des Aufrufenden |
| `created_at`, `updated_at` | Zeitpunkt | angelegt und zuletzt geändert |

### FeedbackMergedOut

Ein in einen anderen zusammengeführter Eintrag.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `text` | Text | Text |
| `author_name` | Text? | Wer ihn notiert hat |
| `own` | Bool | Vom Aufrufenden notiert |
| `noted_at` | Zeitpunkt | Wann notiert |

### FeedbackInput

Body von `POST …/projects/{project_id}/feedback`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `text` | Text | ja | 1 bis 2000 Zeichen |
| `client_id` | UUID? | nein | Von der App gewählte Id; dieselbe Id noch einmal gesendet liefert den zuerst angelegten Eintrag |
| `noted_at` | Zeitpunkt? | nein | Wann die App den Eintrag erfasst hat, mit Zeitzone; später als jetzt gilt als jetzt |
| `category` | [FeedbackCategory](#feedbackcategory)? | nein | Kategorie |
| `importance` | [FeedbackImportance](#feedbackimportance)? | nein | Wichtigkeit |
| `package_id`, `task_id`, `shift_id` | UUID? | nein | Arbeitspaket, Aufgabe, Schicht desselben Projekts |

### FeedbackPatch

Body von `PATCH …/feedback/{feedback_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `text` | Text | 1 bis 2000 Zeichen, nicht `null` |
| `category`, `importance` | wie in `FeedbackInput`? | `null` entfernt den Wert |
| `status` | [FeedbackStatus](#feedbackstatus) | nur mit dem Recht zum Auswerten, sonst `403`; nicht `null` |
| `package_id`, `task_id`, `shift_id` | UUID? | `null` löst die Verknüpfung |

### FeedbackMergeInput

Body von `POST …/projects/{project_id}/feedback/merge`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `target_id` | UUID | Eintrag, der in der Liste bleibt |
| `ids` | Liste von UUID | Einträge, die in das Ziel aufgehen, 1 bis 500 |

### ChangeKind

Art der Änderung einer Vorlage aus einem Feedback-Eintrag: `task` (neue Aufgabe), `checklist_item` (neuer Checklistenpunkt), `reschedule` (Aufgabe verschieben).

### ApplyToTemplateInput

Body von `POST …/feedback/{feedback_id}/apply-to-template`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `confirm` | Bool | nein | `false` (Standard) zeigt nur die Vorschau, `true` schreibt (braucht `organisation.vorlagen`) |
| `kind` | Text | ja | `task` (neue Aufgabe), `checklist_item` (neuer Punkt) oder `reschedule` (Aufgabe verschieben) |
| `template_id` | UUID? | nein | Vorlage; leer nimmt die, aus der das Projekt entstand |
| `title` | Text? | nein | Leer nimmt die erste Zeile des Eintrags, höchstens 200 Zeichen |
| `description` | Text? | nein | Neue Aufgabe: leer nimmt den ganzen Eintrag |
| `package_id` | Text? | nein | Neue Aufgabe: Arbeitspaket der Vorlage (Kurzschlüssel wie `p1`) |
| `starts_offset`, `due_offset` | Zahl? | nein | Erster und fälliger Tag als Versatz zum Veranstaltungstag, negativ davor |
| `role` | Text? | nein | Funktion, die für die neue Aufgabe oder den Punkt zuständig ist |
| `checklist_id` | Text? | nein | Neuer Punkt: Checkliste der Vorlage (Kurzschlüssel wie `c1`) |
| `checklist_name` | Text? | nein | Neuer Punkt: Name einer neuen Checkliste, wenn keine genannt ist |
| `at_time` | Uhrzeit? | nein | Neuer Punkt: Uhrzeit auf einer Viertelstunde |
| `task_id` | Text? | nein | Verschieben: Aufgabe der Vorlage (Kurzschlüssel wie `t1`) |

### TemplateChangeOut

Was eine Änderung der Vorlage tut oder getan hat.

| Feld | Typ | Bedeutung |
|---|---|---|
| `template_id`, `template_name` | UUID, Text | Die Vorlage |
| `kind` | Text | `task`, `checklist_item` oder `reschedule` |
| `summary` | Text | Eine Zeile, die die Änderung nennt, in der Sprache des Aufrufenden |
| `title` | Text | Titel der neuen oder verschobenen Aufgabe oder des neuen Punkts |
| `before` | Text? | Tage einer verschobenen Aufgabe vorher, sonst `null` |
| `after` | Text | Tage der neuen oder verschobenen Aufgabe oder Uhrzeit des Punkts |
| `target` | Text? | Checkliste oder Arbeitspaket, in das es kommt, `null` ohne |
| `origin` | Text | Name des Projekts, das der Eintrag der Vorlage als Herkunft nennt |
| `applied` | Bool | `true` geschrieben, `false` Vorschau |

### ContactOut

Ein Kontakt der Gruppe (#449). `phone`, `email` und `note` zeigt der Server nur mit `organisation.helfer`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `name` | Text | Name |
| `company` | Text? | Firma oder Amt |
| `details` | Bool | ob `phone`, `email` und `note` für den Aufrufer gelten (`organisation.helfer`) |
| `phone` | Text? | Telefon, `null` ohne das Recht oder wenn leer |
| `email` | Text? | E-Mail-Adresse, `null` ohne das Recht oder wenn leer |
| `note` | Text? | Notiz im Klartext, `null` ohne das Recht oder wenn leer |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### ContactPage

Antwort von `GET /g/{slug}/organisation/contacts`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [ContactOut](#contactout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### ContactInput

Body von `POST /g/{slug}/organisation/contacts`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | ja | 1 bis 200 Zeichen |
| `company` | Text? | nein | höchstens 200 Zeichen |
| `phone` | Text? | nein | höchstens 50 Zeichen |
| `email` | Text? | nein | höchstens 254 Zeichen |
| `note` | Text? | nein | höchstens 40000 Zeichen |

### ContactPatch

Body von `PATCH /g/{slug}/organisation/contacts/{contact_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | neuer Name, kein `null` |
| `company` | Text? | neue Firma, `null` oder leer entfernt sie |
| `phone` | Text? | neues Telefon, `null` oder leer entfernt es |
| `email` | Text? | neue E-Mail-Adresse, `null` oder leer entfernt sie |
| `note` | Text? | neue Notiz, `null` oder leer entfernt sie |

### ContactLinkOut

Ein Kontakt an einem Projekt mit seiner Rolle dort (#449).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Verknüpfung (für `…/contact-links/{id}`) |
| `project_id` | UUID | Projekt |
| `contact_id` | UUID? | Kontakt, `null` wenn er gelöscht wurde |
| `role` | Text? | Rolle im Projekt, z. B. „Liefert Getränke“ |
| `contact` | [ContactOut](#contactout)? | der Kontakt, `null` wenn er gelöscht wurde. `phone`, `email` und `note` nur mit `organisation.helfer` |

### ContactLinkInput

Body von `POST /g/{slug}/organisation/projects/{project_id}/contacts`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `contact_id` | UUID | ja | Kontakt derselben Gruppe |
| `role` | Text? | nein | Rolle im Projekt, höchstens 200 Zeichen |

### ContactLinkPatch

Body von `PATCH /g/{slug}/organisation/contact-links/{contact_link_id}`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `role` | Text? | neue Rolle, höchstens 200 Zeichen, leer oder `null` entfernt sie |

### RequestStatus

Antwort auf eine Anfrage an einen Helfer (#542).

| Wert | Bedeutung |
|---|---|
| `open` | noch nicht gefragt |
| `asked` | gefragt, Antwort steht aus |
| `yes` | hat zugesagt |
| `no` | hat abgesagt |

### HelperOut

Eine Person der Helferkartei (#542). Gibt es nur mit `organisation.helfer`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `name` | Text | anzuzeigender Name: Anzeigename eines verknüpften Mitglieds, sonst Vor- und Nachname |
| `first_name` | Text? | Vorname |
| `last_name` | Text | Nachname |
| `phone` | Text? | Telefon |
| `email` | Text? | E-Mail-Adresse |
| `circle` | Text? | Kreis aus der Liste der Gruppe, zum Beispiel `Aktiv` |
| `affiliation` | Text? | woher die Person bekannt ist |
| `note` | Text? | Notiz im Klartext |
| `archived` | Bool | archiviert |
| `membership_id` | UUID? | verknüpftes Mitglied, `null` bei anderen |
| `register_person_id` | UUID? | verknüpfte Person des Mitgliederregisters (#721), `null` ohne Verknüpfung und solange das Modul Mitgliederverwaltung ausgeschaltet ist. Mit Verknüpfung zeigen `first_name`, `last_name`, `phone` und `email` die Werte des Registers (Telefon und E-Mail nur, wenn der Eintrag sie mit dem Verein teilt) |
| `last_asked` | Datum? | Tag der letzten Anfrage, `null` ohne Anfrage |
| `stale` | Bool | länger weder angefragt noch in Schicht, Dienst oder Mitbringliste als `retention_years` der Gruppe, also zur Löschung vorgeschlagen |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### HelperPage

Antwort von `GET /g/{slug}/organisation/helpers`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [HelperOut](#helperout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### HelperInput

Body von `POST /g/{slug}/organisation/helpers`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `last_name` | Text | ja | 1 bis 100 Zeichen |
| `first_name` | Text? | nein | höchstens 100 Zeichen |
| `phone` | Text? | nein | höchstens 50 Zeichen |
| `email` | Text? | nein | höchstens 254 Zeichen |
| `circle` | Text? | nein | Kreis der Gruppe, höchstens 200 Zeichen |
| `affiliation` | Text? | nein | höchstens 200 Zeichen |
| `note` | Text? | nein | höchstens 40000 Zeichen |
| `archived` | Bool | nein | Standard `false` |

### HelperPatch

Body von `PATCH /g/{slug}/organisation/helpers/{helper_id}`. Alle Felder optional, nur gesendete ändern sich, `null` leert ein optionales Feld (nicht `last_name` und `archived`).

| Feld | Typ | Bedeutung |
|---|---|---|
| `last_name` | Text | 1 bis 100 Zeichen |
| `first_name` | Text? | höchstens 100 Zeichen |
| `phone` | Text? | höchstens 50 Zeichen |
| `email` | Text? | höchstens 254 Zeichen |
| `circle` | Text? | höchstens 200 Zeichen |
| `affiliation` | Text? | höchstens 200 Zeichen |
| `note` | Text? | höchstens 40000 Zeichen |
| `archived` | Bool | archiviert |

### MembersInput

Body von `POST /g/{slug}/organisation/helpers/from-members`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `membership_ids` | Liste von UUID | ja | Mitgliedschaften der Gruppe, 1 bis 500 |
| `circle` | Text? | nein | Kreis für alle, höchstens 200 Zeichen |

### RegisterInput

Body von `POST /g/{slug}/organisation/helpers/from-register`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `register_person_ids` | Liste von UUID | ja | Personen des Mitgliederregisters des Vereins, 1 bis 500 |
| `circle` | Text? | nein | Kreis für alle, höchstens 200 Zeichen |

### RegisterLinkInput

Body von `PUT /g/{slug}/organisation/helpers/{helper_id}/register-person`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `register_person_id` | UUID? | ja | Person des Mitgliederregisters, `null` entfernt die Verknüpfung |

### RegisterCandidatesOut

Antwort von `GET /g/{slug}/organisation/helpers/register-candidates`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `people` | Liste von [`RegisterCandidateOut`](#registercandidateout) | Personen des Registers, die noch nicht in der Kartei stehen |
| `matches` | Liste von [`RegisterMatchOut`](#registermatchout) | Personen der Kartei ohne Verknüpfung, deren Name genau einer Person des Registers entspricht |

### RegisterCandidateOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `register_person_id` | UUID | Person im Register |
| `name` | Text | Name |

### RegisterMatchOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `helper_id` | UUID | Person der Kartei ohne Verknüpfung |
| `register_person_id` | UUID | passende Person im Register |
| `name` | Text | Name im Register |

### HelperSettingsOut

Einstellungen der Helferkartei einer Gruppe.

| Feld | Typ | Bedeutung |
|---|---|---|
| `circles` | Liste von Text | Kreise in ihrer Reihenfolge, voreingestellt `Aktiv`, `Passiv`, `Extern` |
| `retention_years` | Zahl | Jahre ohne Anfrage und Einsatz bis zum Löschvorschlag |

### HelperSettingsPatch

Body von `PATCH /g/{slug}/organisation/helpers/settings`. Beide Felder optional.

| Feld | Typ | Bedeutung |
|---|---|---|
| `circles` | Liste von Text | neue Kreise, höchstens 100, eine leere Liste stellt die Voreinstellung wieder her |
| `retention_years` | Zahl | 1 bis 20 |

### HelperImportResult

Antwort von `POST …/helpers/import`: der Bericht der Prüfung und, nach einem echten Lauf, was geschrieben wurde.

| Feld | Typ | Bedeutung |
|---|---|---|
| `headers` | Liste von Text | Spaltenüberschriften der Datei |
| `mapping` | Objekt Feldschlüssel zu Zahl | die benutzte Zuordnung, Feld zu Spaltennummer ab 0 |
| `project_id` | UUID? | Projekt, das die Antworten bekommt |
| `new_circles` | Liste von Text | Kreise, die die Liste der Gruppe dazubekommt |
| `rows` | Liste von [HelperImportRow](#helperimportrow) | eine Zeile je Datenzeile der Datei |
| `importable` | Zahl | neue Personen, bei gewähltem Projekt zusätzlich die schon vorhandenen |
| `errors` | Zahl | Zeilen mit `action` `error` |
| `created` | Zahl | geschriebene neue Personen, 0 bei der Prüfung |
| `requests` | Zahl | geschriebene neue Anfragen, 0 bei der Prüfung |
| `skipped` | Zahl | neue Personen, deren ungültige Telefonnummer oder E-Mail in die Notiz kam, 0 bei der Prüfung |

### HelperImportRow

Was mit einer Zeile der Liste geschieht, in [HelperImportResult](#helperimportresult).

| Feld | Typ | Bedeutung |
|---|---|---|
| `row` | Zahl | Zeilennummer wie in der Tabelle, die Kopfzeile ist Zeile 1 |
| `action` | Text | `create` (neue Person), `existing` (steht schon in der Kartei), `skip` (ohne Namen oder weiter oben in der Liste wiederholt) oder `error` |
| `name` | Text | erkannter Name |
| `answer` | [RequestStatus](#requeststatus) | Antwort für die Anfrageliste des Projekts |
| `messages` | Liste von Text | Hinweise zur Zeile, deutsch |
| `person_id` | UUID? | die Person bei `existing` |

### HelperProjectOut

Ein Projekt, für das eine Person angefragt wurde, in `GET …/helpers/{helper_id}/requests`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `project_id` | UUID | Projekt |
| `project_name` | Text | Name des Projekts |
| `event_starts_on` | Datum? | erster Tag der Veranstaltung |
| `request_id` | UUID | die Anfrage |
| `status` | [RequestStatus](#requeststatus) | Antwort |
| `shifts` | Zahl? | zugesagte Schichten |
| `shifts_planned` | Zahl? | Schichten, in die die Person im Schichtplan des Projekts eingeteilt ist (#541), `null` solange das Projekt keine Schicht hat |

### HelperProjectPage

Antwort von `GET /g/{slug}/organisation/helpers/{helper_id}/requests` (#1275).

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [HelperProjectOut](#helperprojectout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### HelperRequestOut

Eine Anfrage einer Person für ein Projekt. Telefon und E-Mail stammen aus der Kartei.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `project_id` | UUID | Projekt |
| `person_id` | UUID? | Person, `null` nach dem Löschen der Person |
| `name` | Text | Name der Person, „Person gelöscht“ nach dem Löschen |
| `circle` | Text? | Kreis der Person |
| `phone` | Text? | Telefon der Person |
| `email` | Text? | E-Mail-Adresse der Person |
| `status` | [RequestStatus](#requeststatus) | Antwort |
| `requested_by_membership_id` | UUID? | Mitgliedschaft, die gefragt hat |
| `requested_by_name` | Text? | Name des Fragenden, wie zum Zeitpunkt der Anfrage |
| `requested_on` | Datum? | Tag der Anfrage |
| `shifts` | Zahl? | zugesagte Schichten |
| `wishes` | Text? | Wünsche der Person, `null` nach dem Löschen der Person |
| `note` | Text? | Notiz zu dieser Anfrage, kommt nicht ins nächste Jahr mit; `null` nach dem Löschen der Person |
| `previous_status` | [RequestStatus](#requeststatus)? | Antwort im Vorgängerprojekt |
| `previous_shifts` | Zahl? | zugesagte Schichten im Vorgängerprojekt |
| `shifts_planned` | Zahl? | Schichten, in die die Person im Schichtplan des Projekts eingeteilt ist (#541), `null` solange das Projekt keine Schicht hat |
| `mismatch` | Text? | Zusage und Schichtplan passen nicht zusammen (#541): `not_assigned` (zugesagt, aber nicht eingeteilt), `not_promised` (eingeteilt ohne Zusage), `more_than_promised` (mehr Schichten als zugesagt); `null`, wenn sie zusammenpassen oder es keinen Plan gibt |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### HelperRequestInput

Body von `POST /g/{slug}/organisation/projects/{project_id}/requests`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `person_ids` | Liste von UUID | ja | Personen der Kartei, 1 bis 500 |
| `status` | [RequestStatus](#requeststatus) | nein | Antwort zum Start, Standard `open` |

### HelperRequestPatch

Body von `PATCH /g/{slug}/organisation/helper-requests/{helper_request_id}`. Alle Felder optional, nur gesendete ändern sich, `null` leert ein Feld (nicht `status`).

| Feld | Typ | Bedeutung |
|---|---|---|
| `status` | [RequestStatus](#requeststatus) | Antwort |
| `requested_by_membership_id` | UUID? | Mitgliedschaft der Gruppe, die gefragt hat |
| `requested_on` | Datum? | Tag der Anfrage |
| `shifts` | Zahl? | zugesagte Schichten, 0 bis 99 |
| `wishes` | Text? | höchstens 40000 Zeichen |
| `note` | Text? | höchstens 40000 Zeichen |

### TakeOverOut

Antwort von `POST …/projects/{project_id}/requests/previous`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `added` | Zahl | wie viele Anfragen neu auf der Liste stehen |

### TemplateSummaryOut

Eine Vorlage in der Liste (`GET /g/{slug}/organisation/templates`).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Vorlage |
| `name` | Text | Name |
| `kind` | [ProjectKind](#projectkind) | `event` mit Veranstaltungstagen, `project` ohne |
| `description` | Text? | Beschreibung |
| `event_days` | Zahl? | Zahl der Veranstaltungstage, `null` bei `project` |
| `lead_role` | Text? | Funktion der Projektleitung |
| `source_project_id` | UUID? | Projekt, aus dem sie zuletzt gespeichert wurde, `null` ohne eines oder wenn es gelöscht wurde |
| `packages` | Zahl | Arbeitspakete |
| `tasks` | Zahl | Aufgaben |
| `milestones` | Zahl | Meilensteine |
| `checklists` | Zahl | Checklisten |
| `projects` | Zahl | daraus entstandene Projekte, die noch existieren |
| `updated_at` | Zeitpunkt | letzte Änderung |

### TemplateOut

Eine Vorlage mit ihrem ganzen Inhalt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Vorlage |
| `source_project_id` | UUID? | wie in `TemplateSummaryOut` |
| `created_at`, `updated_at` | Zeitpunkt | angelegt und zuletzt geändert |
| `document` | [TemplateDocument](#templatedocument) | Inhalt, dasselbe wie die Datei des Exports |
| `version` | Text | Stand des Inhalts, für [TemplateReplaceInput](#templatereplaceinput). Nicht zu verwechseln mit `document.version`, der Fassung des Dateiformats |

### TemplateReplaceInput

Anfrage von `PUT /g/{slug}/organisation/templates/{template_id}`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `document` | [TemplateDocument](#templatedocument) | ja | der ganze neue Inhalt |
| `version` | Text | ja | `version` aus [TemplateOut](#templateout), bei einer älteren `409`, nichts wird geändert |

### TemplateDocument

Eine ganze Vorlage. Export-Datei, Import-Datei und Body der API sind dasselbe Dokument. Unbekannte Felder lehnt die API mit `422` ab. Versätze sind ganze Tage zum Ankertag (Veranstaltungstag bei `event`, erster Tag bei `project`), negativ heißt davor, erlaubt ist ein begrenzter Bereich. Uhrzeiten sind `HH:MM` auf einer Viertelstunde. Schlüssel (`p1`, `t1`, `m1`, `c1`, …) gelten nur innerhalb des Dokuments und verbinden Einträge miteinander. Je Liste sind höchstens 1000 Einträge erlaubt, insgesamt höchstens 2000 Einträge und Checklistenpunkte zusammen; Abhängigkeiten dürfen keinen Kreis bilden.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `format` | Text | nein | immer `tutti.organisation.template` |
| `version` | Zahl | nein | immer `1` |
| `name` | Text | ja | 1 bis 200 Zeichen |
| `kind` | [ProjectKind](#projectkind) | nein | Standard `event` |
| `description` | Text? | nein | höchstens 40000 Zeichen |
| `location` | Text? | nein | Ort, höchstens 200 Zeichen |
| `event_days` | Zahl? | nein | Zahl der Veranstaltungstage, Standard 1, `null` bei `project` |
| `starts_offset`, `ends_offset` | Zahl? | nein | erster und letzter Tag der Planung als Versatz; bei `project` ist `starts_offset` leer oder `0`, weil der erste Tag der Ankertag ist |
| `lead_role` | Text? | nein | Funktion der Projektleitung, höchstens 200 Zeichen |
| `packages` | Liste von [PackageDoc](#packagedoc) | nein | Arbeitspakete |
| `tasks` | Liste von [TaskDoc](#taskdoc) | nein | Aufgaben |
| `milestones` | Liste von [MilestoneDoc](#milestonedoc) | nein | Meilensteine |
| `checklists` | Liste von [ChecklistDoc](#checklistdoc) | nein | Checklisten |
| `extras` | Objekt | nein | Daten weiterer Teile nach ihrem Schlüssel, Unbekanntes fällt weg; `bring` (Mitbringliste, #544) hat `categories` mit `offset` (Tag als Abstand zum Ankertag), `name` und `needed`; `info_sheet` (Infozettel, #607) hat die vier Texte und die Schalter von [InfoSheetFields](#infosheetfields), nie Ansprechpartner oder Bild |

### PackageDoc

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `key` | Text | ja | Schlüssel im Dokument, 1 bis 64 Zeichen |
| `name` | Text | ja | 1 bis 200 Zeichen |
| `description` | Text? | nein | Beschreibung |
| `role` | Text? | nein | Funktion der verantwortlichen Person, z. B. `Kassier` |
| `starts_offset`, `ends_offset` | Zahl? | nein | erster und letzter Tag als Versatz |

### TaskDoc

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `key` | Text | ja | Schlüssel im Dokument |
| `title` | Text | ja | 1 bis 200 Zeichen |
| `package` | Text? | nein | Schlüssel seines Arbeitspakets |
| `description` | Text? | nein | Beschreibung |
| `role` | Text? | nein | Funktion der verantwortlichen Person |
| `starts_offset` | Zahl? | nein | Beginn als Versatz |
| `start_time` | Text? | nein | Uhrzeit `HH:MM` |
| `due_offset` | Zahl? | nein | Fälligkeit als Versatz |
| `due_time` | Text? | nein | Uhrzeit `HH:MM` |
| `priority` | [TaskPriority](#taskpriority) | nein | Standard `normal` |
| `depends_on` | Liste von Text | nein | Schlüssel von Aufgaben und Meilensteinen, von denen sie abhängt, höchstens 100 |
| `origin` | Text? | nein | Name des Projekts, dessen Feedback die Aufgabe hinzugefügt oder geändert hat (#620), höchstens 300 Zeichen; fehlt in der Datei, wenn leer |

### MilestoneDoc

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `key` | Text | ja | Schlüssel im Dokument |
| `name` | Text | ja | 1 bis 200 Zeichen |
| `due_offset` | Zahl | ja | Tag als Versatz |
| `due_time` | Text? | nein | Uhrzeit `HH:MM` |
| `package` | Text? | nein | Schlüssel seines Arbeitspakets |
| `depends_on` | Liste von Text | nein | Schlüssel von Aufgaben und Meilensteinen |

### ChecklistDoc

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `key` | Text | ja | Schlüssel im Dokument |
| `name` | Text | ja | 1 bis 200 Zeichen |
| `package` | Text? | nein | Schlüssel seines Arbeitspakets |
| `items` | Liste von [ItemDoc](#itemdoc) | nein | Punkte in ihrer Reihenfolge |

### ItemDoc

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `title` | Text | ja | 1 bis 200 Zeichen |
| `role` | Text? | nein | Funktion der verantwortlichen Person |
| `at_time` | Text? | nein | Uhrzeit `HH:MM` |
| `origin` | Text? | nein | Name des Projekts, dessen Feedback den Punkt hinzugefügt hat (#620), höchstens 300 Zeichen; fehlt in der Datei, wenn leer |

### PersonInput

Eine Person: Mitglied der Gruppe oder ein Name ohne Konto.

| Feld | Typ | Bedeutung |
|---|---|---|
| `membership_id` | UUID? | Mitgliedschaft der Gruppe, sonst `422` |
| `name` | Text? | frei eingetragener Name, höchstens 200 Zeichen |

### RolePersonInput

Wie [PersonInput](#personinput), dazu `role` (Text, Pflicht): die Funktion der Vorlage, die die Person übernimmt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `role` | Text | Funktion der Vorlage, 1 bis 200 Zeichen |
| `membership_id` | UUID? | wie in `PersonInput` |
| `name` | Text? | wie in `PersonInput` |

### RolePersonOut

Eine Funktion der Vorlage mit der vorgeschlagenen Person.

| Feld | Typ | Bedeutung |
|---|---|---|
| `role` | Text | Funktion der Vorlage |
| `membership_id` | UUID? | vorgeschlagenes Mitglied |
| `name` | Text? | vorgeschlagener Name ohne Konto, `null` bei einem Mitglied |

### PreviewRowOut

Ein Eintrag, wie er am Ankertag entstünde.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | Text | `package`, `task`, `milestone` oder `checklist` |
| `name` | Text | Name oder Titel |
| `package` | Text? | Name seines Arbeitspakets |
| `starts_on` | Datum? | erster Tag |
| `start_time` | Uhrzeit? | Uhrzeit `HH:MM` |
| `due_on` | Datum? | Fälligkeit, Tag des Meilensteins oder letzter Tag |
| `due_time` | Uhrzeit? | Uhrzeit `HH:MM` |
| `role` | Text? | Funktion der verantwortlichen Person |
| `items` | Zahl | Zahl der Punkte einer Checkliste |

### PreviewOut

Antwort von `GET …/templates/{template_id}/preview`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `anchor` | Datum | der gesendete Ankertag |
| `starts_on`, `ends_on` | Datum? | erster und letzter Tag der Planung |
| `event_starts_on`, `event_ends_on` | Datum? | Veranstaltungstage |
| `previous_project_id` | UUID? | letztes Projekt der Vorlage, Quelle der Vorschläge |
| `lead` | [RolePersonOut](#rolepersonout) | vorgeschlagene Leitung, `role` ist die Funktion der Leitung |
| `people` | Liste von [RolePersonOut](#rolepersonout) | jede Funktion mit ihrer vorgeschlagenen Person |
| `rows` | Liste von [PreviewRowOut](#previewrowout) | Einträge nach Tag, die ohne Tag zuletzt |

### UseInput

Body von `POST …/templates/{template_id}/projects`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | ja | 1 bis 200 Zeichen |
| `anchor` | Datum | ja | Veranstaltungstag bei `event`, erster Tag bei `project` |
| `lead` | [PersonInput](#personinput)? | nein | Leitung; fehlt das Feld, gilt der Vorschlag, `{}` lässt sie leer |
| `people` | Liste von [RolePersonInput](#rolepersoninput)? | nein | Person je Funktion, höchstens 200; fehlt das Feld, gelten die Vorschläge, eine nicht genannte Funktion bleibt ohne Person |

### RoleOfPersonInput

| Feld | Typ | Bedeutung |
|---|---|---|
| `person_key` | Text | `m:<Id der Mitgliedschaft>` für ein Mitglied, `n:<Name>` für einen Namen ohne Konto (aus `PersonOfProjectOut`) |
| `role` | Text | Funktion in der Vorlage, leer für keine |

### SaveInput

Body von `POST …/projects/{project_id}/template`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | ja | Name der Vorlage, 1 bis 200 Zeichen |
| `template_id` | UUID? | nein | Vorlage, die ersetzt wird; fehlt sie, entsteht eine neue |
| `lead_role` | Text? | nein | Funktion der Leitung |
| `roles` | Liste von [RoleOfPersonInput](#roleofpersoninput) | nein | Funktion je Person, höchstens 200; eine nicht genannte Person behält die Funktion, die ihre Einträge schon haben |

### CopyInput

Body von `POST …/projects/{project_id}/copy`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | ja | Name des neuen Projekts, 1 bis 200 Zeichen |
| `anchor` | Datum | ja | neuer Veranstaltungstag bzw. erster Tag |
| `keep_people` | Wahrheitswert | nein | Standard `true`: Einträge behalten ihre verantwortlichen Personen |
| `requests` | Wahrheitswert | nein | Standard `false`: mit `true` kommen die Anfragen an Helfer als offene Anfragen mit (braucht zusätzlich `organisation.helfer`, sonst `403`) |

### ShiftInput

Body von `POST …/projects/{project_id}/shift`. Genau eines der beiden Felder.

| Feld | Typ | Bedeutung |
|---|---|---|
| `anchor` | Datum? | neuer Veranstaltungstag bzw. erster Tag; das Projekt braucht einen |
| `days` | Zahl? | Tage, um die verschoben wird, negativ früher, nicht 0, begrenzter Bereich |

### PersonOfProjectOut

Eine verantwortliche Person eines Projekts, für `roles` beim Speichern als Vorlage.

| Feld | Typ | Bedeutung |
|---|---|---|
| `person_key` | Text | `m:<Id der Mitgliedschaft>` oder `n:<Name>` |
| `name` | Text? | Name, wie gespeichert |
| `role` | Text? | Funktion, die die Einträge bisher haben |

### ItemReservationOut

Eine Vormerkung eines Projekts für einen Gegenstand (#453), Antwort von `GET …/inventory/items/{item_id}/reservations`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Vormerkung |
| `starts_on` | Datum | erster Tag |
| `ends_on` | Datum | letzter Tag |
| `quantity` | Zahl | vorgemerkte Einheiten, 1 bei einem Einzelstück |
| `project_id` | UUID? | Projekt, `null` bei der Vormerkung einer anderen Gruppe oder ohne `organisation.lesen` |
| `project_name` | Text? | Name des Projekts, `null` unter denselben Bedingungen |
| `text` | Text | Zeile (Sprache der Anfrage) mit Projekt (wo erlaubt, sonst „eine andere Gruppe“) und Zeitraum |
| `may_cancel` | Wahrheitswert | ob der Nutzer sie stornieren oder trotz ihr ausgeben darf (`inventar.schreiben` oder `organisation.schreiben`, in der Gruppe, die vorgemerkt hat) |

### ReservationHintOut

Ein Hinweis zu einer Vormerkung, warum der Gegenstand im Zeitraum fehlen könnte.

| Feld | Typ | Bedeutung |
|---|---|---|
| `text` | Text | Hinweis in der Sprache der Anfrage, zum Beispiel „ausgegeben bis 05.07.2027“, „in Reparatur“ oder „auch vorgemerkt: …“ |
| `serious` | Wahrheitswert | `true`, wenn der Gegenstand sicher fehlt (ausgegeben, in Reparatur), `false` für einen bloßen Hinweis wie eine zweite Vormerkung |

### ReservationOut

Ein für einen Zeitraum eines Projekts vorgemerkter Gegenstand (#453). Antwort der Routen unter `…/organisation/…/reservations`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Vormerkung |
| `project_id` | UUID | Projekt |
| `kind` | Text | Art des Objekts, `inventar.item` |
| `object_id` | UUID | der Gegenstand |
| `object_label` | Text? | Inventarnummer und Name, `null`, wenn der Gegenstand fehlt oder der Gruppe nicht mehr freigegeben ist |
| `object_path` | Text? | Seite des Gegenstands unterhalb von `/g/{slug}`, `null` ohne ihn |
| `quantity` | Zahl | vorgemerkte Einheiten, über 1 nur bei einem Bestand |
| `starts_on` | Datum | erster Tag |
| `ends_on` | Datum | letzter Tag |
| `note` | Text? | Notiz |
| `hints` | Liste von [ReservationHintOut](#reservationhintout) | Hinweise zum Zeitraum |

### ReservationInput

Body von `POST …/projects/{project_id}/reservations`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `kind` | Text | nein | Art des Objekts, höchstens 64 Zeichen, Standard und bisher einziger Wert `inventar.item` |
| `object_id` | UUID | ja | Gegenstand der Gruppe oder ihr freigegeben, sonst `422` |
| `starts_on` | Datum | ja | erster Tag |
| `ends_on` | Datum | ja | letzter Tag, nicht vor `starts_on`, höchstens ein Jahr danach, sonst `422` |
| `quantity` | Zahl | nein | Einheiten, 1 bis 9999, Standard 1. Über 1 nur für einen Bestand, höchstens dessen Menge |
| `note` | Text? | nein | Notiz, höchstens 500 Zeichen |

### ReservationPatch

Body von `PATCH …/reservations/{reservation_id}`. Nur gesendete Felder ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `starts_on` | Datum | erster Tag |
| `ends_on` | Datum | letzter Tag |
| `quantity` | Zahl | Einheiten, 1 bis 9999 |
| `note` | Text? | Notiz, höchstens 500 Zeichen, leerer Text löscht sie |

### MaterialChecklistOut

Antwort von `POST …/projects/{project_id}/reservations/checklist`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `checklist_id` | UUID | die Checkliste „Material“ |
| `added` | Zahl | ergänzte Punkte, 0, wenn sie jeden Gegenstand schon hatte |

### ReferenceLinkOut

Eine weitere Seite eines verknüpften Objekts.

| Feld | Typ | Bedeutung |
|---|---|---|
| `label` | Text | Name in der Sprache der Anfrage, zum Beispiel „Mappe“ |
| `path` | Text | Pfad unterhalb von `/g/{slug}` |

### ReferenceOut

Eine mit einem Projekt verknüpfte Setlist (#453).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Verknüpfung |
| `project_id` | UUID | Projekt |
| `kind` | Text | Art des Objekts, `noten.setlist` |
| `object_id` | UUID | die Setlist |
| `label` | Text? | Name, `null`, wenn die Setlist gelöscht ist |
| `detail` | Text? | Anlass, Tag und Ort, zum Beispiel „Konzert · 25.04.2027“ |
| `day` | Datum? | Tag der Setlist |
| `path` | Text? | Seite der Setlist unterhalb von `/g/{slug}` |
| `links` | Liste von [ReferenceLinkOut](#referencelinkout) | weitere Seiten, zum Beispiel die Mappe |

### ReferenceInput

Body von `POST …/projects/{project_id}/setlists`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `setlist_id` | UUID | ja | Setlist der Gruppe, sonst `422` |

## Ausschuss

### CommitteeInfoOut

Antwort von `GET /api/v1/g/{slug}/committee`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `module` | Text | Schlüssel des Moduls, immer `ausschuss` |

### CommitteeOrderInput

Body von `PUT …/committee/rubrics/order`, `PUT …/committee/seats/order` und `PUT …/committee/offices/order`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `ids` | Liste von UUID | ja | Ids in der gewünschten Reihenfolge, höchstens 500, jede einmal. Was fehlt, folgt in der bisherigen Reihenfolge |

### RubricOut

Eine Rubrik der Tagesordnung (#593).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `name` | Text | Name, je Gruppe einmalig |
| `position` | Zahl | Platz in der Reihenfolge, ab 0 |
| `archived` | Bool | archivierte Rubriken bieten neue Sitzungen und Vorlagen nicht mehr an |
| `meetings` | Zahl | Abschnitte von Sitzungen, die aus ihr entstanden sind |
| `templates` | Zahl | Vorlagen, die sie nennen |
| `responsible_ids` | Liste von UUID | Mitglieder, die für die Rubrik und alle ihre Themen zuständig sind (#842), nach Name |
| `responsibles` | Liste von [CommitteeResponsibleOut](#committeeresponsibleout) | dieselben Mitglieder mit Namen |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### RubricInput

Body von `POST /g/{slug}/committee/rubrics`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | ja | 1 bis 200 Zeichen |

### RubricPatch

Body von `PATCH /g/{slug}/committee/rubrics/{rubric_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | neuer Name, kein `null` |
| `archived` | Bool | archivieren oder wiederherstellen, kein `null` |
| `responsible_ids` | Liste von UUID | Mitglieder der Gruppe, die für die Rubrik und alle ihre Themen zuständig sind (höchstens 50); ersetzt die Liste, `[]` leert sie, ein Mitglied einer anderen Gruppe und `null` ergeben `422`. Wirkt wie `PATCH` einer Rubrik: Recht `ausschuss.vorlagen` |

### CommitteeTemplateSectionIn

Eine Rubrik in `CommitteeTemplateInput` und `CommitteeTemplatePatch`; die Reihenfolge der Liste ist die der Rubriken.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `rubric_id` | UUID | ja | Rubrik der Gruppe, nicht archiviert (außer sie steht schon in der Vorlage), jede höchstens einmal |
| `blocks` | Liste von Text | nein | Bausteine: `appointments` (Termine und Einladungen), `birthdays` (Geburtstage) |
| `preset` | Text? | nein | Markdown, mit dem die Vorbereitung eines neuen Punkts beginnt, höchstens 50000 Zeichen |

### CommitteeTemplateSectionOut

Eine Rubrik einer Vorlage.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Eintrags |
| `rubric_id` | UUID | Rubrik |
| `rubric_name` | Text | aktueller Name der Rubrik |
| `position` | Zahl | Platz in der Vorlage, ab 0 |
| `blocks` | Liste von Text | Bausteine: `appointments`, `birthdays` |
| `preset` | Text? | Textvorgabe |

### CommitteeRulesOut

Regeln der Ordnung einer Vorlage oder Sitzung (#754).

| Feld | Typ | Bedeutung |
|---|---|---|
| `quorum_mode` | [QuorumMode](#quorummode) | `share`: ein Anteil der Mitglieder muss da sein, `any`: jede Zahl genügt |
| `quorum_numerator` | Zahl | Zähler des Anteils, Standard 1 |
| `quorum_denominator` | Zahl | Nenner des Anteils, Standard 2; erforderlich sind Mitglieder mal Zähler durch Nenner, aufgerundet |
| `online_counts` | Bool | online Teilnehmende zählen als anwesend, Standard `true` |
| `default_majority` | [Majority](#majority) | Mehrheit, mit der ein neuer Beschluss beginnt, Standard `simple` |
| `casting_vote` | Bool | die Leitung entscheidet bei Stimmengleichheit, Standard `false` |
| `chair_from_offices` | Bool | die Leitung kommt aus den Ämtern, Standard `false` |
| `signature_lines` | Liste von [SignatureRole](#signaturerole) | Unterschriftszeilen unter dem Protokoll, Standard `[chair, minutes]` |

### CommitteeRulesInput

`rules` im Body von `POST` und `PATCH …/committee/templates` und von `PATCH …/committee/meetings/{meeting_id}` (#1449). Alle Felder optional; beim Anlegen nimmt Weggelassenes den Standard, beim Ändern bleibt es. `null` ist `422`, jede Regel hat einen Wert.

| Feld | Typ | Bedeutung |
|---|---|---|
| `quorum_mode` | [QuorumMode](#quorummode) | Standard `share`; bei einer Vorlage oder Sitzung der Art `general_assembly` nur `any` (Standard dieser Art, ein gesendetes `share` ist `422`) |
| `quorum_numerator` | Zahl | 1 bis 100 |
| `quorum_denominator` | Zahl | 1 bis 100; der Anteil darf nicht über 1 und nicht unter 1/100 liegen (sonst `422`) |
| `online_counts` | Bool | Standard `true` |
| `default_majority` | [Majority](#majority) | Standard `simple` |
| `casting_vote` | Bool | Standard `false` |
| `chair_from_offices` | Bool | Standard `false` |
| `signature_lines` | Liste von [SignatureRole](#signaturerole) | jede Rolle höchstens einmal, Standard `[chair, minutes]` |

### CommitteeQuorumOut

Beschlussfähigkeit einer Sitzung (#754), `quorum` in `CommitteeMeetingOut` und `MinutesMeetingOut`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `mode` | [QuorumMode](#quorummode) | Modus der Regeln; bei einer Mitgliederversammlung immer `any` |
| `members` | Zahl | Mitglieder am Sitzungstag: Personen mit Sitz in Ämtern, die zum Ausschuss gehören (`in_committee`), je Person einmal; hat die Gruppe keine Ämter, zählen alle Sitze |
| `present` | Zahl | anwesend (`present`, bei `online_counts` auch `online`); bei einer Mitgliederversammlung die eingetragene Zahl der Stimmberechtigten |
| `required` | Zahl | mindestens nötig: Mitglieder mal Zähler durch Nenner aufgerundet, mindestens 1, im Modus `any` 0 (bei 12 Mitgliedern und 1/2 also 6) |
| `met` | Bool | `true`, wenn `present` mindestens `required` erreicht; bei einer Mitgliederversammlung immer `true` (`required` ist 0, einen Wert „nötig“ rechnet die App nicht aus) |

### CommitteeCastingVoteOut

Stichentscheid der Leitung (#754), `casting_vote` in Beschlüssen und Protokollen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `used` | Bool | die Leitung hat eine Pattsituation entschieden |
| `result` | [DecisionResult](#decisionresult)? | `accepted` oder `rejected`; `null`, wenn nicht genutzt |

### MinutesCastingVoteOut

Stichentscheid der Leitung im Protokoll (#754), `casting_vote` in [MinutesDecisionOut](#minutesdecisionout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `used` | Bool | die Leitung hat eine Pattsituation entschieden |
| `result` | Text? | `accepted` oder `rejected`; `null`, wenn nicht genutzt |

### CommitteeCastingVoteInput

`casting_vote` im Body eines Beschlusses (#754).

| Feld | Typ | Bedeutung |
|---|---|---|
| `used` | Bool | Standard `false`; ohne `result` bei `true` ist es `422` |
| `result` | [DecisionResult](#decisionresult)? | nötig bei `used`; bei nicht `used` wird es geleert |

### CommitteeTemplateOut

Eine Sitzungsvorlage mit ihren Rubriken (#593).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `name` | Text | Name der Vorlage |
| `title` | Text? | Titel, mit dem eine Sitzung daraus beginnt |
| `location` | Text? | Ort |
| `start_time` | Uhrzeit? | Beginn `HH:MM`, auf der Viertelstunde |
| `end_time` | Uhrzeit? | Ende `HH:MM`, auf der Viertelstunde |
| `is_default` | Bool | Standardvorlage der Gruppe, höchstens eine |
| `sections` | Liste von [CommitteeTemplateSectionOut](#committeetemplatesectionout) | Rubriken in Reihenfolge |
| `rules` | [CommitteeRulesOut](#committeerulesout) | Regeln der Ordnung (#754): Beschlussfähigkeit, Mehrheit, Stichentscheid, Unterschriftszeilen; eine Sitzung daraus kopiert sie |
| `assembly` | [AssemblyRulesOut](#assemblyrulesout) | Art der Sitzung und Regeln einer Mitgliederversammlung (#755): Fristen der Einladung und der Anträge; eine Sitzung daraus kopiert sie |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### CommitteeTemplateInput

Body von `POST /g/{slug}/committee/templates`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | ja | 1 bis 200 Zeichen |
| `title` | Text? | nein | höchstens 200 Zeichen |
| `location` | Text? | nein | höchstens 200 Zeichen |
| `start_time` | Uhrzeit? | nein | `HH:MM`, auf der Viertelstunde |
| `end_time` | Uhrzeit? | nein | `HH:MM`, auf der Viertelstunde, nicht vor `start_time` |
| `is_default` | Bool | nein | Standard der Gruppe, Standard `false`; die erste Vorlage wird ohnehin Standard |
| `sections` | Liste von [CommitteeTemplateSectionIn](#committeetemplatesectionin) | nein | Rubriken in Reihenfolge, höchstens 50 |
| `rules` | [CommitteeRulesInput](#committeerulesinput)? | nein | Regeln der Ordnung; Weggelassenes nimmt den Standard (Hälfte der Mitglieder, Online zählt, einfache Mehrheit, kein Stichentscheid, Leitung nicht aus Ämtern, Unterschriften `chair` und `minutes`) |
| `assembly` | [AssemblyRulesInput](#assemblyrulesinput)? | nein | Art und Regeln einer Mitgliederversammlung; Weggelassenes nimmt den Standard (Ausschusssitzung, keine Fristen, nicht außerordentlich) |

### CommitteeTemplatePatch

Body von `PATCH /g/{slug}/committee/templates/{committee_template_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | neuer Name, kein `null` |
| `title` | Text? | neuer Titel, `null` oder leer entfernt ihn |
| `location` | Text? | neuer Ort, `null` oder leer entfernt ihn |
| `start_time` | Uhrzeit? | neuer Beginn, `null` entfernt ihn |
| `end_time` | Uhrzeit? | neues Ende, `null` entfernt es |
| `is_default` | Bool | `true` nimmt die Markierung der bisherigen Standardvorlage, `false` lässt die Gruppe ohne Standard, kein `null` |
| `sections` | Liste von [CommitteeTemplateSectionIn](#committeetemplatesectionin) | ersetzt alle Rubriken; weggelassen bleiben sie |
| `rules` | [CommitteeRulesInput](#committeerulesinput) | nur die gesendeten Felder in `rules` ändern sich; kein `null` für die Felder |
| `assembly` | [AssemblyRulesInput](#assemblyrulesinput) | nur die gesendeten Felder ändern sich; Fristen und Form lassen sich mit `null` leeren |

### CommitteeTemplateCopyInput

Body von `POST …/committee/templates/{committee_template_id}/copy`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text? | nein | Name der Kopie, höchstens 200 Zeichen; ohne „<Name> (Kopie)“ |

### SeatOut

Ein Platz der Besetzung des Ausschusses (#593).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `membership_id` | UUID? | Mitglied der Gruppe, `null` bei einem freien Namen |
| `name` | Text? | freier Name, `null` bei einem Mitglied |
| `display_name` | Text? | Anzeigename des Mitglieds oder der freie Name |
| `short_name` | Text? | Rufname für das Protokoll („Toni“, „Anna B.“), je Gruppe einmalig |
| `function` | Text? | Funktion im Ausschuss, z. B. „Kassier“ |
| `office_id` | UUID? | Amt des Platzes (`…/offices`), `null` ohne Amt oder nach dem Löschen des Amts |
| `kind` | [SeatKind](#seatkind) | Art der Besetzung |
| `elected_on` | Datum? | Tag der Wahl oder Bestellung |
| `elected_until` | Datum? | Ende der Amtszeit |
| `position` | Zahl | Platz in der Reihenfolge, ab 0 |
| `starts_on` | Datum? | erster Tag |
| `ends_on` | Datum? | letzter Tag, `null` solange der Platz besetzt ist |
| `current` | Bool | `false`, sobald der letzte Tag vorbei ist |
| `lacks_read` | Bool? | `true`, wenn das Mitglied keine Rolle mit `ausschuss.lesen` hat und die Protokolle nicht öffnen kann; `null` bei einem Namen, einem beendeten Platz und für Aufrufer ohne `ausschuss.vorlagen` |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### SeatInput

Body von `POST /g/{slug}/committee/seats`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `membership_id` | UUID? | nein | Mitglied derselben Gruppe; gewinnt gegen `name` |
| `name` | Text? | nein | freier Name ohne Konto, höchstens 200 Zeichen; Pflicht, wenn kein Mitglied genannt ist |
| `short_name` | Text? | nein | Rufname, höchstens 100 Zeichen, je Gruppe einmalig (ohne Rücksicht auf Groß- und Kleinschreibung) |
| `function` | Text? | nein | Funktion, höchstens 200 Zeichen; leer nimmt bei einem Amt dessen Namen |
| `starts_on` | Datum? | nein | erster Tag |
| `ends_on` | Datum? | nein | letzter Tag, nicht vor `starts_on` |
| `office_id` | UUID? | nein | Amt derselben Gruppe |
| `elected_on` | Datum? | nein | Tag der Wahl oder Bestellung |
| `elected_until` | Datum? | nein | Ende der Amtszeit, nicht vor `elected_on`; leer wird mit Amt und `elected_on` aus `term_years` vorgeschlagen (nur bei `elected` und `appointed`) |
| `kind` | [SeatKind](#seatkind) | nein | Art der Besetzung, Standard `elected` |

### SeatPatch

Body von `PATCH /g/{slug}/committee/seats/{seat_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `membership_id` | UUID? | neues Mitglied; mit `membership_id` oder `name` wird die Person ersetzt, es zählt nur, was gesendet wird |
| `name` | Text? | neuer freier Name |
| `short_name` | Text? | neuer Rufname, `null` oder leer entfernt ihn |
| `function` | Text? | neue Funktion, `null` oder leer entfernt sie |
| `starts_on` | Datum? | neuer erster Tag, `null` entfernt ihn |
| `ends_on` | Datum? | letzter Tag; ein Datum lässt jemanden ausscheiden, `null` setzt den Platz wieder auf besetzt |
| `office_id` | UUID? | neues Amt, `null` löst den Platz vom Amt |
| `elected_on` | Datum? | neuer Tag der Wahl, `null` entfernt ihn |
| `elected_until` | Datum? | neues Ende der Amtszeit, `null` entfernt es (beim Ändern wird nichts vorgeschlagen) |
| `kind` | [SeatKind](#seatkind) | neue Art der Besetzung, kein `null` |

### OfficeOut

Ein Amt des Ausschusses (#753). Ämter vergeben keine Rechte.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `name` | Text | Name, je Gruppe einmalig (Groß- und Kleinschreibung zählt nicht) |
| `seats_min` | Zahl | wie viele Personen das Amt mindestens halten |
| `seats_max` | Zahl | wie viele höchstens |
| `in_committee` | Bool | `false` für Ämter außerhalb des Ausschusses, z. B. Kassenprüfung |
| `appointment` | [OfficeAppointment](#officeappointment) | gewählt oder bestellt |
| `term_years` | Zahl | Amtsdauer in Jahren |
| `is_chair` | Bool | Vorsitzamt |
| `position` | Zahl | Platz in der Reihenfolge, ab 0 |
| `bylaw_ref` | Text? | Stelle in der Satzung wie eingegeben, z. B. „§ 8 Abs. 2“ |
| `held` | Zahl | wie viele Personen das Amt heute halten |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### OfficeInput

Body von `POST /g/{slug}/committee/offices`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | ja | Name, 1 bis 200 Zeichen, je Gruppe einmalig |
| `seats_min` | Zahl | nein | Standard 1, 0 bis 50 |
| `seats_max` | Zahl | nein | Standard 1, nicht unter `seats_min`, höchstens 50 |
| `in_committee` | Bool | nein | Standard `true` |
| `appointment` | [OfficeAppointment](#officeappointment) | nein | Standard `elected` |
| `term_years` | Zahl | nein | Standard 2, 1 bis 10 |
| `is_chair` | Bool | nein | Standard `false` |
| `bylaw_ref` | Text? | nein | Stelle in der Satzung, kurzer Text |

### OfficePatch

Body von `PATCH /g/{slug}/committee/offices/{office_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | neuer Name |
| `seats_min` | Zahl | neue Mindestzahl |
| `seats_max` | Zahl | neue Höchstzahl |
| `in_committee` | Bool | neu |
| `appointment` | [OfficeAppointment](#officeappointment) | neu |
| `term_years` | Zahl | neue Amtsdauer |
| `is_chair` | Bool | neu |
| `bylaw_ref` | Text? | neuer Verweis, `null` entfernt ihn |

### MeetingKind

Art einer Sitzung (#755), Wert von `kind` in den Sitzungen.

| Wert | Bedeutung |
|---|---|
| `committee` | Sitzung des Ausschusses |
| `general_assembly` | Mitgliederversammlung |

### DecisionKind

Art eines Beschlusses (#755), Wert von `kind` in den Beschlüssen.

| Wert | Bedeutung |
|---|---|
| `general` | gewöhnlicher Beschluss |
| `discharge` | Entlastung eines Organs (`discharge_body`) |
| `bylaw_change` | Satzungsänderung; beschließt den Entwurf `bylaw_version_id` und wird mit `POST …/decisions/{decision_id}/adopt-bylaw` übernommen |

### AssemblyRulesOut

Art einer Sitzung und Regeln einer Mitgliederversammlung (#755), in Vorlagen und Sitzungen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | [MeetingKind](#meetingkind) | `committee` oder `general_assembly` |
| `notice_days` | Zahl? | Tage vor der Versammlung, bis zu denen die Einladung veröffentlicht sein muss; `null`: keine Frist |
| `notice_form` | Text? | Form der Veröffentlichung, freier Text, etwa „Amtsblatt“ |
| `motion_days` | Zahl? | Tage vor der Versammlung, bis zu denen Anträge von Mitgliedern eingehen müssen; `null`: keine Frist |
| `extraordinary` | Bool | außerordentliche Mitgliederversammlung |

### AssemblyRulesInput

Art und Regeln einer Mitgliederversammlung im Body; Weggelassenes bleibt, wie es ist. `notice_days`, `notice_form` und `motion_days` lassen sich mit `null` leeren, `null` für `kind` oder `extraordinary` ist `422`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `kind` | [MeetingKind](#meetingkind) | nein | Standard `committee` |
| `notice_days` | Zahl? | nein | 0 bis 365 |
| `notice_form` | Text? | nein | höchstens 200 Zeichen |
| `motion_days` | Zahl? | nein | 0 bis 365 |
| `extraordinary` | Bool | nein | Standard `false` |

### AssemblyWarningOut

Ein Hinweis zur Vorbereitung einer Mitgliederversammlung; er sperrt nichts.

| Feld | Typ | Bedeutung |
|---|---|---|
| `code` | Text | `notice_late` (Einladung zu spät veröffentlicht), `notice_overdue` (keine Einladung und die Frist ist abgelaufen), `late_motion` (Antrag nach der Frist) oder `bylaw_not_announced` (Satzungsänderung, die die Einladung nicht nannte) |
| `message` | Text | Text des Hinweises in der Sprache der Anfrage |
| `topic_id` | UUID? | Antrag, um den es geht |
| `decision_id` | UUID? | Beschluss, um den es geht |

### AssemblyMotionOut

Ein Antrag eines Mitglieds für die Versammlung.

| Feld | Typ | Bedeutung |
|---|---|---|
| `topic_id` | UUID | Thema des Antrags |
| `title` | Text | Titel |
| `motion_by` | Text? | wer den Antrag stellt |
| `received_on` | Datum? | Tag des Eingangs |
| `late` | Bool | nach der Antragsfrist eingegangen (verspätet; ob er zulässig ist, beurteilt Tutti nicht) |

### AssemblyTimelineOut

Die Fristen einer Mitgliederversammlung.

| Feld | Typ | Bedeutung |
|---|---|---|
| `meeting_day` | Datum | Tag der Versammlung |
| `notice_deadline` | Datum? | spätester Tag der Einladung: Tag der Versammlung minus `notice_days`; `null` ohne Frist |
| `motion_deadline` | Datum? | letzter Tag für Anträge: Tag der Versammlung minus `motion_days` |
| `published_on` | Datum? | Tag der Einladung |
| `motions` | Liste von [AssemblyMotionOut](#assemblymotionout) | Anträge für die Versammlung: Themen mit `is_motion`, die auf ihrer Tagesordnung stehen oder für ihren Tag gewünscht sind; vertrauliche nur mit `ausschuss.vertraulich` |
| `warnings` | Liste von [AssemblyWarningOut](#assemblywarningout) | Hinweise |

### MeetingAssemblyOut

Was eine Mitgliederversammlung zu einer Sitzung hinzufügt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `rules` | [AssemblyRulesOut](#assemblyrulesout) | Art und Regeln |
| `published_on` | Datum? | Tag der Einladung |
| `voters_present` | Zahl? | Stimmberechtigte Anwesende |
| `guests` | Zahl? | Gäste |
| `timeline` | [AssemblyTimelineOut](#assemblytimelineout) | Fristen mit Hinweisen |

### ElectionCandidateOut

Ein Kandidat einer Wahl.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `membership_id` | UUID? | Mitglied der Gruppe |
| `name` | Text? | freier Name, `null` bei einem Mitglied |
| `display_name` | Text? | Anzeigename |
| `votes` | Zahl? | Stimmen |
| `elected` | Bool | die gewählte Person; höchstens eine je Wahl |

### ElectionCandidateInput

Ein Kandidat im Body: ein Mitglied oder ein Name.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `membership_id` | UUID? | nein | Mitglied der Gruppe |
| `name` | Text? | nein | freier Name, höchstens 200 Zeichen |
| `votes` | Zahl? | nein | Stimmen, ab 0 |
| `elected` | Bool | nein | Standard `false` |

### ElectionOut

Das Ergebnis einer Wahl bei einer Mitgliederversammlung (#755).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `meeting_id` | UUID | Sitzung |
| `office_id` | UUID? | Amt der Gruppe, falls es eines gibt |
| `office_name` | Text | Name des Amts, wie das Protokoll ihn zeigt |
| `seat_id` | UUID? | Platz der Vorgängerin oder des Vorgängers, den die Wahl ablöst |
| `by_election` | Bool | Ersatzwahl |
| `term_starts_on` | Datum? | erster Tag der Amtszeit; `null`: Tag der Versammlung |
| `accepted` | Bool? | ob die gewählte Person die Wahl annimmt; `null`: offen |
| `position` | Zahl | Reihenfolge in der Sitzung |
| `adopted_seat_id` | UUID? | Platz, der durch die Übernahme entstand; vorher `null` |
| `adopted` | Bool | ob das Ergebnis in die Besetzung übernommen wurde |
| `candidates` | Liste von [ElectionCandidateOut](#electioncandidateout) | Kandidaten |

### ElectionInput

Body von `POST …/meetings/{meeting_id}/elections`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `office_id` | UUID? | nein | Amt der Gruppe |
| `office_name` | Text? | nein | höchstens 200 Zeichen; ohne Angabe der Name des Amts |
| `seat_id` | UUID? | nein | Platz der Vorgängerin oder des Vorgängers |
| `by_election` | Bool | nein | Standard `false` |
| `term_starts_on` | Datum? | nein | erster Tag der Amtszeit |
| `accepted` | Bool? | nein | ob die gewählte Person annimmt |
| `candidates` | Liste von [ElectionCandidateInput](#electioncandidateinput) | nein | Kandidaten, Standard leer |

### ElectionPatch

Body von `PATCH …/meetings/{meeting_id}/elections/{election_id}`. Alle Felder optional, nur gesendete ändern sich; `candidates` ersetzt die Liste.

| Feld | Typ | Bedeutung |
|---|---|---|
| `office_id` | UUID? | Amt der Gruppe |
| `office_name` | Text | Name des Amts, höchstens 200 Zeichen |
| `seat_id` | UUID? | Platz der Vorgängerin oder des Vorgängers |
| `by_election` | Bool | Ersatzwahl |
| `term_starts_on` | Datum? | erster Tag der Amtszeit |
| `accepted` | Bool? | ob die gewählte Person annimmt |
| `candidates` | Liste von [ElectionCandidateInput](#electioncandidateinput) | ersetzt die Kandidaten |

### ElectionPointOut

Ein Platz oder eine Stelle, die die Versammlung am Sitzungstag zu wählen hat.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | Text | `seat` (eine Amtszeit endet) oder `vacancy` (eine Stelle fehlt) |
| `office_id` | UUID? | Amt |
| `office_name` | Text | Name des Amts, sonst die Funktion des Platzes |
| `seat_id` | UUID? | Platz, bei `seat` |
| `reason` | Text? | warum der Platz fällig ist, wie `reason` in [DueSeatOut](#dueseatout) |
| `missing` | Zahl? | fehlende Stellen, bei `vacancy` |

### AssemblyOut

Antwort von `GET …/meetings/{meeting_id}/assembly`: die Vorbereitung einer Mitgliederversammlung.

| Feld | Typ | Bedeutung |
|---|---|---|
| `assembly` | [MeetingAssemblyOut](#meetingassemblyout) | Art, Regeln, Fristen und Hinweise |
| `elections_due` | Liste von [ElectionPointOut](#electionpointout) | was der Punkt „Wahlen“ am Sitzungstag abdecken muss |
| `elections` | Liste von [ElectionOut](#electionout) | bisher erfasste Ergebnisse |

### AssemblyTemplateOut

Antwort von `POST …/templates/general-assembly-default`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `created` | Bool | `false`, wenn die Gruppe die Vorlage schon hatte |
| `template` | [CommitteeTemplateOut](#committeetemplateout) | die Vorlage |

### BylawAdoptedOut

Antwort von `POST …/decisions/{decision_id}/adopt-bylaw`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `version_id` | UUID | beschlossene Fassung der Ordnung |
| `status` | Text | Stand der Fassung, hier `adopted` |
| `adopted_on` | Datum? | Tag des Beschlusses |

### AssemblySummaryOut

Eine Mitgliederversammlung in der Liste für Mitglieder, die die Ordnungen lesen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `title` | Text | Titel |
| `day` | Datum | Tag |
| `status` | [MeetingStatus](#meetingstatus) | Stand |
| `published_on` | Datum? | Tag der Einladung |
| `extraordinary` | Bool | außerordentlich |
| `minutes_available` | Bool | ob das abgeschlossene Protokoll gelesen werden kann |

### AssemblyPage

Antwort von `GET /g/{slug}/committee/assemblies` (#1275).

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [AssemblySummaryOut](#assemblysummaryout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### AssemblyAgendaItemOut

Ein nicht vertraulicher Punkt der Tagesordnung, ohne Vorbereitungstext.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `title` | Text | Titel |

### AssemblyAgendaSectionOut

Eine Rubrik der Tagesordnung mit ihren Punkten.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `name` | Text | Name |
| `items` | Liste von [AssemblyAgendaItemOut](#assemblyagendaitemout) | Punkte |

### AssemblyDetailOut

Eine Mitgliederversammlung, die ein Mitglied liest. Dazu alle Felder von [AssemblySummaryOut](#assemblysummaryout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `location` | Text? | Ort |
| `agenda` | Liste von [AssemblyAgendaSectionOut](#assemblyagendasectionout)? | Rubriken und nicht vertrauliche Punkte; `null`, solange die Einladung nicht veröffentlicht ist (Leser des Ausschusses sehen sie vorher) |
| `minutes` | [CommitteeMinutesOut](#committeeminutesout)? | das abgeschlossene Protokoll ohne vertrauliche Punkte; ohne `ausschuss.lesen` ohne Aufgaben, Termine, Geburtstage, Verknüpfungen und Themenlisten; `null`, solange es nicht abgeschlossen ist |

### AssemblyInvitationOut

Die Einladung zu einer Mitgliederversammlung (#971).

| Feld | Typ | Bedeutung |
|---|---|---|
| `group_name` | Text | Name der Gruppe |
| `title` | Text | Titel der Versammlung |
| `extraordinary` | Wahrheitswert | außerordentliche Versammlung |
| `day` | Datum | Tag der Versammlung |
| `start_time` | Uhrzeit? | Beginn `HH:MM`; `null` ohne Zeit |
| `end_time` | Uhrzeit? | Ende `HH:MM`; `null` ohne Zeit |
| `location` | Text? | Ort |
| `online_url` | Text? | Adresse für die Teilnahme online |
| `notice_form` | Text? | Form der Bekanntmachung, z. B. „Amtsblatt“ |
| `published_on` | Datum? | Tag der Einladung; `null` davor |
| `motion_deadline` | Datum? | letzter Tag für Anträge; `null` ohne Frist |
| `sections` | Liste von [AssemblyInvitationSectionOut](#assemblyinvitationsectionout) | Tagesordnung ohne vertrauliche Punkte |
| `announcements` | Liste von [AssemblyInvitationAnnouncementOut](#assemblyinvitationannouncementout) | angekündigte Satzungsänderungen |
| `text` | Text | die Einladung als Text für Amtsblatt oder Website, UTF-8, wie Seite und Textdatei |
| `filename` | Text | Dateiname des PDFs der Einladung |

### AssemblyInvitationSectionOut

Eine Überschrift der Tagesordnung in der Einladung.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Name der Rubrik |
| `points` | Liste von Text | Titel der Punkte, die nicht vertraulich sind |

### AssemblyInvitationAnnouncementOut

Eine Änderung der Satzung, die die Tagesordnung ankündigt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `statute` | Text | Titel der Ordnung |
| `version` | Text | Name der neuen Fassung |

### MinutesAssemblyOut

Fristen, Tag der Einladung und Anwesende einer Mitgliederversammlung im Protokoll.

| Feld | Typ | Bedeutung |
|---|---|---|
| `extraordinary` | Bool | außerordentlich |
| `notice_days` | Zahl? | Tage vor der Versammlung für die Einladung |
| `notice_form` | Text? | Form der Veröffentlichung |
| `motion_days` | Zahl? | Tage vor der Versammlung für Anträge |
| `published_on` | Datum? | Tag der Einladung |
| `voters_present` | Zahl? | Stimmberechtigte Anwesende |
| `guests` | Zahl? | Gäste |

### MinutesCandidateOut

Ein Kandidat einer Wahl im Protokoll.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text? | Anzeigename |
| `votes` | Zahl? | Stimmen |
| `elected` | Bool | gewählt |

### MinutesElectionOut

Ein Wahlergebnis im Protokoll.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `office` | Text | Name des Amts, wie das Protokoll ihn zeigt |
| `by_election` | Bool | Ersatzwahl |
| `term_starts_on` | Datum? | erster Tag der Amtszeit |
| `accepted` | Bool? | ob die gewählte Person annahm |
| `adopted` | Bool | ob das Ergebnis in die Besetzung übernommen wurde |
| `candidates` | Liste von [MinutesCandidateOut](#minutescandidateout) | Kandidaten |

### CutoffSource

Woher der Stichtag der fälligen Wahlen stammt.

| Wert | Bedeutung |
|---|---|
| `given` | Parameter `cutoff` der Anfrage |
| `setting` | Einstellung `next_assembly_on` |
| `default` | heute plus ein Jahr |

### ElectionsDueOut

Antwort von `GET …/committee/elections-due`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `cutoff` | Datum | der angewendete Stichtag |
| `source` | [CutoffSource](#cutoffsource) | woher er stammt |
| `seats` | Liste von [DueSeatOut](#dueseatout) | fällige Plätze |
| `vacancies` | Liste von [VacancyOut](#vacancyout) | Ämter unter ihrer Mindestzahl |

### DueSeatOut

Ein Platz, der zur Wahl ansteht.

| Feld | Typ | Bedeutung |
|---|---|---|
| `seat_id` | UUID | Id des Platzes |
| `office_id` | UUID? | Amt, `null` ohne Amt |
| `office_name` | Text? | Name des Amts, sonst die Funktion des Platzes |
| `membership_id` | UUID? | Mitglied, `null` bei einem freien Namen |
| `person` | Text? | Name der Person |
| `kind` | [SeatKind](#seatkind) | Art der Besetzung |
| `elected_on` | Datum? | Tag der Wahl |
| `elected_until` | Datum? | Ende der Amtszeit |
| `reason` | Text | `term_ends` (Amtszeit endet bis zum Stichtag), `by_election` oder `acting` (immer fällig) |
| `overdue` | Bool | die Amtszeit ist schon vorbei und die Person hält den Platz noch |
| `appointed` | Bool | `true`: der Ausschuss bestellt das Amt selbst, `false`: die Mitgliederversammlung wählt (auch ohne Amt) |

### VacancyOut

Ein Amt unter seiner Mindestzahl.

| Feld | Typ | Bedeutung |
|---|---|---|
| `office_id` | UUID | Id des Amts |
| `office_name` | Text | Name |
| `held` | Zahl | wie viele es jetzt halten |
| `missing` | Zahl | wie viele bis `seats_min` fehlen |
| `appointed` | Bool | `true`: der Ausschuss bestellt das Amt selbst, `false`: die Mitgliederversammlung wählt |

### HintOut

Ein Hinweis zur Besetzung der Ämter; er sperrt nichts.

| Feld | Typ | Bedeutung |
|---|---|---|
| `code` | Text | `many_offices` (Personen mit mehr als zwei Ämtern), `chair_staffing` (Vorsitzämter mit weniger als zwei Personen besetzt), `auditor_in_committee` (Amt außerhalb des Ausschusses und eines darin), `no_read` (Personen im Ausschuss ohne Rolle mit `ausschuss.lesen`; nur für Aufrufer mit `ausschuss.vorlagen`), `overstaffed` (Ämter mit mehr laufenden Plätzen als `seats_max`, immer aktiv; `people` nennt die Namen der Ämter), `no_office` (Personen mit einem Platz ohne Amt, obwohl die Gruppe Ämter führt; sie zählen nicht zum Ausschuss, immer aktiv, #1453) |
| `message` | Text | Meldung in der Sprache der Anfrage |
| `people` | Liste von Text | betroffene Personen |

### ChronicleOut

Eine Person in einem Amt für einen Zeitraum, Eintrag von `GET …/offices/history`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `seat_id` | UUID | Id des Platzes |
| `office_id` | UUID? | Amt, `null` ohne Amt oder nach dem Löschen |
| `office_name` | Text | Name des Amts, sonst die Funktion |
| `membership_id` | UUID? | Mitglied, `null` bei einem freien Namen |
| `person` | Text? | Name der Person |
| `kind` | [SeatKind](#seatkind) | Art der Besetzung |
| `starts_on` | Datum? | erster Tag: `starts_on` des Platzes, sonst der Wahltag |
| `ends_on` | Datum? | letzter Tag, `null` solange der Platz besetzt ist |
| `elected_on` | Datum? | Tag der Wahl |
| `elected_until` | Datum? | Ende der Amtszeit |
| `current` | Bool | die Person hält den Platz heute; `false` auch, solange er erst später beginnt |

### ChroniclePage

Antwort von `GET /g/{slug}/committee/offices/history`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [ChronicleOut](#chronicleout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### OfficeSettingsBody

Einstellungen der Ämter einer Gruppe, Antwort und Body von `…/office-settings`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `next_assembly_on` | Datum? | nein | Tag der nächsten Mitgliederversammlung von Hand; leer heißt ein Jahr ab heute |
| `hint_many_offices` | Bool | nein | Hinweis `many_offices` zeigen, Standard `true` |
| `hint_chair_staffing` | Bool | nein | Hinweis `chair_staffing` zeigen, Standard `true` |
| `hint_auditor_in_committee` | Bool | nein | Hinweis `auditor_in_committee` zeigen, Standard `true` |

### OfficeAppointment

Wie ein Amt besetzt wird, `appointment` in `OfficeOut`.

| Wert | Bedeutung |
|---|---|
| `elected` | von der Mitgliederversammlung gewählt |
| `appointed` | vom Ausschuss bestellt |

### SeatKind

Art der Besetzung eines Platzes, `kind` in `SeatOut`, `DueSeatOut` und `ChronicleOut`.

| Wert | Bedeutung |
|---|---|
| `elected` | gewählt |
| `appointed` | bestellt |
| `by_election` | Ersatzwahl; gilt bis zur nächsten ordentlichen Mitgliederversammlung und ist bei jeder fällig |
| `acting` | kommissarisch; gilt bis zur nächsten ordentlichen Mitgliederversammlung und ist bei jeder fällig |

### MeetingStatus

Stand einer Sitzung (#594), Wert von `status` in `CommitteeMeetingSummaryOut`.

| Wert | Bedeutung |
|---|---|
| `planned` | geplant |
| `running` | läuft |
| `review` | Protokoll in Durchsicht |
| `signing` | Protokoll geschlossen, wartet auf die Unterschriften (#756); nach der letzten wird es `final` |
| `final` | abgeschlossen; geschlossen |
| `cancelled` | abgesagt |

In `signing` und `final` ist das Protokoll geschlossen: Änderungen antworten mit `409`. Aus `signing` wird nach der letzten Unterschrift `final`; Wieder öffnen aus beiden führt nach `review` und lässt die Unterschriften verfallen. Im Kopf einer früheren Fassung (`GET …/versions/{version_id}/minutes`) steht zusätzlich `status: superseded`.

### AttendanceStatus

Teilnahme einer Person an einer Sitzung, `status` in `CommitteeAttendanceOut`.

| Wert | Bedeutung |
|---|---|
| `expected` | erwartet (Anfangswert aus der Besetzung) |
| `present` | anwesend |
| `online` | online dabei |
| `excused` | entschuldigt |
| `absent` | abwesend |
| `guest` | Gast |

`PUT …/attendance/me` nimmt nur `present`, `online` und `excused` an.

### CommitteePersonOut

Eine Person des Protokolls: Mitglied der Gruppe oder freier Name.

| Feld | Typ | Bedeutung |
|---|---|---|
| `membership_id` | UUID? | Mitglied der Gruppe, `null` bei einem Namen |
| `name` | Text? | freier Name, `null` bei einem Mitglied |
| `display_name` | Text? | Name des Mitglieds oder der freie Text |

### CommitteeItemOut

Ein Punkt der Tagesordnung (#594).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `section_id` | UUID | Abschnitt der Sitzung |
| `topic_id` | UUID? | Thema des Themenspeichers, um das es geht |
| `number` | Zahl | Nummer unter den Punkten, die der Aufrufer sieht, ab 1 (vertrauliche Punkte ohne `ausschuss.vertraulich` zählen nicht mit); sie ordnet die Punkte über die ganze Tagesordnung, ohne Lücken. Eine rohe Position gibt es nicht, sie würde vertrauliche Punkte als Lücken verraten |
| `title` | Text | Titel |
| `preparation` | Text? | Markdown, vor der Sitzung geschrieben |
| `result` | Text? | Markdown, in der Sitzung ergänzt |
| `confidential` | Bool | vertraulich; nur mit `ausschuss.vertraulich` sichtbar |
| `outcome` | Text | Ausgang: `open`, `done` oder `deferred` |
| `version` | Zahl | zählt jede Änderung; wird bei einer Änderung zurückgesendet |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |
| `links` | Liste von [CommitteeProjectLinkOut](#committeeprojectlinkout) | verknüpfte Projekte der Organisation (#772), in der Reihenfolge der Anlage |

### CommitteeSectionOut

Eine Rubrik innerhalb einer Sitzung mit ihren Punkten.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Abschnitts |
| `rubric_id` | UUID? | Rubrik, aus der er entstand |
| `name` | Text | Name, bei der Anlage von der Rubrik kopiert |
| `position` | Zahl | Platz in der Reihenfolge, ab 0 |
| `blocks` | Liste von Text | Bausteine: `appointments`, `birthdays` |
| `appointments` | Liste von [BlockAppointmentOut](#blockappointmentout) | Inhalt des Bausteins `appointments`: die kommenden zugesagten Termine ab dem Tag der Sitzung und jede Einladung ohne Entscheidung; leer ohne den Baustein. Eine abgeschlossene Sitzung zeigt den Stand beim Abschluss |
| `birthdays` | Liste von [BlockBirthdayOut](#blockbirthdayout) | Inhalt des Bausteins `birthdays`: vom Tag der Sitzung bis zur nächsten Sitzung (ohne sie sechs Wochen); leer ohne den Baustein und nach dem Abschluss des Protokolls (#1112) |
| `items` | Liste von [CommitteeItemOut](#committeeitemout) | die Punkte, die der Aufrufer sieht, in Reihenfolge |

### AppointmentOrigin

Herkunft eines Termins (#596), `origin` in den Terminmodellen.

| Wert | Bedeutung |
|---|---|
| `own` | eigener Termin des Ausschusses; Status nur `accepted` oder `cancelled` |
| `invitation` | Einladung von außen; durchläuft `open`, `polling`, `accepted`, `declined`, `cancelled` |

### AppointmentStatus

Stand eines Termins, `status` in den Terminmodellen und Filter von `GET …/committee/appointments`.

| Wert | Bedeutung |
|---|---|
| `open` | Einladung ohne Entscheidung |
| `polling` | der Ausschuss klärt noch, wer kann |
| `accepted` | zugesagt (eigener Termin: findet statt) |
| `declined` | abgesagt (nur Einladung) |
| `cancelled` | findet nicht statt |

### Serenade

Ständchen bei einem Geburtstag, `serenade` in den Geburtstagsmodellen.

| Wert | Bedeutung |
|---|---|
| `wanted` | gewünscht |
| `unwanted` | nicht gewünscht |
| `unknown` | unbekannt (Standard) |

### BlockAppointmentOut

Ein Termin oder eine Einladung im Baustein `appointments` einer Sitzung (`CommitteeSectionOut.appointments`). Eine abgeschlossene Sitzung zeigt den Stand beim Abschluss. Uhrzeiten als `HH:MM`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `title` | Text | Titel |
| `host` | Text? | Veranstalter |
| `location` | Text? | Ort |
| `starts_on` | Datum | erster Tag |
| `ends_on` | Datum? | letzter Tag |
| `start_time` | Uhrzeit? | Beginn `HH:MM` |
| `end_time` | Uhrzeit? | Ende `HH:MM` |
| `meeting_point` | Text? | Treffpunkt |
| `meeting_time` | Uhrzeit? | Uhrzeit des Treffens `HH:MM` |
| `origin` | Text | [`AppointmentOrigin`](#appointmentorigin) |
| `status` | Text | [`AppointmentStatus`](#appointmentstatus) |
| `reply_sent` | Bool? | Antwort gesendet |
| `terms` | Text? | Bedingungen |

### BlockBirthdayOut

Ein Geburtstag im Baustein `birthdays` einer Sitzung (`CommitteeSectionOut.birthdays`).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `name` | Text | Name |
| `day` | Datum | Tag |
| `age` | Zahl? | Alter, das erreicht wird |
| `member_kind` | Text? | `active` (aktiv), `supporting` (fördernd) oder `honorary` (Ehrenmitglied) |
| `gift_amount` | Dezimalzahl als Text? | Betrag in Euro, z. B. `30.00` |
| `serenade` | Text? | [`Serenade`](#serenade) |
| `visitors` | Text? | wer hingeht |
| `done` | Bool? | erledigt |

### CommitteeProjectOut

Das Projekt der Organisation, zu dem ein Termin gehört.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Projekts |
| `name` | Text | Name |

### CommitteeAppointmentHintOut

Hinweis, dass ein Termin mit einem anderen zusammenfällt oder nahe liegt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | Text | `overlap` (gleicher Tag, Zeiten überschneiden sich oder sind unbekannt) oder `same_weekend` |
| `appointment_id` | UUID | der andere Termin |
| `title` | Text | Titel des anderen Termins |

### CommitteeAppointmentOut

Ein Termin oder eine Einladung (#596). Kein `version`: Die letzte Änderung gewinnt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `title` | Text | Titel |
| `host` | Text? | Veranstalter |
| `location` | Text? | Ort |
| `starts_on` | Datum | erster Tag |
| `ends_on` | Datum? | letzter Tag eines Termins über mehrere Tage |
| `start_time` | Uhrzeit? | Beginn `HH:MM` |
| `end_time` | Uhrzeit? | Ende `HH:MM` |
| `meeting_point` | Text? | wo sich die Gruppe vor der Abfahrt trifft |
| `meeting_time` | Uhrzeit? | wann sich die Gruppe trifft oder abfährt, `HH:MM` |
| `origin` | Text | [`AppointmentOrigin`](#appointmentorigin) |
| `status` | Text | [`AppointmentStatus`](#appointmentstatus) |
| `reply_sent` | Bool | Antwort auf die Einladung gesendet; nur bei zugesagter oder abgesagter Einladung `true` möglich, ein Statuswechsel setzt es zurück |
| `terms` | Text? | Bedingungen: Gage, Rabatt, Gegenbesuch (Markdown) |
| `note` | Text? | Markdown |
| `project` | [CommitteeProjectOut](#committeeprojectout)? | Projekt der Organisation; `null` ohne Projekt und für Aufrufer ohne `organisation.lesen` |
| `hints` | Liste von [CommitteeAppointmentHintOut](#committeeappointmenthintout) | Überschneidungen mit den anderen Terminen derselben Antwort |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### CommitteeAppointmentPage

Antwort von `GET /g/{slug}/committee/appointments`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [CommitteeAppointmentOut](#committeeappointmentout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### CommitteeAppointmentInput

Body von `POST /g/{slug}/committee/appointments`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `title` | Text | ja | 1 bis 200 Zeichen |
| `starts_on` | Datum | ja | erster Tag |
| `ends_on` | Datum? | nein | letzter Tag, nicht vor `starts_on` |
| `start_time` | Uhrzeit? | nein | `HH:MM`, auf eine Viertelstunde |
| `end_time` | Uhrzeit? | nein | `HH:MM`, auf eine Viertelstunde |
| `host` | Text? | nein | höchstens 200 Zeichen |
| `location` | Text? | nein | höchstens 200 Zeichen |
| `meeting_point` | Text? | nein | höchstens 200 Zeichen |
| `meeting_time` | Uhrzeit? | nein | `HH:MM`, auf eine Viertelstunde |
| `origin` | Text | nein | `own` (Standard) oder `invitation`; später nicht änderbar |
| `status` | Text? | nein | Standard: `accepted` bei einem eigenen Termin, `open` bei einer Einladung; ein eigener Termin ist nur `accepted` oder `cancelled` |
| `reply_sent` | Bool | nein | Standard `false`; nur bei zugesagter oder abgesagter Einladung |
| `terms` | Text? | nein | Markdown, höchstens 50000 Zeichen |
| `note` | Text? | nein | Markdown, höchstens 50000 Zeichen |
| `project_id` | UUID? | nein | Projekt der Organisation; braucht `organisation.lesen`, sonst `422` |

### CommitteeAppointmentPatch

Body von `PATCH /g/{slug}/committee/appointments/{appointment_id}`. Alle Felder optional, nur gesendete ändern sich; `null` leert die optionalen Felder, `title`, `starts_on` und `reply_sent` nehmen es nicht.

| Feld | Typ | Bedeutung |
|---|---|---|
| `title` | Text | 1 bis 200 Zeichen |
| `starts_on` | Datum | erster Tag |
| `ends_on` | Datum? | letzter Tag |
| `start_time` | Uhrzeit? | `HH:MM`, auf eine Viertelstunde |
| `end_time` | Uhrzeit? | `HH:MM`, auf eine Viertelstunde |
| `host` | Text? | höchstens 200 Zeichen |
| `location` | Text? | höchstens 200 Zeichen |
| `meeting_point` | Text? | höchstens 200 Zeichen |
| `meeting_time` | Uhrzeit? | `HH:MM`, auf eine Viertelstunde |
| `status` | Text | [`AppointmentStatus`](#appointmentstatus); ein Wechsel setzt `reply_sent` zurück, außer es wird mitgesendet |
| `reply_sent` | Bool | nur bei zugesagter oder abgesagter Einladung |
| `terms` | Text? | Markdown, höchstens 50000 Zeichen |
| `note` | Text? | Markdown, höchstens 50000 Zeichen |
| `project_id` | UUID? | `null` entfernt das Projekt; ein Projekt setzen braucht `organisation.lesen` |

### CommitteeBirthdayOut

Ein Geburtstag (#596). Kein `version`, kein eigener Verlauf. Er wird ein Jahr nach seinem Tag gelöscht.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `name` | Text | Name |
| `day` | Datum | Tag des Geburtstags |
| `age` | Zahl? | Alter, das erreicht wird |
| `member_kind` | Text? | `active` (aktiv), `supporting` (fördernd) oder `honorary` (Ehrenmitglied) |
| `gift_amount` | Dezimalzahl als Text? | Betrag für das Geschenk in Euro als Text mit zwei Nachkommastellen, z. B. `30.00` |
| `serenade` | Text | [`Serenade`](#serenade) |
| `visitors` | Text? | wer hingeht |
| `done` | Bool | erledigt |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### CommitteeBirthdayPage

Antwort von `GET /g/{slug}/committee/birthdays` (#1275).

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [CommitteeBirthdayOut](#committeebirthdayout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### RegisterBirthdayOut

Ein runder Geburtstag aus der Mitgliederkartei (#721, #960), Antwort von `GET …/committee/birthdays/register`. Ohne Geburtsjahr.

| Feld | Typ | Bedeutung |
|---|---|---|
| `person_id` | UUID | Id der Person in der Kartei |
| `name` | Text | Vor- und Nachname |
| `day` | Datum | der Geburtstag in dem Jahr, in das er fällt |
| `age` | Zahl | Alter, das erreicht wird |
| `member_kind` | Text | `active`, `supporting` oder `honorary` |
| `taken` | Bool | der Ausschuss hat schon einen Geburtstag mit diesem Namen und Tag |

### RegisterBirthdayTake

Body von `POST …/committee/birthdays/from-register` (#960).

| Feld | Typ | Bedeutung |
|---|---|---|
| `person_id` | UUID | Id der Person, aus `GET …/committee/birthdays/register` |
| `day` | Datum | Tag des Geburtstags, wie die Liste ihn zeigt |

### CommitteeBirthdayInput

Body von `POST /g/{slug}/committee/birthdays`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | ja | 1 bis 200 Zeichen |
| `day` | Datum | ja | Tag |
| `age` | Zahl? | nein | 0 bis 150 |
| `member_kind` | Text? | nein | `active`, `supporting` oder `honorary`, sonst `422` |
| `gift_amount` | Dezimalzahl als Text? | nein | Euro, nicht negativ |
| `serenade` | Text | nein | `wanted`, `unwanted` oder `unknown` (Standard) |
| `visitors` | Text? | nein | höchstens 50000 Zeichen |
| `done` | Bool | nein | Standard `false` |

### CommitteeBirthdayPatch

Body von `PATCH /g/{slug}/committee/birthdays/{birthday_id}`. Alle Felder optional, nur gesendete ändern sich; `null` leert `age`, `member_kind`, `gift_amount` und `visitors`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | 1 bis 200 Zeichen |
| `day` | Datum | Tag |
| `age` | Zahl? | 0 bis 150 |
| `member_kind` | Text? | `active`, `supporting` oder `honorary` |
| `gift_amount` | Dezimalzahl als Text? | Euro, nicht negativ |
| `serenade` | Text | `wanted`, `unwanted` oder `unknown` |
| `visitors` | Text? | höchstens 50000 Zeichen |
| `done` | Bool | erledigt |

### CommitteeLetterSummaryOut

Ein Schreiben in der Liste, ohne seine Texte (#1433).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `subject` | Text | Betreff |
| `status` | Text | `draft` oder `sent` |
| `written_on` | Datum | Datum über dem Betreff |
| `sent_on` | Datum? | Tag, an dem es als verschickt markiert wurde |
| `project` | [CommitteeProjectOut](#committeeprojectout)? | Projekt der Organisation; `null` ohne Projekt und für Aufrufer ohne `organisation.lesen` |
| `recipient_names` | Liste von Text | Namen der Empfänger |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### CommitteeLetterPage

Antwort von `GET /g/{slug}/committee/letters`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [CommitteeLetterSummaryOut](#committeelettersummaryout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### CommitteeLetterOut

Ein Schreiben mit Texten und Empfängern (#1433). Kein `version`: Die letzte Änderung gewinnt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `subject` | Text | Betreff |
| `status` | Text | `draft` oder `sent` |
| `salutation` | Text? | Anrede für Empfänger ohne eigene |
| `body` | Text? | Markdown |
| `place` | Text? | Ort neben dem Datum |
| `written_on` | Datum | Datum über dem Betreff |
| `closing` | Text? | Gruß |
| `signer` | Text? | Name unter der Unterschrift |
| `signer_role` | Text? | Amt unter dem Namen |
| `sent_on` | Datum? | Tag, an dem es als verschickt markiert wurde |
| `project` | [CommitteeProjectOut](#committeeprojectout)? | Projekt der Organisation; `null` ohne Projekt und für Aufrufer ohne `organisation.lesen` |
| `recipients` | Liste von [LetterRecipientOut](#letterrecipientout) | jeder bekommt ein eigenes Schreiben; leer für ein Blatt ohne Anschrift |
| `open_points` | Liste von [LetterOpenPointOut](#letteropenpointout) | Platzhalter ohne Wert, bei einem verschickten Schreiben leer |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### LetterRecipientOut

Ein Empfänger eines Schreibens.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id, auch für `recipient_id` beim PDF |
| `address_id` | UUID? | Eintrag im Adressbuch, dem er als Entwurf folgt |
| `name` | Text | Verein oder Name, erste Zeile der Anschrift |
| `contact_person` | Text? | Ansprechperson |
| `address` | Text? | Anschrift als Zeilen |
| `email` | Text? | E-Mail-Adresse |
| `salutation` | Text? | eigene Anrede, `null` nimmt die des Schreibens |

### LetterOpenPointOut

Ein Platzhalter ohne Wert.

| Feld | Typ | Bedeutung |
|---|---|---|
| `placeholder` | Text | Name ohne Klammern, etwa `uhrzeit` |
| `recipient` | Text? | Empfänger, bei dem der Wert fehlt, `null` für das ganze Schreiben |

### CommitteeLetterInput

Body von `POST /g/{slug}/committee/letters`. Was nicht gesendet wird, kommt aus der Vorlage oder dem letzten Schreiben.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `letter_template_id` | UUID? | nein | Vorlage, aus der das Schreiben entsteht |
| `subject` | Text? | nein | Betreff, höchstens 200 Zeichen; nötig ohne eine Vorlage mit Betreff |
| `salutation` | Text? | nein | Anrede für Empfänger ohne eigene, höchstens 200 Zeichen |
| `body` | Text? | nein | Markdown, höchstens 50000 Zeichen; Platzhalter `{projekt}`, `{tag}`, `{ort}` (aus dem Projekt), `{uhrzeit}` (von Hand), `{verein}`, `{ansprechperson}` (je Empfänger) |
| `place` | Text? | nein | Ort neben dem Datum, höchstens 200 Zeichen |
| `written_on` | Datum | nein | Datum über dem Betreff, Standard heute |
| `closing` | Text? | nein | Gruß, höchstens 200 Zeichen |
| `signer` | Text? | nein | Name unter der Unterschrift, höchstens 200 Zeichen |
| `signer_role` | Text? | nein | Amt unter dem Namen, höchstens 200 Zeichen |
| `project_id` | UUID? | nein | Projekt der Organisation; braucht `organisation.lesen`, sonst `422` |
| `recipients` | Liste von [LetterRecipientInput](#letterrecipientinput) | nein | ganze Liste in ihrer Reihenfolge, höchstens 100 |

### CommitteeLetterPatch

Body von `PATCH /g/{slug}/committee/letters/{letter_id}`. Alle Felder optional, nur gesendete ändern sich; `null` leert die Felder mit `?`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `subject` | Text | 1 bis 200 Zeichen |
| `salutation` | Text? | Anrede für Empfänger ohne eigene, höchstens 200 Zeichen |
| `body` | Text? | Markdown, höchstens 50000 Zeichen; Platzhalter `{projekt}`, `{tag}`, `{ort}` (aus dem Projekt), `{uhrzeit}` (von Hand), `{verein}`, `{ansprechperson}` (je Empfänger) |
| `place` | Text? | Ort neben dem Datum, höchstens 200 Zeichen |
| `written_on` | Datum | Datum über dem Betreff |
| `closing` | Text? | Gruß, höchstens 200 Zeichen |
| `signer` | Text? | Name unter der Unterschrift, höchstens 200 Zeichen |
| `signer_role` | Text? | Amt unter dem Namen, höchstens 200 Zeichen |
| `project_id` | UUID? | `null` entfernt das Projekt; ein Projekt setzen braucht `organisation.lesen` |
| `recipients` | Liste von [LetterRecipientInput](#letterrecipientinput) | ersetzt die ganze Liste, höchstens 100 |

### LetterRecipientInput

Ein Empfänger in der Liste eines Schreibens.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `id` | UUID? | nein | Id eines Empfängers, den das Schreiben schon hat |
| `address_id` | UUID? | nein | Eintrag im Adressbuch; seine Angaben gelten, die Felder darunter werden ignoriert. `null` für eigene Angaben |
| `name` | Text? | nein | Verein oder Name, höchstens 200 Zeichen; nötig ohne `address_id` |
| `contact_person` | Text? | nein | Ansprechperson, höchstens 200 Zeichen |
| `address` | Text? | nein | Straße, Postleitzahl und Ort als Zeilen, höchstens 6 Zeilen und 500 Zeichen |
| `email` | Text? | nein | höchstens 254 Zeichen |
| `salutation` | Text? | nein | Anrede als ganze Zeile, etwa `Liebe Erika,`, höchstens 200 Zeichen |

### LetterTemplateOut

Eine Briefvorlage (#1433).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `name` | Text | Name |
| `subject` | Text? | Betreff mit Platzhaltern |
| `salutation` | Text? | Anrede für Empfänger ohne eigene |
| `body` | Text? | Markdown mit Platzhaltern |
| `closing` | Text? | Gruß |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### LetterTemplateInput

Body von `POST /g/{slug}/committee/letter-templates`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | ja | 1 bis 200 Zeichen |
| `subject` | Text? | nein | Betreff mit Platzhaltern, höchstens 200 Zeichen |
| `salutation` | Text? | nein | Anrede für Empfänger ohne eigene, höchstens 200 Zeichen |
| `body` | Text? | nein | Markdown, höchstens 50000 Zeichen; Platzhalter `{projekt}`, `{tag}`, `{ort}` (aus dem Projekt), `{uhrzeit}` (von Hand), `{verein}`, `{ansprechperson}` (je Empfänger) |
| `closing` | Text? | nein | Gruß, höchstens 200 Zeichen |

### LetterTemplatePatch

Body von `PATCH /g/{slug}/committee/letter-templates/{letter_template_id}`. Alle Felder optional, nur gesendete ändern sich; `null` leert die Felder mit `?`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | 1 bis 200 Zeichen |
| `subject` | Text? | Betreff mit Platzhaltern, höchstens 200 Zeichen |
| `salutation` | Text? | Anrede für Empfänger ohne eigene, höchstens 200 Zeichen |
| `body` | Text? | Markdown, höchstens 50000 Zeichen; Platzhalter `{projekt}`, `{tag}`, `{ort}` (aus dem Projekt), `{uhrzeit}` (von Hand), `{verein}`, `{ansprechperson}` (je Empfänger) |
| `closing` | Text? | Gruß, höchstens 200 Zeichen |

### LetterSettingsBody

Absender und Fußzeile der Schreiben (#1433), Body und Antwort von `…/committee/letter-settings`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `sender` | Text | nein | kleine Zeile über der Anschrift, höchstens 200 Zeichen, Standard leer |
| `footer` | Text | nein | Zeilen am Fuß jeder Seite, eine Leerzeile beginnt die nächste von höchstens drei Spalten; höchstens 1000 Zeichen, Standard leer |

### CommitteeAttendanceOut

Wie eine Person bei einer Sitzung erwartet wird oder teilnahm.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Eintrags |
| `membership_id` | UUID? | Mitglied, `null` bei einem Namen |
| `name` | Text? | freier Name |
| `display_name` | Text? | Anzeigename |
| `status` | [AttendanceStatus](#attendancestatus) | Teilnahme |

### CommitteeMeetingSummaryOut

Eine Sitzung in der Liste (#594).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `title` | Text | Titel |
| `day` | Datum | Tag |
| `start_time` | Uhrzeit? | Beginn `HH:MM` |
| `end_time` | Uhrzeit? | Ende `HH:MM` |
| `location` | Text? | Ort |
| `online_url` | Text? | Link zur Online-Teilnahme |
| `status` | [MeetingStatus](#meetingstatus) | Stand |
| `items` | Zahl | Punkte, die der Aufrufer sieht |
| `imported` | bool | übernommene Sitzung (altes Protokoll, #603): ohne Besetzung, mit dem Original als Dokument; offen steht sie im Status `review`, abgeschlossen wird sie mit `import-close` |
| `kind` | [MeetingKind](#meetingkind) | Art der Sitzung: `committee` oder `general_assembly` (#755) |
| `published_on` | Datum? | Tag, an dem die Einladung zur Mitgliederversammlung veröffentlicht wurde (#755) |
| `voters_present` | Zahl? | Stimmberechtigte, die bei der Mitgliederversammlung anwesend waren (#755) |
| `guests` | Zahl? | Gäste der Mitgliederversammlung, optional (#755) |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### CommitteeMeetingPage

Antwort von `GET /g/{slug}/committee/meetings`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [CommitteeMeetingSummaryOut](#committeemeetingsummaryout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### CommitteeMeetingOut

Eine Sitzung mit Abschnitten, Punkten und Teilnahme. Dazu alle Felder von [CommitteeMeetingSummaryOut](#committeemeetingsummaryout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `template_id` | UUID? | Vorlage, aus der sie entstand |
| `previous_meeting_id` | UUID? | vorige Sitzung |
| `chair` | [CommitteePersonOut](#committeepersonout)? | Leitung |
| `minutes_by` | [CommitteePersonOut](#committeepersonout)? | Protokoll |
| `sections` | Liste von [CommitteeSectionOut](#committeesectionout) | Abschnitte in Reihenfolge |
| `attendance` | Liste von [CommitteeAttendanceOut](#committeeattendanceout) | Teilnahme, älteste zuerst |
| `rules` | [CommitteeRulesOut](#committeerulesout) | Regeln der Ordnung, beim Anlegen aus der Vorlage kopiert (#754), änderbar, solange die Sitzung `planned` ist (#1449) |
| `quorum` | [CommitteeQuorumOut](#committeequorumout)? | Beschlussfähigkeit, live aus Besetzung und Teilnahme; ein abgeschlossenes Protokoll zeigt den Stand beim Abschluss. `null` bei übernommenen Protokollen und vor #754 abgeschlossenen |
| `assembly` | [MeetingAssemblyOut](#meetingassemblyout)? | Art und Regeln einer Mitgliederversammlung mit den Fristen (spätester Tag der Einladung, Ende der Antragsfrist) und Warnungen (#755); `null` bei einer Ausschusssitzung |

### CommitteeMeetingInput

Body von `POST /g/{slug}/committee/meetings`. Was fehlt, kommt aus der Vorlage.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `day` | Datum | ja | Tag |
| `title` | Text? | nein | höchstens 200 Zeichen; Standard der Titel der Vorlage, ohne beides `422` |
| `template_id` | UUID? | nein | Vorlage der Gruppe; ohne Angabe die Standardvorlage, falls es eine gibt |
| `start_time` | Uhrzeit? | nein | `HH:MM`, auf der Viertelstunde |
| `end_time` | Uhrzeit? | nein | `HH:MM`, auf der Viertelstunde, nicht vor `start_time` |
| `location` | Text? | nein | höchstens 200 Zeichen |
| `online_url` | Text? | nein | höchstens 500 Zeichen, nur `http://` oder `https://` (sonst `422`) |
| `chair_membership_id` | UUID? | nein | Leitung, Mitglied der Gruppe |
| `chair_name` | Text? | nein | Leitung als freier Name, höchstens 200 Zeichen |
| `minutes_by_membership_id` | UUID? | nein | Protokoll, Mitglied der Gruppe |
| `minutes_by_name` | Text? | nein | Protokoll als freier Name, höchstens 200 Zeichen |
| `imported` | bool | nein | Standard `false`; `true` legt eine übernommene Sitzung an (#603): Status `review`, Tag nicht in der Zukunft (sonst `422`), keine Besetzung als erwartet, Standardvorlage nicht angewandt |
| `assembly` | [AssemblyRulesInput](#assemblyrulesinput)? | nein | Art und Regeln einer Mitgliederversammlung zusätzlich zu denen der Vorlage; Weggelassenes bleibt wie in der Vorlage (#755) |
| `published_on` | Datum? | nein | Tag der Veröffentlichung der Einladung |
| `voters_present` | Zahl? | nein | Stimmberechtigte Anwesende, ab 0 |
| `guests` | Zahl? | nein | Gäste, ab 0 |

### CommitteeMeetingPatch

Body von `PATCH /g/{slug}/committee/meetings/{meeting_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `day` | Datum | verschiebt die Sitzung, kein `null`; nur bei Status `planned` (sonst `422`) |
| `title` | Text | 1 bis 200 Zeichen, kein `null` |
| `start_time` | Uhrzeit? | Beginn, `null` entfernt ihn |
| `end_time` | Uhrzeit? | Ende, `null` entfernt es |
| `location` | Text? | Ort, `null` entfernt ihn |
| `online_url` | Text? | Link (`http://` oder `https://`), `null` entfernt ihn |
| `chair_membership_id`, `chair_name` | UUID?, Text? | ersetzen die Leitung; das nicht gesendete Feld wird geleert |
| `minutes_by_membership_id`, `minutes_by_name` | UUID?, Text? | ersetzen das Protokoll wie die Leitung |
| `assembly` | [AssemblyRulesInput](#assemblyrulesinput) | nur die gesendeten Felder ändern sich; Fristen und Form lassen sich mit `null` leeren (#755) |
| `published_on` | Datum? | Tag der Einladung, `null` entfernt ihn |
| `voters_present` | Zahl? | Stimmberechtigte Anwesende, `null` entfernt die Angabe |
| `guests` | Zahl? | Gäste, `null` entfernt die Angabe |
| `rules` | [CommitteeRulesInput](#committeerulesinput) | Regeln der Ordnung dieser Sitzung (#1449), nur die gesendeten Felder in `rules` ändern sich, kein `null`; nur bei Status `planned` (sonst `409`) und mit `ausschuss.vorlagen` (sonst `403`) |

### CommitteeSectionInput

Body von `POST …/committee/meetings/{meeting_id}/sections`. Mindestens eines der beiden Felder ist nötig (sonst `422`).

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `rubric_id` | UUID? | nein | Rubrik der Gruppe, deren Name übernommen wird; gewinnt gegen `name`; eine Rubrik einer anderen Gruppe ist `404` |
| `name` | Text? | nein | Name einer eigenen Rubrik, 1 bis 200 Zeichen; gilt nur ohne `rubric_id` |

### CommitteeItemInput

Body von `POST …/committee/meetings/{meeting_id}/items`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `section_id` | UUID | ja | Abschnitt der Sitzung, der Punkt kommt ans Ende |
| `title` | Text | ja | 1 bis 200 Zeichen |
| `preparation` | Text? | nein | Markdown, höchstens 50000 Zeichen; ohne Angabe die Textvorgabe der Vorlage |
| `confidential` | Bool | nein | Standard `false`; `true` braucht `ausschuss.vertraulich` (`403`) |

### CommitteeItemPatch

Body von `PATCH /g/{slug}/committee/items/{committee_item_id}`. Nur gesendete Felder ändern sich.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `version` | Zahl | ja | Version, die der Aufrufer gesehen hat; eine andere antwortet mit `409` |
| `title` | Text | nein | 1 bis 200 Zeichen, kein `null` |
| `preparation` | Text? | nein | Markdown, höchstens 50000 Zeichen, `null` leert |
| `result` | Text? | nein | Markdown, höchstens 50000 Zeichen, `null` leert |
| `outcome` | Text | nein | Ausgang: `open`, `done` oder `deferred`; `deferred` legt den Punkt in den Themenspeicher. Ohne Angabe bleibt er |
| `confidential` | Bool | nein | kein `null`; `true` braucht `ausschuss.vertraulich` (`403`) |

### CommitteeMeetingOrderInput

Body von `PUT …/committee/meetings/{meeting_id}/order`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `section_ids` | Liste von UUID? | nein | Abschnitte in Reihenfolge, höchstens 200; nicht genannte behalten ihren Platz |
| `item_ids` | Objekt? | nein | Punkt-Ids je Abschnitts-Id, in Reihenfolge; ein Punkt unter einem anderen Abschnitt wandert dorthin, nicht genannte bleiben |

### CommitteeCarryOverOut

Ein offener Punkt der vorigen Sitzung, der sich übernehmen lässt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Punkts der vorigen Sitzung |
| `section_id` | UUID | sein Abschnitt dort |
| `section_name` | Text | Name dieses Abschnitts |
| `title` | Text | Titel |
| `preparation` | Text? | Vorbereitung |
| `confidential` | Bool | vertraulich; solche Punkte erscheinen nur mit `ausschuss.vertraulich` |

### CommitteeCarryOverInput

Body von `POST …/committee/meetings/{meeting_id}/carry-over`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `item_ids` | Liste von UUID | ja | Ids aus `GET …/carry-over`, 1 bis 200, jede einmal |

### CommitteeOwnAttendanceInput

Body von `PUT …/committee/meetings/{meeting_id}/attendance/me`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `status` | [AttendanceStatus](#attendancestatus) | ja | `present`, `online` oder `excused`, sonst `422` |

### CommitteeSaveAsTemplateInput

Body von `POST …/committee/meetings/{meeting_id}/save-as-template`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | ja | Name der Vorlage, 1 bis 200 Zeichen |

### CommitteeItemConflictOut

Body der Antwort `409` von `PATCH /g/{slug}/committee/items/{committee_item_id}`, wenn der Punkt inzwischen geändert wurde (#595).

| Feld | Typ | Bedeutung |
|---|---|---|
| `detail` | [CommitteeItemConflictDetail](#committeeitemconflictdetail) | Meldung und beide Stände |

### CommitteeItemConflictDetail

Das Feld `detail` von [CommitteeItemConflictOut](#committeeitemconflictout): alle Felder von [ErrorDetail](#errordetail) (`code` ist `version_conflict`) und dazu:

| Feld | Typ | Bedeutung |
|---|---|---|
| `current` | [CommitteeItemOut](#committeeitemout) | der Punkt, wie er auf dem Server jetzt steht, mit neuer `version` |
| `submitted` | Objekt | die Felder, die der Aufrufer gesendet hat (ohne `version`), damit die App beide Stände zeigen kann |

### CommitteeAttendanceEntryInput

Eine Person der Teilnehmerliste von `PUT …/committee/meetings/{meeting_id}/attendances`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `membership_id` | UUID? | nein | Mitglied der Gruppe |
| `name` | Text? | nein | freier Name (Gast), höchstens 200 Zeichen; einer von beiden ist nötig |
| `status` | [AttendanceStatus](#attendancestatus) | ja | Teilnahme |

### CommitteeAttendancesInput

Body von `PUT …/committee/meetings/{meeting_id}/attendances`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `entries` | Liste von [CommitteeAttendanceEntryInput](#committeeattendanceentryinput) | ja | die ganze Liste, höchstens 200; wer fehlt, wird entfernt; keine Person doppelt |

### CommitteeNextMeetingInput

Die nächste Sitzung, die beim Abschluss angelegt wird.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `day` | Datum | ja | Tag nach dem Tag dieser Sitzung |
| `template_id` | UUID? | nein | Vorlage der Gruppe; ohne Angabe die Standardvorlage, falls es eine gibt |

### CommitteeStatusInput

Body von `POST …/committee/meetings/{meeting_id}/status`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `status` | [MeetingStatus](#meetingstatus) | ja | gewünschter Status: `planned`, `running`, `review` oder `final`; der Abschluss (`final`) führt nach `signing`, wenn eine Unterschrift verlangt wird |
| `reason` | Text? | nein | höchstens 2000 Zeiichen; Pflicht beim Wieder öffnen (`signing` oder `final` nach `review`) |
| `next_meeting` | [CommitteeNextMeetingInput](#committeenextmeetinginput)? | nein | nächste Sitzung anlegen; nur beim Abschluss (`final`) |

### CommitteeCheckOut

Ein Hinweis vor dem Abschluss; Hinweise sperren nie.

| Feld | Typ | Bedeutung |
|---|---|---|
| `code` | Text | `items_without_result`, `tasks_without_person` oder `no_next_meeting` |
| `message` | Text | Text des Hinweises, Deutsch |
| `ids` | Liste von UUID | Punkte bzw. Aufgaben, um die es geht; leer bei `no_next_meeting` |

### MinutesMeetingOut

Kopf des Protokolls in [CommitteeMinutesOut](#committeeminutesout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Sitzung |
| `title` | Text | Titel |
| `day` | Datum | Tag |
| `start_time` | Uhrzeit? | Uhrzeit `HH:MM` |
| `end_time` | Uhrzeit? | Uhrzeit `HH:MM` |
| `location` | Text? | Ort |
| `online_url` | Text? | Online-Link |
| `chair` | Text? | Anzeigename der Leitung |
| `minutes_by` | Text? | Anzeigename der Protokollführung |
| `status` | Text | Status der Sitzung, siehe [MeetingStatus](#meetingstatus); `superseded` bei einer früheren Fassung eines geschlossenen Protokolls |
| `finalised_at` | Zeitpunkt? | gesetzt, sobald das Protokoll geschlossen ist |
| `snapshot_sha256` | Text? | Prüfsumme des geschlossenen Protokolls |
| `imported` | bool | übernommene Sitzung (#603), das Original hängt als Dokument an der Sitzung |
| `quorum` | [CommitteeQuorumOut](#committeequorumout)? | Beschlussfähigkeit (#754): bei offenem Protokoll live, danach der Stand beim Abschluss; `null` bei übernommenen und vor #754 abgeschlossenen Protokollen |
| `rules` | [CommitteeRulesOut](#committeerulesout)? | Regeln der Sitzung; `null` in vor #754 abgeschlossenen Protokollen |
| `kind` | [MeetingKind](#meetingkind)? | Art der Sitzung (#755); `null` in früher abgeschlossenen Protokollen |
| `assembly` | [MinutesAssemblyOut](#minutesassemblyout)? | Fristen, Tag der Einladung und Anwesende einer Mitgliederversammlung; sonst `null` |

### MinutesAttendanceOut

Eine Person der Teilnehmerliste im Protokoll.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text? | Name |
| `membership_id` | UUID? | Mitglied, `null` bei einem Gast |
| `status` | Text | Teilnahme, siehe [AttendanceStatus](#attendancestatus) |

### MinutesItemOut

Ein Punkt im Protokoll.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `number` | Zahl | ab 1 über die Punkte, die der Leser sieht |
| `title` | Text | Titel |
| `preparation` | Text? | Markdown, bei alten abgeschlossenen Protokollen `null` |
| `result` | Text? | Markdown, bei alten abgeschlossenen Protokollen `null` |
| `outcome` | Text | `open`, `done` oder `deferred` |
| `confidential` | Bool | vertraulich |

### MinutesSectionOut

Ein Abschnitt (Rubrik) im Protokoll.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Abschnitts |
| `name` | Text | Name |
| `position` | Zahl | Platz in der Reihenfolge |
| `blocks` | Liste von Text | Bausteine: `appointments`, `birthdays` |
| `items` | Liste von [MinutesItemOut](#minutesitemout) | die sichtbaren Punkte in Reihenfolge |

### MinutesDecisionOut

Ein Beschluss der Sitzung.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `item_id` | UUID? | zugehöriger Punkt, bei alten abgeschlossenen Protokollen `null` |
| `item_number` | Zahl? | dessen Nummer im Protokoll |
| `number` | Text? | Beschlussnummer `JJJJ-NNN` (etwa `2026-007`), vergeben beim Abschluss der Sitzung, davor `null` |
| `text` | Text | Beschlusstext |
| `result` | Text | Ergebnis |
| `votes_yes` | Zahl? | Ja-Stimmen |
| `votes_no` | Zahl? | Nein-Stimmen |
| `votes_abstain` | Zahl? | Enthaltungen |
| `amount` | Dezimalzahl als Text? | Betrag |
| `condition` | Text? | Bedingung |
| `majority` | Text? | `simple`, `two_thirds` oder `three_quarters` ([Majority](#majority)); `null` in vor #754 abgeschlossenen Protokollen |
| `casting_vote` | [MinutesCastingVoteOut](#minutescastingvoteout)? | Stichentscheid der Leitung; `null` in vor #754 abgeschlossenen Protokollen |
| `quorate` | Bool? | ob der Ausschuss beim Erfassen beschlussfähig war; `null`, wenn unbekannt |
| `kind` | [DecisionKind](#decisionkind)? | Art des Beschlusses (#755); `null` in früher abgeschlossenen Protokollen |
| `discharge_body` | Text? | entlastetes Organ |
| `announced` | Bool? | ob die Einladung die Satzungsänderung nannte |
| `confidential` | Bool | vertraulich |

### MinutesAssigneeOut

Eine zuständige Person einer Aufgabe im Protokoll.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text? | Name |
| `tentative` | Bool | nur vorläufig zugeordnet |

### MinutesTaskOut

Eine Aufgabe der Sitzung oder eine noch offene aus einer früheren.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `meeting_id` | UUID | Sitzung, in der sie entstand |
| `item_id` | UUID? | zugehöriger Punkt, bei alten abgeschlossenen Protokollen `null` |
| `item_number` | Zahl? | dessen Nummer im Protokoll |
| `title` | Text | Titel |
| `note` | Text? | Notiz, bei alten abgeschlossenen Protokollen `null` |
| `due_on` | Datum? | fällig am |
| `status` | Text | Status der Aufgabe |
| `completed_at` | Zeitpunkt? | erledigt am |
| `assignees` | Liste von [MinutesAssigneeOut](#minutesassigneeout) | Zuständige |
| `confidential` | Bool | vertraulich |

### MinutesAppointmentOut

Ein Termin vor dem Tag der Sitzung, so wie er war, als das Protokoll entstand.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `title` | Text | Titel |
| `host` | Text? | Veranstalter |
| `location` | Text? | Ort |
| `starts_on` | Datum | Beginn |
| `ends_on` | Datum? | Ende |
| `start_time` | Uhrzeit? | Uhrzeit Beginn |
| `end_time` | Uhrzeit? | Uhrzeit Ende |
| `meeting_point` | Text? | Treffpunkt |
| `meeting_time` | Uhrzeit? | Uhrzeit Treffpunkt |
| `origin` | Text | Herkunft des Termins |
| `status` | Text | Status des Termins |
| `reply_sent` | Bool? | Antwort gesendet |
| `terms` | Text? | Konditionen |

### MinutesBirthdayOut

Ein Geburtstag nach dem Tag der Sitzung.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `name` | Text | Name |
| `day` | Datum | Tag |
| `age` | Zahl? | Alter |
| `member_kind` | Text? | Art der Mitgliedschaft |
| `gift_amount` | Dezimalzahl als Text? | Betrag für das Geschenk |
| `serenade` | Text? | Ständchen |
| `visitors` | Text? | Besucher |
| `done` | Bool? | erledigt |

### MinutesLinkOut

Ein Objekt eines anderen Moduls, auf das ein Punkt verweist.

| Feld | Typ | Bedeutung |
|---|---|---|
| `item_id` | UUID | Punkt |
| `kind` | Text | Art des Objekts |
| `ref_id` | Text? | Id des Objekts; `null` ohne `organisation.lesen` (#772) |
| `label` | Text | Beschriftung |
| `taken_at` | Zeitpunkt? | wann der Stand übernommen wurde |
| `status_snapshot` | Objekt? | Stand des Objekts damals |
| `confidential` | Bool | vertraulich |

### MinutesDecisionLinkOut

Ein Projekt der Organisation, mit dem ein Beschluss verknüpft ist (#772).

| Feld | Typ | Bedeutung |
|---|---|---|
| `decision_id` | UUID | Beschluss |
| `kind` | Text | Art des Objekts, `organisation.project` |
| `ref_id` | Text? | Id des Projekts; `null` ohne `organisation.lesen` |
| `label` | Text | Name bei der Verknüpfung, `Verknüpftes Projekt` ohne `organisation.lesen` |
| `confidential` | Bool | vertraulich |

### LinkableProjectOut

Ein Projekt der Organisation, das sich verknüpfen lässt (#772).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `name` | Text | Name |
| `status` | Text | `draft`, `planning`, `running`, `done` oder `cancelled` |
| `status_label` | Text | übersetzter Name des Status |
| `detail` | Text | Art und Tag der Veranstaltung, z. B. `Veranstaltung · 12.06.2027` |
| `path` | Text | Seite des Projekts unter `/g/{slug}` der Weboberfläche |

### CommitteeProjectLinkInput

Das Projekt, das verknüpft wird (#772).

| Feld | Typ | Bedeutung |
|---|---|---|
| `project_id` | UUID | Projekt der Organisation in der Gruppe |

### CommitteeProjectLinkOut

Ein Projekt, mit dem ein Punkt oder Beschluss verknüpft ist (#772).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Verknüpfung (für `…/links/{id}`) |
| `kind` | Text | `organisation.project` |
| `project_id` | UUID? | Id des Projekts; `null` ohne `organisation.lesen` |
| `label` | Text | aktueller Name des Projekts, bei gelöschtem Projekt der Name bei der Verknüpfung, ohne `organisation.lesen` `Verknüpftes Projekt` |
| `visible` | Bool | `false`, wenn der Aufrufer nicht in die Organisation sehen darf |
| `gone` | Bool | das Projekt wurde gelöscht, die Verknüpfung bleibt |
| `status` | Text? | Status des Projekts; `null`, wenn nicht `visible` oder `gone` |
| `status_label` | Text? | übersetzter Status |
| `detail` | Text? | Art und Tag der Veranstaltung |
| `path` | Text? | Seite des Projekts unter `/g/{slug}`, sonst `null` |
| `taken_at` | Zeitpunkt? | wann der Stand übernommen wurde, `null` wenn nie |
| `adopted` | [ProjectStandOut](#projectstandout)? | der übernommene Stand (die gewählten Teile), mit dem Protokoll gespeichert; `null` wenn nie oder ohne `organisation.lesen` |
| `created_at` | Zeitpunkt | angelegt |

### ProjectStandOut

Der Stand eines Projekts, wie ihn das Protokoll übernimmt; nie Helfer, Schichten oder Kontakte.

| Feld | Typ | Bedeutung |
|---|---|---|
| `project_id` | UUID | Projekt |
| `name` | Text | Name |
| `status` | Text | Status des Projekts |
| `status_label` | Text | übersetzter Status |
| `since` | Zeitpunkt? | Zeitpunkt der vorherigen Sitzung, die das Projekt verknüpfte; `null` ohne eine, dann sind die Teile „seit“ leer |
| `checklists` | Liste von [ChecklistStandOut](#checkliststandout) | Checklisten mit Fortschritt |
| `tasks_done` | Zahl | erledigte Aufgaben; verworfene zählen nicht |
| `tasks_total` | Zahl | Aufgaben, die zählen |
| `done_tasks` | Liste von [TaskEntryOut](#taskentryout) | seit `since` erledigte Aufgaben |
| `open_tasks` | Liste von [TaskEntryOut](#taskentryout) | offene Aufgaben, die nächste Fälligkeit zuerst, höchstens 15 |
| `open_tasks_total` | Zahl | alle offenen Aufgaben, auch die nicht aufgeführten |
| `reached_milestones` | Liste von [MilestoneEntryOut](#milestoneentryout) | am oder nach dem Tag von `since` erreichte Meilensteine |
| `next_milestones` | Liste von [MilestoneEntryOut](#milestoneentryout) | die nächsten drei offenen Meilensteine |
| `notes` | Liste von [NoteEntryOut](#noteentryout) | die neuesten drei Notizen |

### ChecklistStandOut

Wie weit eine Checkliste des Projekts ist.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Name der Checkliste |
| `checked` | Zahl | abgehakte Punkte |
| `total` | Zahl | alle Punkte |
| `newly_checked` | Liste von Text | Titel der Punkte, die seit der vorherigen Sitzung abgehakt wurden |

### TaskEntryOut

Eine Aufgabe des Projekts, ohne die zuständige Person.

| Feld | Typ | Bedeutung |
|---|---|---|
| `title` | Text | Titel |
| `due_on` | Datum? | fällig am |
| `done_on` | Datum? | Tag der Erledigung (Ortszeit), `null` für eine offene Aufgabe |

### MilestoneEntryOut

Ein Meilenstein des Projekts.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Name |
| `due_on` | Datum | fällig am |
| `reached_on` | Datum? | erreicht am |

### NoteEntryOut

Eine Notiz des Projekts, gekürzt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `title` | Text | Titel |
| `noted_on` | Datum | Tag der Notiz |
| `excerpt` | Text? | die ersten Zeichen des Textes ohne Markdown-Zeichen, `""` ohne Text |

### CommitteeProjectStatusOut

Der Stand eines verknüpften Projekts jetzt, zum Ansehen vor dem Übernehmen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `link_id` | UUID | Verknüpfung |
| `gone` | Bool | das Projekt wurde gelöscht, `stand` ist `null` |
| `since` | Zeitpunkt? | Zeitpunkt der vorherigen Sitzung der Gruppe, die das Projekt verknüpfte |
| `stand` | [ProjectStandOut](#projectstandout)? | der Stand |

### CommitteeProjectAdoptInput

Was aus dem Stand eines Projekts übernommen wird.

| Feld | Typ | Bedeutung |
|---|---|---|
| `parts` | Liste von Text? | Teile, die aufgeschrieben werden: `checklists`, `tasks`, `milestones`, `notes`; ohne Angabe alle |
| `version` | Zahl? | Version des Punkts, die der Aufrufer sah; eine andere antwortet mit `409` |

### CommitteeProjectAdoptOut

Der Punkt mit dem übernommenen Text und die Verknüpfung mit dem gespeicherten Stand.

| Feld | Typ | Bedeutung |
|---|---|---|
| `item` | [CommitteeItemOut](#committeeitemout) | der Punkt mit neuem Ergebnis und neuer `version` |
| `link` | [CommitteeProjectLinkOut](#committeeprojectlinkout) | die Verknüpfung |

### ProjectDecisionOut

Ein Beschluss des Ausschusses, der mit dem Projekt verknüpft ist.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `number` | Text? | z. B. `2026-007`, `null`, solange das Protokoll offen ist |
| `text` | Text | Anfang des Beschlusses |
| `result` | Text | `accepted` oder `rejected` |

### ProjectDiscussionOut

Eine Stelle im Protokoll, an der das Projekt behandelt wurde („Besprochen im Ausschuss“).

| Feld | Typ | Bedeutung |
|---|---|---|
| `meeting_id` | UUID | Sitzung |
| `day` | Datum | Tag der Sitzung |
| `meeting_title` | Text | Titel der Sitzung |
| `item_id` | UUID? | mit dem Projekt verknüpfter Punkt, `null`, wenn nur ein Beschluss verknüpft ist |
| `item_title` | Text? | Titel des Punkts |
| `path` | Text | Seite des Punkts unter `/g/{slug}` der Weboberfläche |
| `decisions` | Liste von [ProjectDecisionOut](#projectdecisionout) | verknüpfte Beschlüsse |

### ProjectCostCenterOut

Ob ein Projekt eine Kostenstelle der Buchhaltung ist (#693).

| Feld | Typ | Bedeutung |
|---|---|---|
| `available` | Boolean | ob eine Gruppe des Vereins die Buchhaltung anhat |
| `code` | Text? | Kürzel der Kostenstelle, `null` ohne |
| `tracked` | Boolean | ob sich Buchungen dem Projekt zuordnen lassen |

### ProjectCostCenterIn

Body von `PUT …/projects/{project_id}/cost-center`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `tracked` | Boolean | `true` macht das Projekt zur Kostenstelle |

### ProjectBudgetOut

Plan und Ist eines Projekts über alle Geschäftsjahre (#701). Antwort von `GET …/projects/{project_id}/budget`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `expenses` | Dezimalzahl als Text | gebuchte Ausgaben |
| `income` | Dezimalzahl als Text | gebuchte Einnahmen |
| `open_expenses` | Dezimalzahl als Text | Ausgaben, die als Entwurf oder Vorschlag warten |
| `open_income` | Dezimalzahl als Text | Einnahmen, die als Entwurf oder Vorschlag warten |
| `planned_expenses` | Dezimalzahl als Text? | geplante Ausgaben, `null` ohne Plan |
| `planned_income` | Dezimalzahl als Text? | geplante Einnahmen, `null` ohne Plan |
| `planned_result` | Dezimalzahl als Text? | geplante Einnahmen minus geplante Ausgaben |
| `result` | Dezimalzahl als Text | Einnahmen minus Ausgaben |
| `tracked` | Boolean | `false`, solange das Projekt keine Kostenstelle ist, dann ist alles 0 |

### CommitteeMinutesOut

Das Protokoll in einem Stück. Eine geschlossene Sitzung liest aus ihrem Schnappschuss und ändert sich nie.

| Feld | Typ | Bedeutung |
|---|---|---|
| `meeting` | [MinutesMeetingOut](#minutesmeetingout) | Kopf |
| `attendance` | Liste von [MinutesAttendanceOut](#minutesattendanceout) | Teilnahme |
| `sections` | Liste von [MinutesSectionOut](#minutessectionout) | Abschnitte mit ihren Punkten |
| `decisions` | Liste von [MinutesDecisionOut](#minutesdecisionout) | Beschlüsse |
| `tasks` | Liste von [MinutesTaskOut](#minutestaskout) | Aufgaben |
| `appointments` | Liste von [MinutesAppointmentOut](#minutesappointmentout) | Termine |
| `birthdays` | Liste von [MinutesBirthdayOut](#minutesbirthdayout) | Geburtstage; leer in abgeschlossenen Protokollen (#1112), außer in vor dem 23.12.2026 abgeschlossenen |
| `links` | Liste von [MinutesLinkOut](#minuteslinkout) | Verknüpfungen der Punkte |
| `decision_links` | Liste von [MinutesDecisionLinkOut](#minutesdecisionlinkout) | Projekte, mit denen Beschlüsse verknüpft sind (#772); leer in früher abgeschlossenen Protokollen und im Sync |
| `deferred_topics` | Liste von [MinutesTopicOut](#minutestopicout) | Abschnitt „Zurückgestellt“: die Themen im Stand `deferred` beim Abschluss (bei offenem Protokoll live); ein seitdem gelöschtes Thema fehlt, ein seitdem vertrauliches fehlt ohne `ausschuss.vertraulich` (#795), ebenso eines, das erst ab dem Tag der nächsten Sitzung entstand, außer es kommt aus einem Punkt dieser Sitzung (#1089); leer bei vor #598 abgeschlossenen Protokollen |
| `wanted_topics` | Liste von [MinutesTopicOut](#minutestopicout) | Abschnitt „Gewünschte Themen“: die Themen im Stand `requested`, wie `deferred_topics` |
| `elections` | Liste von [MinutesElectionOut](#minuteselectionout) | Wahlergebnisse einer Mitgliederversammlung (#755); sonst und in früher abgeschlossenen Protokollen leer |

### ItemOutcome

Ausgang eines Punkts (#595), `outcome` in `CommitteeItemOut`, `CommitteeItemPatch` und `MinutesItemOut`.

| Wert | Bedeutung |
|---|---|
| `open` | offen |
| `done` | erledigt |
| `deferred` | verschoben; der Punkt liegt im Themenspeicher |

### CommitteeTaskStatus

Stand einer Aufgabe des Ausschusses (#597), `status` in `CommitteeTaskOut` und `CommitteeTaskPatch` und Filter von `GET …/committee/tasks`.

| Wert | Bedeutung |
|---|---|
| `open` | offen (Standard beim Anlegen) |
| `in_progress` | in Arbeit |
| `done` | erledigt; `completed_at` ist gesetzt |
| `dropped` | verworfen; zählt nicht als überfällig |

### DecisionResult

Ergebnis eines Beschlusses (#597), `result` in den Beschlussmodellen.

| Wert | Bedeutung |
|---|---|
| `accepted` | angenommen (Standard beim Anlegen) |
| `rejected` | abgelehnt |

### QuorumMode

Modus der Beschlussfähigkeit (#754), `quorum_mode` und `mode`.

| Wert | Bedeutung |
|---|---|
| `share` | ein Anteil der Mitglieder (`quorum_numerator` durch `quorum_denominator`) muss anwesend sein |
| `any` | jede Zahl genügt, `required` ist 0 |

### Majority

Mehrheit eines Beschlusses (#754), `majority` und `default_majority`; gezählt werden die gültigen Stimmen, Enthaltungen nicht.

| Wert | Bedeutung |
|---|---|
| `simple` | einfache Mehrheit |
| `two_thirds` | Zweidrittelmehrheit |
| `three_quarters` | Dreiviertelmehrheit |

### SignatureRole

Rolle einer Unterschriftszeile (#754), `signature_lines`.

| Wert | Bedeutung |
|---|---|
| `chair` | Leitung |
| `minutes` | Protokollführung |
| `other` | weitere Person |


### CommitteeTaskAssigneeOut

Eine zuständige Person einer Aufgabe (`assignees` in `CommitteeTaskOut`).

| Feld | Typ | Bedeutung |
|---|---|---|
| `label` | Text? | Name des Mitglieds, der freie Text oder der Platz (`Kassier (Anna Beispiel)`); `null`, wenn das Mitglied ausgetreten oder der Platz gelöscht ist |
| `tentative` | Bool | noch nicht geklärt, das Protokoll schreibt `Max?` |
| `membership_id` | UUID? | gesetzt, wenn die Person ein Mitglied ist |
| `seat_id` | UUID? | gesetzt, wenn die Person ein Platz der Besetzung ist; die Aufgabe gehört dann dem, der den Platz innehat |
| `name` | Text? | gesetzt, wenn die Person ein freier Name ist |

### CommitteeTaskOut

Eine Aufgabe, die aus einer Sitzung entstand (#597).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `meeting_id` | UUID | Sitzung, aus der sie entstand |
| `meeting_day` | Datum | Tag dieser Sitzung |
| `item_id` | UUID? | Tagesordnungspunkt, aus dem sie entstand |
| `title` | Text | Titel |
| `note` | Text? | Notiz, Markdown |
| `due_on` | Datum? | Frist |
| `suggested_due` | Datum? | nur bei offener Aufgabe ohne `due_on`: Tag der nächsten Sitzung als Vorschlag, nie gespeichert |
| `status` | [CommitteeTaskStatus](#committeetaskstatus) | Stand |
| `overdue` | Bool | nicht erledigt oder verworfen und die Frist liegt vor heute |
| `completed_at` | Zeitpunkt? | erledigt am |
| `assignees` | Liste von [CommitteeTaskAssigneeOut](#committeetaskassigneeout) | Zuständige |
| `handover` | [CommitteeTaskHandoverOut](#committeetaskhandoverout)? | gesetzt, wenn die Aufgabe an ein Projekt übergeben wurde (dann ist sie `done`) |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### CommitteeTaskPage

Antwort von `GET /g/{slug}/committee/tasks`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [CommitteeTaskOut](#committeetaskout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### CommitteeTaskHandoverOut

Wohin eine Aufgabe übergeben wurde (`handover` in `CommitteeTaskOut`, #597).

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | Text | Art der neuen Aufgabe, `organisation.task` |
| `id` | UUID | Id der neuen Aufgabe in ihrem Modul |
| `label` | Text? | Titel und Projekt der neuen Aufgabe; `null` ohne `organisation.lesen`, bei ausgeschalteter Organisation oder wenn die Aufgabe dort gelöscht wurde |
| `path` | Text? | Seite der neuen Aufgabe unter `/g/{slug}` der Web-App, `null` wie `label` |

### CommitteeTaskHandoverInput

Body von `POST /g/{slug}/committee/tasks/{committee_task_id}/handover`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `project_id` | UUID | ja | offenes Projekt der Organisation in der Gruppe |

### CommitteeMyTaskOut

Eine eigene Aufgabe aus einer Sitzung (#597): nichts vom Protokoll außer dem Sitzungstag.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `title` | Text | Titel |
| `due_on` | Datum? | Frist |
| `meeting_day` | Datum | Tag der Sitzung, aus der die Aufgabe entstand |
| `status` | [CommitteeTaskStatus](#committeetaskstatus) | Stand |
| `note` | Text? | Notiz, Markdown |
| `overdue` | Bool | nicht erledigt oder verworfen und die Frist liegt vor heute |
| `completed_at` | Zeitpunkt? | erledigt am |

### CommitteeMyTasksOut

Antwort von `GET /g/{slug}/committee/mine/tasks`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `open` | Liste von [CommitteeMyTaskOut](#committeemytaskout) | offen und in Arbeit, die nächste Frist zuerst |
| `recently_done` | Liste von [CommitteeMyTaskOut](#committeemytaskout) | in den letzten 14 Tagen erledigt, die jüngste zuerst |

### CommitteeOverviewItemOut

Ein Punkt der Tagesordnung der nächsten Sitzung (#600).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Punkts |
| `number` | Zahl | Nummer unter den Punkten, die der Aufrufer sieht, ab 1 |
| `title` | Text | Titel |
| `confidential` | Bool | vertraulich (nur mit `ausschuss.vertraulich` sichtbar) |
| `outcome` | Text | Ausgang: `open`, `done` oder `deferred` |

### CommitteeOverviewSectionOut

Ein Abschnitt (Rubrik) der nächsten Sitzung mit den Punkten, die der Aufrufer sieht (#600).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Abschnitts |
| `rubric_id` | UUID? | Rubrik, `null` ohne |
| `name` | Text | Name |
| `items` | Liste von [CommitteeOverviewItemOut](#committeeoverviewitemout) | die Punkte des Abschnitts |

### CommitteeNextMeetingOut

Die nächste Sitzung mit ihrer Tagesordnung (#600).

| Feld | Typ | Bedeutung |
|---|---|---|
| `meeting` | [CommitteeMeetingSummaryOut](#committeemeetingsummaryout) | die Sitzung |
| `sections` | Liste von [CommitteeOverviewSectionOut](#committeeoverviewsectionout) | alle Abschnitte in Reihenfolge, auch die ohne einen Punkt, den der Aufrufer sieht |

### CommitteeOverdueTaskOut

Eine Aufgabe des Ausschusses nach ihrer Frist (#600).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `title` | Text | Titel |
| `due_on` | Datum | Frist |
| `meeting_id` | UUID | Sitzung, aus der die Aufgabe entstand |
| `meeting_day` | Datum | Tag dieser Sitzung |
| `status` | Text | `open` oder `in_progress` |
| `assignees` | Liste von Text | Namen der Verantwortlichen |

### CommitteeClosedMinutesOut

Das zuletzt abgeschlossene Protokoll (#600).

| Feld | Typ | Bedeutung |
|---|---|---|
| `meeting` | [CommitteeMeetingSummaryOut](#committeemeetingsummaryout) | die Sitzung |
| `decisions` | Zahl | Beschlüsse, die der Aufrufer sieht |
| `tasks` | Zahl | Aufgaben, die der Aufrufer sieht |

### CommitteeOverviewOut

Antwort von `GET /g/{slug}/committee/overview` (#600). Ohne `ausschuss.vertraulich` fehlt alles Vertrauliche, auch in den Summen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `next_meeting` | [CommitteeNextMeetingOut](#committeenextmeetingout)? | die laufende, sonst die nächste geplante Sitzung; `null` ohne |
| `own_tasks` | Liste von [CommitteeMyTaskOut](#committeemytaskout) | die eigenen offenen Aufgaben, die nächste Frist zuerst, höchstens 10; leer ohne Mitgliedschaft |
| `own_total` | Zahl | Zahl der eigenen offenen Aufgaben |
| `overdue_tasks` | Liste von [CommitteeOverdueTaskOut](#committeeoverduetaskout) | überfällige Aufgaben des Ausschusses, die am längsten überfällige zuerst, höchstens 10 |
| `overdue_total` | Zahl | Zahl der überfälligen Aufgaben, die der Aufrufer sieht |
| `open_total` | Zahl | Zahl der offenen Aufgaben, die der Aufrufer sieht, überfällige eingeschlossen |
| `invitations` | Liste von [BlockAppointmentOut](#blockappointmentout) | Einladungen ohne Entscheidung (`open` oder `polling`), deren Tag nicht vorbei ist |
| `birthdays` | Liste von [BlockBirthdayOut](#blockbirthdayout) | Geburtstage von heute bis zum Tag der nächsten Sitzung, eingeschlossen |
| `birthdays_until` | Datum | letzter Tag dieser Spanne: der Tag der nächsten Sitzung, ohne sie sechs Wochen ab heute |
| `last_minutes` | [CommitteeClosedMinutesOut](#committeeclosedminutesout)? | die neueste Sitzung mit Stand `final`; `null` vor der ersten |
| `drafts` | Liste von [CommitteeMeetingSummaryOut](#committeemeetingsummaryout) | weitere Sitzungen im Stand `running`, `review` oder `signing`, die neueste zuerst |
| `topics_requested` | Zahl | eingereichte Themen, die noch auf keiner Tagesordnung stehen, wie der Aufrufer sie sieht |

### CommitteeExcerptPartOut

Ein Stück des Ausschnitts eines Treffers (#600). Nie HTML: Der Client hebt die Teile mit `marked` selbst hervor.

| Feld | Typ | Bedeutung |
|---|---|---|
| `text` | Text | reiner Text, ohne HTML und ohne Markdown-Syntax (Listen-, Überschrift- und Zitatzeichen am Zeilenanfang werden zum Trenner ` · `, Hervorhebungszeichen entfallen, ein Link behält seinen Text; andere Zeichen bleiben) |
| `marked` | Bool | ob es ein Wort ist, das die Suche gefunden hat |

### HitKind

Art eines Treffers der Suche im Ausschuss.

| Wert | Bedeutung |
|---|---|
| `item` | Punkt einer Sitzung |
| `decision` | Beschluss |
| `task` | Aufgabe |
| `topic` | Thema |
| `bylaw` | Absatz einer geltenden Ordnung |

### CommitteeSearchHitOut

Ein Treffer der Suche (#600).

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | [HitKind](#hitkind) | Art des Treffers |
| `id` | UUID | Id des Punkts, Beschlusses, der Aufgabe, des Themas oder des Absatzes |
| `title` | Text | Titel; bei einem Beschluss der Anfang des Texts |
| `title_parts` | Liste von [CommitteeExcerptPartOut](#committeeexcerptpartout) | der Titel in Teilen, gefundene Wörter mit `marked: true`; ein Teil, wenn im Titel nichts gefunden wurde |
| `excerpt` | Liste von [CommitteeExcerptPartOut](#committeeexcerptpartout) | wo die Wörter standen; leer ohne Text |
| `year` | Zahl | Jahr der Sitzung, bei einem Thema das der Einreichung, bei einer Ordnung das des Inkrafttretens |
| `meeting_id` | UUID? | Sitzung; `null` bei einem Thema |
| `meeting_title` | Text? | Titel der Sitzung |
| `meeting_day` | Datum? | Tag der Sitzung |
| `meeting_status` | [MeetingStatus](#meetingstatus)? | Stand der Sitzung (`planned`, `running`, `review`, `signing` oder `final`); `null` bei einem Thema |
| `item_id` | UUID? | der Punkt, der es ist oder an dem es hängt |
| `bylaw_id` | UUID? | die Ordnung bei einem Treffer im Text einer geltenden Ordnung (`bylaw`), sonst `null` |
| `bylaw_title` | Text? | Titel dieser Ordnung, z. B. `Satzung`, sonst `null` |
| `rubric_name` | Text? | Rubrik des Abschnitts oder des Themas |
| `path` | Text | Seite des Treffers unterhalb von `/g/{slug}` der Web-App, mit dem Anker `#item-<id>` |

### CommitteeSearchOut

Antwort von `GET /g/{slug}/committee/search`: eine Seite Treffer (#600).

| Feld | Typ | Bedeutung |
|---|---|---|
| `q` | Text | der gesuchte Text, Leerzeichen zusammengefasst |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |
| `items` | Liste von [CommitteeSearchHitOut](#committeesearchhitout) | die besten Treffer zuerst |

### CommitteeMyTaskPatch

Body von `PATCH /g/{slug}/committee/mine/tasks/{committee_task_id}`. Beide Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `status` | [CommitteeTaskStatus](#committeetaskstatus) | nur `open`, `in_progress` oder `done`; `dropped` und `null` sind `422`. Eine an ein Projekt übergebene Aufgabe bleibt `done` (`409` beim Öffnen) |
| `note` | Text? | Markdown, höchstens 50000 Zeichen, `null` leert |

### SignatureRole

Zeile, in der jemand das Protokoll unterschreibt (#756).

| Wert | Bedeutung |
|---|---|
| `chair` | Leitung (bei einer Mitgliederversammlung „Versammlungsleitung“) |
| `minutes` | Protokollführung |
| `other` | sonstige Rolle; wird nicht verlangt, kommt nur in vorhandenen Unterschriften vor |

### SignatureKind

Art einer Unterschrift (#756).

| Wert | Bedeutung |
|---|---|
| `drawn` | auf dem Bildschirm gezeichnet, gespeichert als SVG-Pfad |
| `confirmed` | Bestätigung ohne Zeichnung; nur, wo die Gruppe es erlaubt (`sign_without_drawing`) |

### CommitteeSignInput

Body von `POST …/committee/meetings/{meeting_id}/signatures` (#756).

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `role` | [SignatureRole](#signaturerole) | ja | die Zeile: `chair` oder `minutes` |
| `kind` | [SignatureKind](#signaturekind) | nein | Standard `drawn` |
| `svg` | Text? | für `drawn` | Zeichnung als SVG-Pfaddaten: nur die Befehle `M L C Q Z` mit Zahlen, kein Markup, höchstens 40000 Zeichen; bei `confirmed` nicht erlaubt |
| `snapshot_sha256` | Text | ja | Prüfsumme (64 Hexzeichen, klein) des Schnappschusses, den die Person gesehen hat; aus dem Protokoll oder aus `GET …/signatures` |

### CommitteeSignatureOut

Eine Unterschrift unter dem Protokoll (#756).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `role` | [SignatureRole](#signaturerole) | Zeile |
| `label` | Text | Bezeichnung der Zeile, z. B. „Versammlungsleitung“ |
| `person` | Text? | Anzeigename der Person, die unterschrieben hat |
| `membership_id` | UUID? | Mitglied; `null` bei einem Freitext-Namen |
| `kind` | [SignatureKind](#signaturekind) | Art |
| `drawing` | Text? | SVG-Pfaddaten einer gezeichneten Unterschrift, nur bei der eigenen Unterschrift des Aufrufers (eigenes Konto oder am eigenen Gerät geleistet); `null` bei einer Bestätigung, bei der Unterschrift einer anderen Person und immer `null` bei einem Aufruf über den MCP-Server |
| `snapshot_sha256` | Text | Prüfsumme des unterschriebenen Schnappschusses |
| `signed_at` | Zeitpunkt | wann unterschrieben wurde |
| `on_device_name` | Text? | gesetzt, wenn die Person ohne Konto am Gerät dieses Mitglieds unterschrieben hat (Protokollführung) |
| `revoked_at` | Zeitpunkt? | gesetzt, wenn das Protokoll wieder geöffnet wurde (die Unterschrift verfiel) |
| `revoked_reason` | Text? | Grund für das Wieder öffnen |

### CommitteeRequiredSignatureOut

Eine Zeile, die jemand unterschreiben muss (#756).

| Feld | Typ | Bedeutung |
|---|---|---|
| `role` | [SignatureRole](#signaturerole) | `chair` oder `minutes` |
| `label` | Text | Bezeichnung der Zeile |
| `person` | Text | Anzeigename der Person, die unterschreiben muss |
| `membership_id` | UUID? | Mitglied |
| `name` | Text? | Freitext-Name einer Person ohne Konto |
| `signed` | Bool | die Zeile ist unterschrieben |
| `can_sign` | Bool | der Aufrufer darf jetzt unterschreiben: die Person selbst oder die Protokollführung am Gerät für eine Person ohne Konto, wo die Gruppe es erlaubt; immer `false` für den MCP-Server und nach der Unterschrift |
| `on_device` | Bool | die Person hat kein Konto, die Unterschrift entsteht an einem Gerät |

### CommitteeSignaturesOut

Stand der Unterschriften einer Sitzung (#756). Antwort von `GET` und `POST …/signatures`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `status` | [MeetingStatus](#meetingstatus) | Stand der Sitzung |
| `snapshot_sha256` | Text? | Prüfsumme des gespeicherten Schnappschusses; `null`, solange das Protokoll nicht geschlossen ist |
| `complete` | Bool | jede verlangte Unterschrift liegt vor |
| `required` | Liste von [CommitteeRequiredSignatureOut](#committeerequiredsignatureout) | die verlangten Zeilen |
| `signatures` | Liste von [CommitteeSignatureOut](#committeesignatureout) | gültige Unterschriften |
| `revoked` | Liste von [CommitteeSignatureOut](#committeesignatureout) | verfallene Unterschriften früherer Fassungen, die zuletzt verfallene zuerst; leer für einen Aufrufer ohne `ausschuss.lesen` |
| `sign_without_drawing` | Bool | die Gruppe erlaubt eine Bestätigung ohne Zeichnung (`kind: confirmed`) (#1352) |
| `confidential_left_out` | Bool | das Protokoll enthält vertrauliche Punkte, die der Aufrufer nicht zu lesen bekommt; die Unterschrift gilt auch für sie (#1360) |

### CommitteeVerifySignatureOut

Prüfung einer gültigen Unterschrift (#756).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Unterschrift |
| `role` | [SignatureRole](#signaturerole) | Zeile |
| `person` | Text? | Anzeigename |
| `snapshot_sha256` | Text | bei der Unterschrift gespeicherte Prüfsumme |
| `matches` | Bool | wahr nur, wenn die Prüfsumme der des jetzt gespeicherten Schnappschusses entspricht und die Prüfsumme über die eigenen Felder der Unterschrift (Rolle, Person, Konto, Gerät, Art, Zeichnung, Zeitpunkt) noch stimmt |

### CommitteeVerifyOut

Antwort von `GET …/meetings/{meeting_id}/verify` (#756).

| Feld | Typ | Bedeutung |
|---|---|---|
| `status` | [MeetingStatus](#meetingstatus) | Stand der Sitzung |
| `ok` | Bool | wahr, wenn das Protokoll geschlossen ist, jede gültige Unterschrift passt (`matches`) und in `final` keine fehlt |
| `snapshot_sha256` | Text? | Prüfsumme des jetzt gespeicherten Schnappschusses |
| `signatures` | Liste von [CommitteeVerifySignatureOut](#committeeverifysignatureout) | Ergebnis je gültiger Unterschrift |
| `missing` | Liste von [SignatureRole](#signaturerole) | Zeilen, die noch fehlen |

### CommitteeMeetingVersionOut

Eine frühere geschlossene Fassung eines wieder geöffneten Protokolls (#756).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Fassung |
| `snapshot_sha256` | Text | Prüfsumme des Schnappschusses der Fassung |
| `finalised_at` | Zeitpunkt? | wann sie geschlossen wurde |
| `reopened_at` | Zeitpunkt | wann das Protokoll wieder geöffnet wurde |
| `reopened_reason` | Text | Grund für das Wieder öffnen |
| `signatures` | Liste von [CommitteeSignatureOut](#committeesignatureout) | die dafür gegebenen, verfallenen Unterschriften (fest mit dieser Fassung verknüpft); `drawing` nur bei der eigenen |

### CommitteeSigningSettingsBody

Einstellungen der Gruppe zum Unterschreiben (#756). Antwort und Body von `GET` und `PUT …/committee/signing-settings`.

| Feld | Typ | Standard | Bedeutung |
|---|---|---|---|
| `sign_without_drawing` | Bool | `false` | eine Bestätigung (`confirmed`) ohne Zeichnung wird angenommen |
| `sign_on_device` | Bool | `true` | die Protokollführung sammelt die Unterschrift einer Person ohne Konto an ihrem Gerät |

### CommitteeReminderSettingsBody

Einstellungen der Erinnerung an die Zuständigen der Themen (#842). Antwort und Body von `GET` und `PUT …/committee/reminder-settings`.

| Feld | Typ | Standard | Bedeutung |
|---|---|---|---|
| `enabled` | Bool | `false` | die Erinnerung per E-Mail wird gesendet (braucht das E-Mail-Relais) |
| `days_before` | Zahl | `3` | Tage vor dem Sitzungstag, ab denen sie fällig ist (1 bis 14) |
| `hour` | Zahl | `18` | Uhrzeit (Ortszeit der Instanz), ab der sie an diesem Tag fällig ist (0 bis 23) |

### CommitteeMySignatureOut

Eine Unterschrift, die vom Mitglied verlangt wird (#756). Element der Antwort von `GET …/committee/mine/signatures`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `meeting_id` | UUID | Sitzung |
| `title` | Text | Titel der Sitzung |
| `meeting_day` | Datum | Tag der Sitzung |
| `role` | [SignatureRole](#signaturerole) | Zeile: `chair` oder `minutes` |
| `label` | Text | Bezeichnung der Zeile |
| `person` | Text | wer unterschreibt: das Mitglied selbst oder die genannte Person |
| `on_device` | Bool | das Mitglied hält das Gerät für eine Person ohne Konto |

### CommitteeTaskAssigneeInput

Eine zuständige Person in `CommitteeTaskInput` und `CommitteeTaskPatch`: genau eines von `membership_id`, `seat_id` und `name` (sonst `422`).

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `membership_id` | UUID? | nein | Mitglied der Gruppe |
| `seat_id` | UUID? | nein | Platz der Besetzung |
| `name` | Text? | nein | freier Name ohne Konto, höchstens 200 Zeichen |
| `tentative` | Bool | nein | Standard `false`; noch nicht geklärt (`Max?`) |

### CommitteeTaskInput

Body von `POST /g/{slug}/committee/tasks`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `item_id` | UUID | ja | Tagesordnungspunkt, aus dem die Aufgabe entsteht |
| `title` | Text | ja | 1 bis 200 Zeichen |
| `note` | Text? | nein | Markdown, höchstens 50000 Zeichen |
| `due_on` | Datum? | nein | Frist; ohne sie schlägt die Antwort die nächste Sitzung vor (`suggested_due`) |
| `assignees` | Liste von [CommitteeTaskAssigneeInput](#committeetaskassigneeinput) | nein | darf leer bleiben, das Protokoll weist dann darauf hin |

### CommitteeTaskPatch

Body von `PATCH /g/{slug}/committee/tasks/{committee_task_id}`. Alle Felder optional, nur gesendete ändern sich; `title`, `status` und `assignees` nehmen kein `null`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `title` | Text | 1 bis 200 Zeichen; nicht nach Abschluss des Protokolls |
| `note` | Text? | Markdown, höchstens 50000 Zeichen, `null` leert |
| `due_on` | Datum? | Frist, `null` leert |
| `status` | [CommitteeTaskStatus](#committeetaskstatus) | Abhaken (`done`) setzt `completed_at`, jeder andere Status leert es |
| `assignees` | Liste von [CommitteeTaskAssigneeInput](#committeetaskassigneeinput) | ersetzt die Personen |

### CommitteeDecisionRefOut

Ein früherer oder späterer Beschluss, auf den ein Beschluss verweist.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Beschlusses |
| `number` | Text? | `2026-007`, `null` solange sein Protokoll offen ist |

### CommitteeDecisionOut

Ein Beschluss einer Sitzung (#597).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `meeting_id` | UUID | Sitzung |
| `meeting_day` | Datum | Tag der Sitzung |
| `item_id` | UUID? | Tagesordnungspunkt, zu dem er gehört |
| `item_title` | Text? | dessen Titel |
| `rubric_id` | UUID? | Rubrik des Abschnitts seines Punkts |
| `rubric_name` | Text? | Name dieses Abschnitts, wie das Protokoll ihn zeigt |
| `year` | Zahl | Jahr der Sitzung |
| `number` | Text? | `JJJJ-NNN`, etwa `2026-007`; vergeben beim Abschluss der Sitzung, davor `null` |
| `text` | Text | Beschlusstext |
| `result` | [DecisionResult](#decisionresult) | Ergebnis |
| `votes_yes` | Zahl? | Ja-Stimmen |
| `votes_no` | Zahl? | Nein-Stimmen |
| `votes_abstain` | Zahl? | Enthaltungen |
| `amount` | Dezimalzahl als Text? | Betrag in Euro mit zwei Nachkommastellen, etwa `349.90` |
| `condition` | Text? | Bedingung, etwa „nur nach einem zweiten Angebot“ |
| `majority` | [Majority](#majority) | Mehrheit der gültigen Stimmen (Enthaltungen zählen nicht), die der Beschluss brauchte (#754) |
| `casting_vote` | [CommitteeCastingVoteOut](#committeecastingvoteout) | ob die Leitung eine Pattsituation mit dem Stichentscheid entschieden hat und wofür |
| `quorate` | Bool? | ob der Ausschuss beim Erfassen beschlussfähig war; nur eine Markierung, sie sperrt nie. `null`, wenn unbekannt (übernommene Protokolle, Beschlüsse vor #754) |
| `kind` | [DecisionKind](#decisionkind) | Art: `general`, `discharge` (Entlastung) oder `bylaw_change` (Satzungsänderung), siehe [DecisionKind](#decisionkind) (#755) |
| `discharge_body` | Text? | entlastetes Organ, etwa „Vorstand“; nur bei `discharge` |
| `bylaw_version_id` | UUID? | Entwurf der neuen Fassung der Ordnung, den eine `bylaw_change` beschließt; `null` ohne `ausschuss.vorlagen` (Entwürfe sind nicht für alle) |
| `announced` | Bool | ob die Einladung zur Mitgliederversammlung die Satzungsänderung nannte; der Tag der Einladung der Sitzung bestimmt es |
| `replaced_by` | [CommitteeDecisionRefOut](#committeedecisionrefout)? | der spätere Beschluss, der diesen ersetzt oder aufhebt |
| `replaces` | Liste von [CommitteeDecisionRefOut](#committeedecisionrefout) | die früheren Beschlüsse, die dieser ersetzt oder aufhebt |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### CommitteeDecisionPage

Antwort von `GET /g/{slug}/committee/decisions`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [CommitteeDecisionOut](#committeedecisionout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### CommitteeDecisionInput

Body von `POST /g/{slug}/committee/items/{committee_item_id}/decisions`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `text` | Text | ja | 1 bis 50000 Zeichen, kurz gefasst |
| `result` | [DecisionResult](#decisionresult) | nein | Standard `accepted` |
| `votes_yes` | Zahl? | nein | ab 0 |
| `votes_no` | Zahl? | nein | ab 0 |
| `votes_abstain` | Zahl? | nein | ab 0 |
| `amount` | Dezimalzahl als Text? | nein | Betrag in Euro, wenn es um Geld geht |
| `condition` | Text? | nein | Bedingung, höchstens 50000 Zeichen |
| `majority` | [Majority](#majority)? | nein | ohne Angabe die `default_majority` der Regeln der Sitzung |
| `casting_vote` | [CommitteeCastingVoteInput](#committeecastingvoteinput)? | nein | Stichentscheid der Leitung; ohne Angabe keiner |
| `replaces_ids` | Liste von UUID | nein | frühere Beschlüsse, die dieser ersetzt oder aufhebt |
| `kind` | [DecisionKind](#decisionkind) | nein | Standard `general`; `bylaw_change` braucht `bylaw_version_id` und `ausschuss.vorlagen` (#755) |
| `discharge_body` | Text? | nein | entlastetes Organ, höchstens 200 Zeichen; nur bei `discharge` |
| `bylaw_version_id` | UUID? | nein | Entwurf der neuen Fassung; nur bei `bylaw_change` |
| `announced` | Bool | nein | in der Einladung genannt, Standard `false` |

### CommitteeDecisionPatch

Body von `PATCH /g/{slug}/committee/decisions/{decision_id}`. Alle Felder optional, nur gesendete ändern sich; `text`, `result` und `replaces_ids` nehmen kein `null`, die übrigen leeren mit `null`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `text` | Text | 1 bis 50000 Zeichen |
| `result` | [DecisionResult](#decisionresult) | Ergebnis |
| `votes_yes` | Zahl? | Ja-Stimmen, ab 0 |
| `votes_no` | Zahl? | Nein-Stimmen, ab 0 |
| `votes_abstain` | Zahl? | Enthaltungen, ab 0 |
| `amount` | Dezimalzahl als Text? | Betrag in Euro |
| `condition` | Text? | Bedingung, höchstens 50000 Zeichen |
| `majority` | [Majority](#majority) | Mehrheit, kein `null` |
| `casting_vote` | [CommitteeCastingVoteInput](#committeecastingvoteinput) | Stichentscheid, kein `null`; `used: false` leert das Ergebnis |
| `replaces_ids` | Liste von UUID | ersetzt die Liste der früheren Beschlüsse; allein gesendet auch nach Abschluss der Sitzung möglich |
| `kind` | [DecisionKind](#decisionkind) | Art, wie beim Anlegen |
| `discharge_body` | Text? | entlastetes Organ |
| `bylaw_version_id` | UUID? | Entwurf der Fassung; ohne `ausschuss.vorlagen` nur unverändert oder mit dem gesetzten Wert (sonst `422`) |
| `announced` | Bool | in der Einladung genannt |

### TopicStatus

Stand eines Themas im Themenspeicher (#598), `status` in `CommitteeTopicOut` und `CommitteeTopicPatch` und Filter von `GET …/committee/topics`.

| Wert | Bedeutung |
|---|---|
| `requested` | gewünscht, wartet im Themenspeicher |
| `scheduled` | steht auf der Tagesordnung einer Sitzung |
| `deferred` | aus einer Sitzung zurückgestellt |
| `done` | erledigt |

### CommitteeResponsibleOut

Ein Mitglied, das für eine Rubrik oder ein Thema zuständig ist (#842).

| Feld | Typ | Bedeutung |
|---|---|---|
| `membership_id` | UUID | Mitglied der Gruppe |
| `name` | Text | Anzeigename des Mitglieds |

### CommitteeTopicPersonOut

Wer ein Thema eingereicht hat.

| Feld | Typ | Bedeutung |
|---|---|---|
| `membership_id` | UUID? | Mitglied der Gruppe, `null` bei einem Namen |
| `name` | Text? | frei eingetragener Name, `null` bei einem Mitglied |
| `display_name` | Text? | Name des Mitglieds oder der freie Text |

### CommitteeTopicOut

Ein Thema des Themenspeichers (#598).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `title` | Text | Titel |
| `description` | Text? | Markdown |
| `rubric_id` | UUID? | Rubrik, zu der das Thema gehört |
| `status` | [TopicStatus](#topicstatus) | Stand |
| `requested_by` | [CommitteeTopicPersonOut](#committeetopicpersonout)? | Einreicher; `null` ohne (etwa bei einem Thema aus einem zurückgestellten Punkt) |
| `wanted_for` | Datum? | Tag der gewünschten Sitzung oder (per Konvention der erste) Tag des gewünschten Monats; eine Sitzung dieses Tages oder Monats passt |
| `confidential` | Bool | vertraulich; sichtbar nur mit `ausschuss.vertraulich` |
| `is_motion` | Bool | Antrag eines Mitglieds für eine Mitgliederversammlung (#755) |
| `motion_by` | Text? | wer den Antrag stellt, als Text |
| `received_on` | Datum? | Tag, an dem der Antrag einging; bei einem Antrag ohne Tag heute |
| `responsible_ids` | Liste von UUID | Mitglieder, die für das Thema selbst zuständig sind, zusätzlich zu denen seiner Rubrik (#842) |
| `responsibles` | Liste von [CommitteeResponsibleOut](#committeeresponsibleout) | dieselben Mitglieder mit Namen |
| `effective_responsibles` | Liste von [CommitteeResponsibleOut](#committeeresponsibleout) | alle Zuständigen: die der Rubrik plus die eigenen, jedes Mitglied einmal, nach Name |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### CommitteeTopicPage

Antwort von `GET /g/{slug}/committee/topics`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [CommitteeTopicOut](#committeetopicout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### CommitteeTopicDecisionOut

Ein Beschluss, der gefasst wurde, als das Thema auf der Tagesordnung stand.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Beschlusses |
| `number` | Text? | `2026-007`; `null`, solange das Protokoll offen ist |
| `text` | Text | Beschlusstext |
| `result` | Text | `accepted` oder `rejected` |

### CommitteeTopicTaskOut

Eine Aufgabe, die aus dem Punkt eines Themas entstanden ist.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Aufgabe |
| `title` | Text | Titel |
| `status` | Text | `open`, `in_progress`, `done` oder `dropped` |
| `due_on` | Datum? | Frist |

### CommitteeTopicHistoryOut

Was in einer Sitzung mit einem Thema geschah.

| Feld | Typ | Bedeutung |
|---|---|---|
| `meeting_id` | UUID | Sitzung |
| `meeting_day` | Datum | Tag der Sitzung |
| `meeting_title` | Text? | Titel der Sitzung |
| `section_name` | Text | Name des Abschnitts, in dem der Punkt steht |
| `item_id` | UUID | Punkt |
| `item_title` | Text | Titel des Punkts |
| `outcome` | Text | Ausgang des Punkts: `open`, `done` oder `deferred`, siehe [ItemOutcome](#itemoutcome) |
| `preparation` | Text? | Markdown |
| `result` | Text? | Markdown |
| `decisions` | Liste von [CommitteeTopicDecisionOut](#committeetopicdecisionout) | Beschlüsse zu dem Punkt |
| `tasks` | Liste von [CommitteeTopicTaskOut](#committeetopictaskout) | Aufgaben aus dem Punkt |

### CommitteeTopicDetailOut

Ein Thema mit seinem Verlauf durch die Sitzungen. Alle Felder von [CommitteeTopicOut](#committeetopicout) und dazu:

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `title` | Text | Titel |
| `description` | Text? | Markdown |
| `rubric_id` | UUID? | Rubrik, zu der das Thema gehört |
| `status` | [TopicStatus](#topicstatus) | Stand |
| `requested_by` | [CommitteeTopicPersonOut](#committeetopicpersonout)? | Einreicher; `null` ohne (etwa bei einem Thema aus einem zurückgestellten Punkt) |
| `wanted_for` | Datum? | Tag der gewünschten Sitzung oder (per Konvention der erste) Tag des gewünschten Monats; eine Sitzung dieses Tages oder Monats passt |
| `confidential` | Bool | vertraulich; sichtbar nur mit `ausschuss.vertraulich` |
| `is_motion` | Bool | Antrag eines Mitglieds für eine Mitgliederversammlung (#755) |
| `motion_by` | Text? | wer den Antrag stellt, als Text |
| `received_on` | Datum? | Tag, an dem der Antrag einging; bei einem Antrag ohne Tag heute |
| `responsible_ids` | Liste von UUID | Mitglieder, die für das Thema selbst zuständig sind, zusätzlich zu denen seiner Rubrik (#842) |
| `responsibles` | Liste von [CommitteeResponsibleOut](#committeeresponsibleout) | dieselben Mitglieder mit Namen |
| `effective_responsibles` | Liste von [CommitteeResponsibleOut](#committeeresponsibleout) | alle Zuständigen: die der Rubrik plus die eigenen, jedes Mitglied einmal, nach Name |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |
| `history` | Liste von [CommitteeTopicHistoryOut](#committeetopichistoryout) | jeder Punkt, der das Thema behandelt hat, neueste Sitzung zuerst, mit Beschlüssen und Aufgaben; vertrauliche Punkte fehlen ohne `ausschuss.vertraulich` |

### CommitteeTopicSuggestionOut

Ein für eine Sitzung vorgeschlagenes Thema. Alle Felder von [CommitteeTopicOut](#committeetopicout) und dazu:

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `title` | Text | Titel |
| `description` | Text? | Markdown |
| `rubric_id` | UUID? | Rubrik, zu der das Thema gehört |
| `status` | [TopicStatus](#topicstatus) | Stand |
| `requested_by` | [CommitteeTopicPersonOut](#committeetopicpersonout)? | Einreicher; `null` ohne (etwa bei einem Thema aus einem zurückgestellten Punkt) |
| `wanted_for` | Datum? | Tag der gewünschten Sitzung oder (per Konvention der erste) Tag des gewünschten Monats; eine Sitzung dieses Tages oder Monats passt |
| `confidential` | Bool | vertraulich; sichtbar nur mit `ausschuss.vertraulich` |
| `is_motion` | Bool | Antrag eines Mitglieds für eine Mitgliederversammlung (#755) |
| `motion_by` | Text? | wer den Antrag stellt, als Text |
| `received_on` | Datum? | Tag, an dem der Antrag einging; bei einem Antrag ohne Tag heute |
| `responsible_ids` | Liste von UUID | Mitglieder, die für das Thema selbst zuständig sind, zusätzlich zu denen seiner Rubrik (#842) |
| `responsibles` | Liste von [CommitteeResponsibleOut](#committeeresponsibleout) | dieselben Mitglieder mit Namen |
| `effective_responsibles` | Liste von [CommitteeResponsibleOut](#committeeresponsibleout) | alle Zuständigen: die der Rubrik plus die eigenen, jedes Mitglied einmal, nach Name |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |
| `reason` | Text | `wanted` (für Tag oder Monat der Sitzung gewünscht), `deferred` oder `open` |

### CommitteeTopicInput

Body von `POST /g/{slug}/committee/topics`. Wer das Thema anlegt, steht als Einreicher.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `title` | Text | ja | 1 bis 200 Zeichen |
| `description` | Text? | nein | Markdown |
| `rubric_id` | UUID? | nein | Rubrik der Gruppe; der Punkt landet in deren Abschnitt |
| `wanted_for` | Datum? | nein | Tag der gewünschten Sitzung oder ein Tag (der erste) des gewünschten Monats |
| `confidential` | Bool | nein | Standard `false`; `true` braucht `ausschuss.vertraulich` |
| `is_motion` | Bool | nein | Antrag für eine Mitgliederversammlung, Standard `false` (#755) |
| `motion_by` | Text? | nein | wer den Antrag stellt, höchstens 200 Zeichen |
| `received_on` | Datum? | nein | Tag des Eingangs, Standard heute |

### CommitteeTopicPatch

Body von `PATCH /g/{slug}/committee/topics/{topic_id}`. Alle Felder optional, nur gesendete ändern sich; `title`, `confidential` und `status` nehmen kein `null`, die übrigen leeren mit `null`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `title` | Text | 1 bis 200 Zeichen |
| `description` | Text? | Markdown |
| `rubric_id` | UUID? | Rubrik der Gruppe |
| `wanted_for` | Datum? | Tag oder Monat, für den das Thema gewünscht ist |
| `confidential` | Bool | `true` braucht `ausschuss.vertraulich` |
| `is_motion` | Bool | Antrag ja oder nein, kein `null` |
| `motion_by` | Text? | wer den Antrag stellt |
| `received_on` | Datum? | Tag des Eingangs |
| `responsible_ids` | Liste von UUID | Mitglieder der Gruppe, die für das Thema zuständig sind, zusätzlich zu denen der Rubrik (höchstens 50); ersetzt die Liste, `[]` leert sie, ein Mitglied einer anderen Gruppe und `null` ergeben `422` |
| `status` | [TopicStatus](#topicstatus) | nur `requested` (erledigtes Thema zurücknehmen) oder `done` (abschließen); `scheduled` und `deferred` ergeben sich aus der Tagesordnung, ein eingeplantes Thema (`scheduled`) lässt sich nicht von Hand ändern (`409`) |

### CommitteeTopicsInput

Body von `POST /g/{slug}/committee/meetings/{meeting_id}/topics`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `topic_ids` | Liste von UUID | ja | mindestens ein Thema, in der Reihenfolge, in der sie auf die Tagesordnung kommen |

### MinutesTopicOut

Ein Thema des Themenspeichers am Ende des Protokolls (`deferred_topics`, `wanted_topics` in [CommitteeMinutesOut](#committeeminutesout)).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Themas |
| `title` | Text | Titel |
| `description` | Text? | Markdown |
| `rubric` | Text? | Name der Rubrik |
| `requested_by` | Text? | Name des Einreichers |
| `wanted_for` | Datum? | Tag oder Monat, für den das Thema gewünscht ist |
| `confidential` | Bool | vertraulich |

### CommitteeDocumentOut

Ein Dokument, Foto oder Link einer Sitzung oder eines ihrer Punkte (#599).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `meeting_id` | UUID | Sitzung |
| `item_id` | UUID? | Punkt der Sitzung, `null` für die Sitzung selbst |
| `confidential` | bool | nur für ein Dokument der Sitzung selbst (#603, das Original einer Übernahme): vertraulich. Ohne `ausschuss.vertraulich` fehlt es in Listen, der Download antwortet `404`, im Offline-Abgleich kommt es nie vor |
| `kind` | [AttachmentKind](#attachmentkind) | `photo` oder `document`; ein Link ist ein `document` |
| `title` | Text? | Titel, `null` ohne |
| `filename` | Text | Name beim Herunterladen; Titel oder Adresse bei einem Link |
| `url` | Text? | Adresse eines Links, `null` bei einer Datei |
| `content_type` | Text | Medientyp der gespeicherten Datei, `text/uri-list` bei einem Link |
| `size_bytes` | Zahl | Größe, `0` bei einem Link |
| `sha256` | Text? | Prüfsumme der Datei, hexadezimal; `null` bei einem Link |
| `file_path` | Text? | Pfad zur Datei (`…/documents/{id}/file`), beantwortet `Range`; `null` bei einem Link |
| `preview_path` | Text? | Pfad zur JPEG-Vorschau, `null` ohne Vorschau |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### CommitteeRecipientOut

Eine Person, der Tagesordnung oder Protokoll geschickt werden können.

| Feld | Typ | Bedeutung |
|---|---|---|
| `membership_id` | UUID | Mitgliedschaft, wird in `member_ids` von [CommitteeSendInput](#committeesendinput) gesendet |
| `name` | Text | Name, wie die Besetzung ihn zeigt |
| `in_committee` | Wahrheitswert | gehört an diesem Tag zum Ausschuss; `false` zum Beispiel für Kassenprüfer, die die Web-App anbietet, aber nicht vorauswählt (#1452) |

### CommitteeRecipientsOut

Antwort von `GET /g/{slug}/committee/meetings/{meeting_id}/recipients`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `what` | Text | `agenda` vor und während der Sitzung, sonst `minutes` |
| `recipients` | Liste von [CommitteeRecipientOut](#committeerecipientout) | Personen der Besetzung mit E-Mail-Adresse, die das Protokoll lesen dürfen: für die Tagesordnung die am Sitzungstag, für das Protokoll die von heute |

### CommitteeSendInput

Body von `POST /g/{slug}/committee/meetings/{meeting_id}/send`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `member_ids` | Liste von UUID | ja | mindestens eine Mitgliedschaft aus `recipients`, je Person eine Mail |
| `attach_pdf` | Bool | nein | Standard `false`; `true` hängt das PDF ohne vertrauliche Punkte an, sonst geht nur ein Link |

### CommitteeSendOut

Antwort von `POST /g/{slug}/committee/meetings/{meeting_id}/send`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `what` | Text | `agenda` oder `minutes` |
| `sent` | Liste von Text | Namen der Personen, an die die Mail ging |
| `failed` | Liste von Text | Namen der Personen, für die der Mailserver sie nicht angenommen hat |
| `attached` | Bool | ob das PDF angehängt war |

## Ausschuss: Satzung und Ordnungen

Satzung und Ordnungen des Vereins mit ihren Fassungen (#752). Die Routen stehen unter `/g/{slug}/committee/bylaws`.

### BylawKind

Art einer Ordnung, `kind` in `CommitteeBylawOut`, `CommitteeBylawCreate` und `CommitteeBylawPatch`.

| Wert | Bedeutung |
|---|---|
| `statute` | Satzung; je Gruppe höchstens eine |
| `procedure` | Geschäftsordnung |
| `youth` | Jugendordnung |
| `fees` | Beitragsordnung |
| `other` | sonstige Ordnung |

### BylawStatus

Stand einer Fassung, `status` in `CommitteeBylawVersionOut` und `CommitteeBylawStatusIn`. Der Weg ist `draft` → `adopted` → `in_force` → `superseded`.

| Wert | Bedeutung |
|---|---|
| `draft` | Entwurf, änderbar; je Ordnung höchstens einer |
| `adopted` | beschlossen, noch nicht in Kraft |
| `in_force` | in Kraft gesetzt; je Ordnung höchstens eine. Liegt ihr `in_force_from` in der Zukunft, gilt bis dahin noch die Fassung davor |
| `superseded` | abgelöst durch eine neuere Fassung; sie gilt bis zum Tag vor deren `in_force_from` |

### Change

Art der Änderung in einem Vergleich, `change` in `CommitteeBylawSectionDiffOut` und `CommitteeBylawParagraphDiffOut`.

| Wert | Bedeutung |
|---|---|
| `added` | neu in der späteren Fassung |
| `changed` | Text (bei einem Paragraphen: Überschrift oder ein Absatz) unterscheidet sich |
| `removed` | in der späteren Fassung entfallen |
| `moved` | gleicher Inhalt an anderer Stelle |
| `unchanged` | gleich |

### CommitteeBylawOut

Eine Ordnung des Vereins.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `kind` | [BylawKind](#bylawkind) | Art |
| `title` | Text | Titel |
| `position` | Zahl | Platz in der Liste (bis #1275 `sort`) |
| `in_force_version_id` | UUID? | die Fassung, die heute gilt; `null`, solange keine gilt |
| `draft_version_id` | UUID? | der Entwurf; nur mit `ausschuss.vorlagen`, für jeden anderen Leser `null` |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### CommitteeBylawVersionOut

Eine Fassung einer Ordnung ohne ihren Text.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `bylaw_id` | UUID | Ordnung |
| `status` | [BylawStatus](#bylawstatus) | Stand |
| `label` | Text? | Name, etwa „Fassung 2027“ |
| `adopted_on` | Datum? | Tag des Beschlusses; bei einem Entwurf `null` |
| `adopted_by` | Text? | beschließendes Organ, etwa „Mitgliederversammlung“ |
| `in_force_from` | Datum? | erster Tag der Geltung, auch ein künftiger; gesetzt, sobald die Fassung in Kraft gesetzt ist |
| `decision_id` | UUID? | Beschluss des Ausschusses, der sie beschlossen hat; nur für Leser mit `ausschuss.lesen`, die diesen Beschluss sehen dürfen, sonst `null` |
| `based_on_id` | UUID? | Fassung, von der sie kopiert wurde |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### CommitteeBylawParagraphOut

Ein Absatz eines Paragraphen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `number` | Text? | „1“, „2a“ …; `null` bei einem Absatz ohne Nummer |
| `text` | Text | eingeschränktes Markdown; Aufzählungen sind Markdown-Listen im Text |

### CommitteeBylawSectionOut

Ein Paragraph (§) einer Fassung.

| Feld | Typ | Bedeutung |
|---|---|---|
| `number` | Text | Nummer als Text: „8“, „8a“ |
| `heading` | Text? | Überschrift |
| `paragraphs` | Liste von [CommitteeBylawParagraphOut](#committeebylawparagraphout) | Absätze in ihrer Reihenfolge |

### CommitteeBylawVersionDetailOut

Eine Fassung mit ihrer Gliederung. Antwort von `GET …/bylaws/{bylaw_id}/at`, `GET`, `PATCH` und `POST …/versions` sowie `POST …/status`. Alle Felder von [CommitteeBylawVersionOut](#committeebylawversionout) (`id`, `bylaw_id`, `status`, `label`, `adopted_on`, `adopted_by`, `in_force_from`, `decision_id`, `based_on_id`, `created_at`, `updated_at`, mit derselben Bedeutung) und dazu:

| Feld | Typ | Bedeutung |
|---|---|---|
| `sections` | Liste von [CommitteeBylawSectionOut](#committeebylawsectionout) | Paragraphen in ihrer Reihenfolge |
| `version` | Text | Stand der Gliederung, für `sections` von [CommitteeBylawVersionPatch](#committeebylawversionpatch) |

### CommitteeBylawParagraphDiffOut

Ein Absatz in einem Vergleich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `number` | Text? | Nummer des Absatzes |
| `change` | [Change](#change) | Art der Änderung |
| `before` | Text? | Text in der früheren Fassung; bei `added` `null` |
| `after` | Text? | Text in der späteren Fassung; bei `removed` `null` |

### CommitteeBylawSectionDiffOut

Ein Paragraph in einem Vergleich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `number` | Text | Nummer des Paragraphen |
| `change` | [Change](#change) | Art der Änderung (`changed`, wenn Überschrift oder ein Absatz abweicht, `moved`, wenn nur der Platz abweicht) |
| `heading_before` | Text? | Überschrift in der früheren Fassung |
| `heading_after` | Text? | Überschrift in der späteren Fassung |
| `paragraphs` | Liste von [CommitteeBylawParagraphDiffOut](#committeebylawparagraphdiffout) | Absätze des Vergleichs |

### CommitteeBylawDiffOut

Antwort von `GET …/versions/{version_id}/diff`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `from_version` | [CommitteeBylawVersionOut](#committeebylawversionout) | die frühere Fassung (aus dem Pfad) |
| `to_version` | [CommitteeBylawVersionOut](#committeebylawversionout) | die spätere Fassung (`to`) |
| `sections` | Liste von [CommitteeBylawSectionDiffOut](#committeebylawsectiondiffout) | je Paragraphennummer, in der Reihenfolge der späteren Fassung; entfallene Paragraphen stehen hinter dem, der ihnen voranging |

### CommitteeBylawCreate

Body von `POST …/committee/bylaws`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `kind` | [BylawKind](#bylawkind) | ja | Art; eine Gruppe hat eine `statute` (`409` für eine zweite) |
| `title` | Text | ja | Titel, höchstens 200 Zeichen |
| `position` | Zahl? | nein | Platz, 0 bis 100000; Standard ans Ende (bis #1275 `sort`) |

### CommitteeBylawPatch

Body von `PATCH …/committee/bylaws/{bylaw_id}`. Alle Felder optional, nur gesendete ändern sich; `kind` und `title` nehmen kein `null`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | [BylawKind](#bylawkind) | Art |
| `title` | Text | Titel, höchstens 200 Zeichen |
| `position` | Zahl | Platz, 0 bis 100000 (bis #1275 `sort`) |

### CommitteeBylawParagraphIn

Ein Absatz im Body von `PATCH …/versions/{version_id}`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `number` | Text? | nein | Nummer, höchstens 20 Zeichen; je Paragraph einmalig |
| `text` | Text | ja | eingeschränktes Markdown, nicht leer |

### CommitteeBylawSectionIn

Ein Paragraph im Body von `PATCH …/versions/{version_id}`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `number` | Text | ja | Nummer, höchstens 20 Zeichen; in der Fassung einmalig |
| `heading` | Text? | nein | Überschrift, höchstens 300 Zeichen |
| `paragraphs` | Liste von [CommitteeBylawParagraphIn](#committeebylawparagraphin) | nein | Absätze, höchstens 200; Standard leer |

### CommitteeBylawVersionCreate

Body von `POST …/bylaws/{bylaw_id}/versions`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `label` | Text? | nein | Name der Fassung, höchstens 200 Zeichen |

### CommitteeBylawVersionPatch

Body von `PATCH …/versions/{version_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `label` | Text? | Name; `null` leert ihn |
| `sections` | Liste von [CommitteeBylawSectionIn](#committeebylawsectionin) | die ganze Gliederung; sie ersetzt die vorhandene, höchstens 500 Paragraphen; kein `null` |
| `version` | Text | Pflicht zusammen mit `sections`: `version` der Fassung, die die App zuletzt gelesen hat, bei einer älteren `409`; fehlt sie, `422` |

### CommitteeBylawParseIn

Body von `POST …/versions/{version_id}/parse`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `text` | Text | ja | reiner Text aus einem PDF oder Word-Dokument, höchstens 500000 Zeichen (`422` darüber) |

### CommitteeBylawParseOut

Antwort von `POST …/versions/{version_id}/parse`: der Vorschlag, nichts ist gespeichert.

| Feld | Typ | Bedeutung |
|---|---|---|
| `sections` | Liste von [CommitteeBylawSectionOut](#committeebylawsectionout) | die erkannte Gliederung; `sections` im Body von `PATCH …/versions/{version_id}` nimmt sie nach Korrektur an |
| `warnings` | Liste von Text | Hinweise für die Durchsicht (deutsch, unabhängig von `Accept-Language`): fehlende oder doppelte Paragraphennummern, Text vor dem ersten §, Paragraphen ohne Text |
| `ignored` | Text | Text vor dem ersten `§`, den der Vorschlag auslässt; leer, wenn es keinen gibt |

### CommitteeBylawStatusIn

Body von `POST …/versions/{version_id}/status`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `status` | [BylawStatus](#bylawstatus) | ja | nur `adopted` (für einen Entwurf) und `in_force` (für eine beschlossene Fassung), sonst `422`; passt der Stand der Fassung nicht, `409` |
| `adopted_on` | Datum? | bei `adopted` | Tag des Beschlusses |
| `adopted_by` | Text? | nein | bei `adopted`: beschließendes Organ, höchstens 200 Zeichen |
| `decision_id` | UUID? | nein | bei `adopted`: Beschluss der Gruppe, der sie beschlossen hat (`422` für einen unbekannten, fremden oder nicht sichtbaren, auch ohne `ausschuss.lesen`); wird nur Lesern mit `ausschuss.lesen` wieder angezeigt |
| `in_force_from` | Datum? | bei `in_force` | erster Tag der Geltung; nach dem der bisherigen Fassung |

## Ausschuss: Offline-Abgleich

### CommitteeSyncOut

Antwort von `GET /g/{slug}/committee/sync` (#601).

| Feld | Typ | Bedeutung |
|---|---|---|
| `cursor` | Text | Undurchsichtiger Cursor für den nächsten Aufruf als `since`. Die App speichert ihn erst, wenn sie die Seite übernommen hat |
| `has_more` | Bool | Es folgt sofort eine weitere Seite |
| `full` | Bool | Die Antwort gehört zu einem vollständigen Abgleich. Nach dessen letzter Seite (`has_more` falsch) löscht die App alle Objekte des Ausschusses, die der Vollabgleich nicht genannt hat |
| `meetings` | Liste von [SyncMeetingOut](#syncmeetingout) | Neue oder geänderte Sitzungen mit Rubriken und Teilnahme |
| `topics` | Liste von [CommitteeTopicOut](#committeetopicout) | Neue oder geänderte Themen, die nicht vertraulich sind |
| `items` | Liste von [SyncItemOut](#syncitemout) | Neue oder geänderte Punkte, die nicht vertraulich sind |
| `decisions` | Liste von [SyncDecisionOut](#syncdecisionout) | Neue oder geänderte Beschlüsse (nicht die eines vertraulichen Punktes) |
| `tasks` | Liste von [CommitteeSyncTaskOut](#committeesynctaskout) | Neue oder geänderte Aufgaben (nicht die eines vertraulichen Punktes) |
| `documents` | Liste von [CommitteeDocumentOut](#committeedocumentout) | Neue oder geänderte Dokumente, Fotos und Links als Angaben, die Dateien über `file_path` |
| `appointments` | Liste von [SyncAppointmentOut](#syncappointmentout) | Neue oder geänderte Termine und Einladungen |
| `bylaw_versions` | Liste von [SyncBylawVersionOut](#syncbylawversionout) | Neue oder geänderte Fassungen der Ordnungen im Stand `in_force` oder `superseded` mit ihrer Gliederung; eine Fassung, die diese Stände verlässt, kommt in `deleted` |
| `minutes` | Liste von [CommitteeMinutesOut](#committeeminutesout) | Die abgeschlossenen Protokolle (Stand `signing` oder `final`) der Sitzungen aus `meetings`, ohne vertrauliche Einträge, ohne `birthdays` und `links` (leer) und mit `deferred_topics` und `wanted_topics` nur der heute öffentlichen Themen. Eine Sitzung, die nicht mehr geschlossen ist, kommt ohne Protokoll; die App verwirft dann das gehaltene |
| `deleted` | Liste von [DeletedOut](#deletedout) | Gelöschte Objekte und solche, die vertraulich wurden; eine gelöschte Sitzung nimmt ihre Rubriken, Teilnahme, Punkte, Beschlüsse, Aufgaben, Dokumente und Protokolle mit, ein Punkt, der vertraulich wurde, kommt mit seinen Beschlüssen, Aufgaben und Dokumenten einzeln; eine gelöschte Ordnung kommt als je ein `bylaw_version` für jede ihrer geltenden oder früheren Fassungen |

### SyncMeetingOut

Eine Sitzung mit Rubriken und Teilnahme; ihre Punkte kommen als eigene Einträge.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `title` | Text | Titel |
| `day` | Datum | Tag |
| `start_time` | Uhrzeit? | Beginn `HH:MM` |
| `end_time` | Uhrzeit? | Ende `HH:MM` |
| `location` | Text? | Ort |
| `online_url` | Text? | Adresse der Online-Teilnahme |
| `status` | Text | [`MeetingStatus`](#meetingstatus); in `signing` und `final` kommt das Protokoll in `minutes` mit |
| `previous_meeting_id` | UUID? | vorherige Sitzung |
| `chair` | [CommitteePersonOut](#committeepersonout)? | Leitung |
| `minutes_by` | [CommitteePersonOut](#committeepersonout)? | Protokollführung |
| `finalised_at` | Zeitpunkt? | wann das Protokoll geschlossen wurde |
| `sections` | Liste von [SyncSectionOut](#syncsectionout) | Rubriken der Sitzung |
| `attendance` | Liste von [SyncAttendanceOut](#syncattendanceout) | Teilnahme |
| `rules` | [CommitteeRulesOut](#committeerulesout) | Regeln der Sitzung (#754); die Beschlussfähigkeit zählt die App aus der Teilnahme, bei geschlossenen Protokollen steht sie in `minutes.meeting.quorum` |
| `assembly` | [AssemblyRulesOut](#assemblyrulesout) | Art und Regeln einer Mitgliederversammlung (#755) |
| `published_on` | Datum? | Tag der Einladung |
| `voters_present` | Zahl? | Stimmberechtigte Anwesende |
| `guests` | Zahl? | Gäste |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### SyncSectionOut

Eine Rubrik in einer Sitzung, mit dem Namen, den sie beim Anlegen der Sitzung hatte.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `rubric_id` | UUID? | Rubrik, aus der sie entstand |
| `name` | Text | Name |
| `position` | Zahl | Platz in der Reihenfolge, ab 0 |
| `blocks` | Liste von Text | Bausteine: `appointments` (die App füllt ihn aus den Terminen, die sie hält) und `birthdays` (Geburtstage bleiben online) |

### SyncAttendanceOut

Teilnahme einer Person an einer Sitzung.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `membership_id` | UUID? | Mitglied der Gruppe, `null` bei einem Namen |
| `name` | Text? | freier Name, `null` bei einem Mitglied |
| `display_name` | Text? | Name des Mitglieds oder der freie Text, wie bei der letzten Änderung der Sitzung |
| `status` | Text | [`AttendanceStatus`](#attendancestatus): `expected`, `present`, `online`, `excused`, `absent` oder `guest` |

### SyncItemOut

Ein Punkt der Tagesordnung, der nicht vertraulich ist.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `meeting_id` | UUID | Sitzung |
| `section_id` | UUID | Rubrik der Sitzung |
| `topic_id` | UUID? | Thema, um das es geht; ein Thema, das die App nicht hält (vertraulich), ignoriert sie |
| `position` | Zahl | Platz in der Rubrik, ab 0. Mit `position` der Rubrik ergibt sich die Reihenfolge der Tagesordnung, die Nummer ist der Platz unter den Punkten, die die App hält, ab 1 |
| `title` | Text | Titel |
| `preparation` | Text? | Vorbereitung vor der Sitzung (Markdown) |
| `result` | Text? | Ergebnis aus der Sitzung (Markdown) |
| `outcome` | Text | [`ItemOutcome`](#itemoutcome): `open`, `done` oder `deferred` |
| `version` | Zahl | zählt jede Änderung; wird bei einer Änderung zurückgesendet |
| `links` | Liste von [CommitteeProjectLinkOut](#committeeprojectlinkout) | verknüpfte Projekte (#772), in der Reihenfolge der Anlage; ohne `organisation.lesen` geschwärzt (`label` = `Verknüpftes Projekt`, ohne `project_id`, `status` und `adopted`). Eine Änderung an einer Verknüpfung erhöht `version` nicht, nummeriert den Punkt aber im Abgleich neu |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### SyncDecisionOut

Ein Beschluss einer Sitzung, nicht der eines vertraulichen Punktes.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `meeting_id` | UUID | Sitzung |
| `item_id` | UUID? | Punkt |
| `year` | Zahl | Jahr der Sitzung |
| `number` | Text? | `2026-007`, vergeben beim Abschluss; vorher `null` |
| `text` | Text | Beschlusstext |
| `result` | Text | [`DecisionResult`](#decisionresult): `accepted` oder `rejected` |
| `votes_yes` | Zahl? | Ja-Stimmen |
| `votes_no` | Zahl? | Nein-Stimmen |
| `votes_abstain` | Zahl? | Enthaltungen |
| `amount` | Dezimalzahl als Text? | Betrag in Euro, z. B. `349.90` |
| `condition` | Text? | Bedingung |
| `majority` | [Majority](#majority) | Mehrheit der gültigen Stimmen (Enthaltungen zählen nicht), die der Beschluss brauchte (#754) |
| `casting_vote` | [CommitteeCastingVoteOut](#committeecastingvoteout) | ob die Leitung eine Pattsituation mit dem Stichentscheid entschieden hat und wofür |
| `quorate` | Bool? | ob der Ausschuss beim Erfassen beschlussfähig war; nur eine Markierung, sie sperrt nie. `null`, wenn unbekannt (übernommene Protokolle, Beschlüsse vor #754) |
| `kind` | [DecisionKind](#decisionkind) | Art des Beschlusses (#755) |
| `discharge_body` | Text? | entlastetes Organ |
| `announced` | Bool | in der Einladung genannt |
| `replaced_by_id` | UUID? | der spätere Beschluss, der diesen ersetzt; `null`, wenn jener vertraulich ist. Was ein Beschluss ersetzt, findet die App über dieses Feld bei den anderen |
| `links` | Liste von [CommitteeProjectLinkOut](#committeeprojectlinkout) | verknüpfte Projekte (#772), in der Reihenfolge der Anlage; ohne `organisation.lesen` geschwärzt (`label` = `Verknüpftes Projekt`, ohne `project_id`, `status` und `adopted`). Eine Änderung an einer Verknüpfung erhöht `version` nicht, nummeriert den Beschluss aber im Abgleich neu |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### CommitteeSyncTaskOut

Eine Aufgabe, die aus einer Sitzung entstand, nicht die eines vertraulichen Punktes.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `meeting_id` | UUID | Sitzung, aus der sie entstand |
| `item_id` | UUID? | Punkt |
| `title` | Text | Titel |
| `note` | Text? | Notiz (Markdown) |
| `due_on` | Datum? | fällig am |
| `status` | Text | [`CommitteeTaskStatus`](#committeetaskstatus): `open`, `in_progress`, `done` oder `dropped` |
| `completed_at` | Zeitpunkt? | wann sie erledigt wurde |
| `assignees` | Liste von [CommitteeTaskAssigneeOut](#committeetaskassigneeout) | zuständige Personen; `label` wie bei der letzten Änderung der Aufgabe |
| `handover` | [SyncTaskHandoverOut](#synctaskhandoverout)? | gesetzt, wenn die Aufgabe an ein Projekt übergeben wurde (dann ist sie `done`) |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### SyncTaskHandoverOut

Wohin eine Aufgabe übergeben wurde; den Titel kennt das andere Modul.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | Text | Art der neuen Aufgabe, `organisation.task` |
| `id` | UUID | Id der neuen Aufgabe in ihrem Modul |

### SyncBylawVersionOut

Eine Fassung einer Ordnung im Stand `in_force` oder `superseded` mit ihrer Gliederung (#800). Alle Felder von [CommitteeBylawVersionDetailOut](#committeebylawversiondetailout) (`id`, `bylaw_id`, `status`, `label`, `adopted_on`, `adopted_by`, `in_force_from`, `decision_id`, `based_on_id`, `created_at`, `updated_at`, `sections`, `version`, mit derselben Bedeutung; `decision_id` nur, solange der Beschluss im Abgleich vorkommt) und dazu:

| Feld | Typ | Bedeutung |
|---|---|---|
| `bylaw_kind` | Text | [`BylawKind`](#bylawkind) der Ordnung: `statute`, `procedure`, `youth`, `fees` oder `other` |
| `bylaw_title` | Text | Titel der Ordnung, etwa `Satzung` |
| `bylaw_position` | Zahl | Platz der Ordnung in der Liste |

### SyncAppointmentOut

Ein Termin oder eine Einladung ohne die Zahlen, die die Seiten berechnen (`hints`, Projekt).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `title` | Text | Titel |
| `host` | Text? | Veranstalter |
| `location` | Text? | Ort |
| `starts_on` | Datum | erster Tag |
| `ends_on` | Datum? | letzter Tag eines Termins über mehrere Tage |
| `start_time` | Uhrzeit? | Beginn `HH:MM` |
| `end_time` | Uhrzeit? | Ende `HH:MM` |
| `meeting_point` | Text? | Treffpunkt |
| `meeting_time` | Uhrzeit? | Treffzeit `HH:MM` |
| `origin` | Text | [`AppointmentOrigin`](#appointmentorigin): `own` oder `invitation` |
| `status` | Text | [`AppointmentStatus`](#appointmentstatus): `open`, `polling`, `accepted`, `declined` oder `cancelled` |
| `reply_sent` | Bool | Antwort auf die Einladung gesendet |
| `terms` | Text? | Bedingungen (Markdown) |
| `note` | Text? | Markdown |
| `link_kind` | Text? | Art des verknüpften Objekts, `organisation.project` |
| `link_id` | UUID? | Id dieses Objekts in seinem Modul |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

## Mitgliederverwaltung

### RegisterInfoOut

Antwort von `GET /api/v1/g/{slug}/register`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `module` | Text | Schlüssel des Moduls, immer `mitglieder` |
| `scope` | Text | wem die Kartei gehört, immer `account`: alle Gruppen des Vereins mit dem Modul zeigen dieselbe |

### RegisterValueOut

Ein Eintrag einer Werteliste der Kartei (#710). Antwort von `GET`, `POST`, `PATCH …/register/values` und Zeile der Antwort von `PUT …/register/values/order`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Eintrags |
| `kind` | Text | Liste: `status`, `area`, `function`, `qualification` oder `relation` |
| `name` | Text | Name, in der Liste eindeutig (ohne Beachtung der Schreibweise) |
| `meaning` | [StatusMeaning](#statusmeaning)? | nur bei `status`: was er bedeutet, unabhängig vom Namen (#1066). `active` (aktiv), `supporting` (fördernd, passiv), `honorary` (Ehrenmitglied); kein Mitglied sind `external` (nur als Angehörige in der Kartei), `helper` (Aushilfe), `guest` (Gast); `left` (ausgetreten) und `deceased` (verstorben) beenden die Mitgliedschaft. `null` ist eine Mitgliedschaft ohne besondere Regel. Neues Feld |
| `other_club` | Boolean | nur bei `status`: er steht für die Zeit in einem anderen Verein desselben Verbands. Sie zählt für Ehrungen, außer bei denen mit `own_club_only` (#1440). Neues Feld |
| `position` | Zahl | Platz in der Liste; der erste laufende Status ist der Hauptstatus |
| `group_id` | UUID? | Gruppe, für die ein Bereich steht, nur bei `area` |
| `role_id` | UUID? | Rolle, die der Inhaber einer Funktion hat, solange sie läuft, nur bei `function` |
| `association_name` | Text? | nur bei `function`: wie der Verband die Funktion in seinen Meldungen nennt, `null`, wenn er `name` benutzt (#722). Neues Feld |
| `archived` | Boolean | nicht mehr zur Auswahl angeboten, an alten Zeiträumen erhalten |
| `reverse_name` | Text? | nur bei `relation`: der Name von der anderen Seite („Kind“ zu „Elternteil“), `null`, wenn beide Seiten gleich heißen („Geschwister“) (#716). Neues Feld |
| `guardian` | Boolean | nur bei `relation`: Person A ist erziehungsberechtigt für Person B und pflegt deren Daten, solange B minderjährig ist und keine eigene Anmeldung hat (#716). Neues Feld |
| `usage` | Zahl | Zahl der Zeiträume (Status, Bereich, Funktion) und Beziehungen, die den Eintrag benutzen |

### RegisterValueIn

Body von `POST …/register/values`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | Text | Liste, siehe `RegisterValueOut` |
| `name` | Text | Name, höchstens 120 Zeichen |
| `group_id` | UUID? | Gruppe desselben Kontos, nur für `area` |
| `role_id` | UUID? | Rolle einer Gruppe desselben Kontos, nur für `function` |
| `association_name` | Text? | nur für `function`: Bezeichnung beim Verband, höchstens 120 Zeichen (#722) |
| `reverse_name` | Text? | nur für `relation`: Name von der anderen Seite, höchstens 120 Zeichen; ausgelassen oder leer heißt: beide Seiten gleich (#716) |
| `guardian` | Boolean | nur für `relation`, Standard `false`: Person A ist erziehungsberechtigt (#716) |
| `meaning` | [StatusMeaning](#statusmeaning)? | nur für `status`, Werte wie in `RegisterValueOut`; ohne Angabe bekommt ein Name, mit dem Tutti beginnt („Ausgetreten“), seine Bedeutung von selbst, `null` ist eine Mitgliedschaft ohne besondere Regel (#1066) |
| `other_club` | Boolean | nur für `status`, Standard `false`: Zeit in einem anderen Verein (#1440) |

### RegisterValuePatch

Body von `PATCH …/register/values/{value_id}`; ausgelassene Felder bleiben, `null` bei `group_id` und `role_id` entfernt den Verweis.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | neuer Name, höchstens 120 Zeichen |
| `archived` | Boolean | `true` archiviert, `false` stellt wieder her |
| `group_id` | UUID? | Gruppe desselben Kontos, nur bei `area` |
| `role_id` | UUID? | Rolle einer Gruppe desselben Kontos, nur bei `function` |
| `association_name` | Text? | Bezeichnung beim Verband, nur bei `function`, höchstens 120 Zeichen (#722) |
| `reverse_name` | Text? | Name von der anderen Seite, nur bei `relation`, höchstens 120 Zeichen (#716) |
| `guardian` | Boolean | erziehungsberechtigt, nur bei `relation` (#716) |
| `meaning` | [StatusMeaning](#statusmeaning)? | Bedeutung, nur bei `status`; `null` für eine Mitgliedschaft ohne besondere Regel (#1066) |
| `other_club` | Boolean | Zeit in einem anderen Verein, nur bei `status` (#1440) |

### Incomplete

Was einer Person der Kartei fehlt, Filter der Mitgliederliste (#722).

| Wert | Bedeutung |
|---|---|
| `any` | eins von beiden |
| `contacts` | keine Kontaktdaten (Telefon, Mobil, Fax, E-Mail) |
| `mandate` | Lastschrift ohne SEPA-Mandat, nur mit `mitglieder.beitraege` |

### StatusMeaning

Was ein Status bedeutet, unabhängig von seinem Namen ([RegisterValueOut](#registervalueout), #1066).

| Wert | Bedeutung |
|---|---|
| `active` | aktives Mitglied |
| `supporting` | förderndes oder passives Mitglied |
| `honorary` | Ehrenmitglied |
| `external` | kein Mitglied, nur als Angehörige(r) in der Kartei |
| `helper` | kein Mitglied, hilft aus |
| `guest` | kein Mitglied, Gast |
| `left` | ausgetreten, beendet die Mitgliedschaft |
| `deceased` | verstorben, beendet die Mitgliedschaft |

### RegisterValueOrder

Body von `PUT …/register/values/order`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | Text | Liste, deren Reihenfolge gesetzt wird |
| `ids` | Liste von UUID | Ids in der neuen Reihenfolge, höchstens 1000; nicht genannte folgen in ihrer alten Reihenfolge |

### ValueKind

Welche Werteliste der Kartei ein Eintrag ([RegisterValueOut](#registervalueout)) ist.

| Wert | Bedeutung |
|---|---|
| `status` | Status eines Mitglieds (Aktiv, Ehrenmitglied …) |
| `area` | Bereich (Register, Jugend, Förderverein …), darf auf eine Gruppe zeigen |
| `function` | Funktion (Vorsitzende(r), Kassier(in) …), darf auf eine Rolle zeigen |
| `qualification` | Qualifikation (Leistungsabzeichen, Lehrgänge) |
| `relation` | Beziehung zwischen Personen (Eltern, Ehepartner …) |

### ValueRefOut

Verweis auf einen Eintrag der Wertelisten (Status oder Bereich), siehe [RegisterValueOut](#registervalueout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Eintrags, siehe `/register/values` |
| `name` | Text | Name des Eintrags |

### PersonRowOut

Eine Zeile der Personenliste (#711), Element von `people` in [PersonPageOut](#personpageout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Person |
| `member_number` | Text | Mitgliedsnummer, im Verein eindeutig |
| `first_name` | Text? | Vorname |
| `last_name` | Text? | Nachname |
| `name` | Text | Vor- und Nachname, wie die Liste sie zeigt |
| `main_status` | [ValueRefOut](#valuerefout)? | der erste laufende Status in der Reihenfolge der Statusliste am Stichtag, `null` ohne laufenden Status |
| `areas` | Liste von [ValueRefOut](#valuerefout) | Bereiche, denen die Person am Stichtag angehört |
| `city` | Text? | Ort |
| `age` | Zahl? | volle Jahre am Stichtag, `null` ohne Geburtsdatum |
| `birthday` | Text? | Tag und Monat des Geburtsdatums als `MM-TT`, nur für eine Person mit der Einwilligung `birthday` („Geburtstag in Listen“, #715), sonst `null` |
| `remark` | Text? | kurze Bemerkung für Listen |
| `has_photo` | Boolean | ob für den Aufruf ein Bild der Person vorliegt (`GET …/people/{id}/photo`): das Foto der Kartei (mit der Einwilligung `photo_tutti`, für `mitglieder.bearbeiten` immer), sonst das Profilbild des verknüpften Kontos (#716). Neues optionales Feld |
| `minor` | Boolean | minderjährig am Stichtag, aus dem Geburtsdatum berechnet, nie gespeichert (#716). Neues Feld |
| `guardian_missing` | Boolean | minderjährig und ohne Beziehung einer Art mit `guardian` (#716). Neues Feld |

### PersonPageOut

Antwort von `GET /api/v1/g/{slug}/register/people`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [PersonRowOut](#personrowout) | Personen dieser Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |
| `on` | Datum | Stichtag der Filter, des Alters und der laufenden Werte |

### ContactIn

Eine Telefonnummer oder E-Mail-Adresse einer Person, in [PersonIn](#personin) und [PersonPatch](#personpatch).

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | [ContactKind](#contactkind) | Art des Kontakts |
| `scope` | [ContactScope](#contactscope) | privat oder geschäftlich, Standard `private` |
| `value` | Text | Nummer oder Adresse, höchstens 255 Zeichen; bei `email` eine gültige Adresse |
| `remark` | Text? | Bemerkung, höchstens 255 Zeichen, Standard leer |
| `sharing` | [Sharing](#sharing) | bis zu welcher Ebene der Kontakt weitergegeben werden darf, Standard `intern` |

### RegisterContactOut

Ein gespeicherter Kontakt mit denselben Feldern wie [ContactIn](#contactin). Die Reihenfolge der Liste ist die Reihenfolge der Person.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | [ContactKind](#contactkind) | Art des Kontakts |
| `scope` | [ContactScope](#contactscope) | privat oder geschäftlich |
| `value` | Text | Nummer oder Adresse |
| `remark` | Text? | Bemerkung |
| `sharing` | [Sharing](#sharing) | bis zu welcher Ebene der Kontakt weitergegeben werden darf |

### ActiveYearsOut

Die Zeit einer Person, die für Ehrungen zählt (#712). Teil von `RegisterPersonOut` und `PeriodResultOut`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `since` | Datum? | Beginn des ersten zählenden Statuszeitraums, `null`, wenn noch keiner zählt |
| `total_days` | Zahl | Tage aller Statuszeiträume mit `counts_for_honours` bis zum Tag `on`, Überschneidungen einmal gezählt, Lücken nicht; beide Endtage eines Zeitraums zählen |
| `total_years` | Dezimalzahl als Text | `total_days` geteilt durch 365,25, auf eine Nachkommastelle gerundet, z. B. `3.4`, bisher eine Zahl (#1275) |
| `incomplete` | Wahrheitswert | ein zählender Zeitraum hat keinen Beginn, die wirkliche Zeit ist also länger (#722) |

### PeriodItemOut

Ein Zeitraum aus einem der vier Verläufe.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Zeitraums |
| `kind` | Text | `status`, `areas`, `functions` oder `instruments` |
| `value_id` | UUID? | Eintrag der Werteliste; `null` bei einem Instrument |
| `instrument_id` | UUID? | Instrument im Katalog; `null` bei den anderen Verläufen |
| `name` | Text | Name des Werts oder Instruments |
| `valid_from` | Datum? | Beginn, `null` wenn unbekannt (#722) |
| `valid_to` | Datum? | Ende, `null`, solange der Zeitraum läuft |
| `remark` | Text? | Bemerkung |
| `current` | Boolean | gilt heute |
| `counts_for_honours` | Boolean? | nur bei Status: ob die Zeit für Ehrungen zählt |
| `rank` | Zahl? | nur bei Instrumenten: 1 ist das Hauptinstrument |

### PeriodResultOut

Antwort von `POST` und `PATCH` eines Zeitraums und vom Wechsel (#712).

| Feld | Typ | Bedeutung |
|---|---|---|
| `period` | [PeriodItemOut](#perioditemout) | der Zeitraum, wie er jetzt ist |
| `ended` | [PeriodItemOut](#perioditemout)? | nur beim Wechsel: der beendete Zeitraum, `null`, wenn keiner lief |
| `warnings` | Liste von Text | Überschneidungen mit einem Zeitraum desselben Werts; die Änderung ist trotzdem gespeichert |
| `ended_fees` | Liste von [EndedFeeOut](#endedfeeout) | nur bei einem Austritt oder Tod: die Beiträge der Person und die, die sie für andere zahlt, die damit enden; sonst leer, ebenso ohne `mitglieder.beitraege` |
| `ended_fee_count` | Zahl | wie viele Beiträge damit enden, auch ohne `mitglieder.beitraege` |
| `kept_ended_fee_count` | Zahl | nur wenn ein Austritt verschoben oder in einen anderen Status geändert wurde: wie viele Beiträge schon mit ihm geendet haben und beendet bleiben |
| `active_years` | [ActiveYearsOut](#activeyearsout) | Zeit für Ehrungen heute, nach der Änderung |

### EndedFeeOut

Ein Beitrag, der mit einem Austritt oder Tod endet (#1224). Teil von `PeriodResultOut` und `BulkRowOut`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `person_id` | UUID | die Person, der der Beitrag zugeordnet ist |
| `person_name` | Text | ihr Name |
| `fee_kind_name` | Text | Name der Beitragsart |
| `valid_from` | Datum | erster Tag der Zuordnung |
| `valid_to` | Datum? | der neue letzte Tag, frühestens gestern; `null`, wenn die Zuordnung erst nach heute und nach dem Austritt begonnen hätte, dann wird sie gelöscht |
| `paid_for_other` | Boolean | die ausgetretene Person zahlte diesen Beitrag für eine andere |

### PeriodIn

Body von `POST …/register/people/{person_id}/{period_kind}`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `value_id` | UUID? | Status, Bereich oder Funktion (Id aus `/register/values`) |
| `instrument_id` | UUID? | nur `instruments`: Id des Instruments im Katalog |
| `instrument_name` | Text? | nur `instruments`: Name im Katalog statt der Id |
| `valid_from` | Datum? | Beginn; `null` bedeutet unbekannt. Fehlt das Feld, gilt heute, bei einem Instrument unbekannt |
| `valid_to` | Datum? | Ende, `null` für einen Zeitraum, der weiterläuft |
| `remark` | Text? | Bemerkung, höchstens 255 Zeichen |
| `counts_for_honours` | Boolean? | nur Status: ob die Zeit für Ehrungen zählt; ohne Angabe folgt es dem Status (aus für „Aushilfe“ und „Gast“) |
| `rank` | Zahl? | nur Instrument: 1 bis 99, ohne Angabe der nächste freie |

### PeriodPatch

Body von `PATCH …/register/people/{person_id}/{period_kind}/{period_id}`. Ausgelassene Felder bleiben, `valid_to: null` öffnet den Zeitraum wieder.

| Feld | Typ | Bedeutung |
|---|---|---|
| `value_id` | UUID | neuer Wert, nicht archiviert |
| `instrument_id` | UUID | nur `instruments`: neues Instrument |
| `instrument_name` | Text | nur `instruments`: neues Instrument per Name |
| `valid_from` | Datum? | Beginn, `null` wenn unbekannt |
| `valid_to` | Datum? | Ende, `null` öffnet den Zeitraum |
| `remark` | Text? | Bemerkung, höchstens 255 Zeichen |
| `counts_for_honours` | Boolean | nur Status |
| `rank` | Zahl | nur Instrument, 1 bis 99 |

### SwitchIn

Body von `POST …/register/people/{person_id}/{period_kind}/switch`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `value_id` | UUID? | der neue Status, Bereich oder die neue Funktion |
| `instrument_id` | UUID? | nur `instruments`: das neue Instrument |
| `instrument_name` | Text? | nur `instruments`: Name im Katalog statt der Id |
| `on` | Datum? | Stichtag: der neue Zeitraum beginnt an ihm, der alte endet am Vortag; ohne Angabe heute |
| `period_id` | UUID? | der Zeitraum, der endet; nötig, wenn am Stichtag mehrere laufen |
| `valid_to` | Datum? | Ende des neuen Zeitraums, `null` = läuft weiter |
| `remark` | Text? | Bemerkung des neuen Zeitraums |
| `counts_for_honours` | Boolean? | nur Status; ohne Angabe wie beim Hinzufügen (aus für „Aushilfe“ und „Gast“) |
| `rank` | Zahl? | nur Instrument; ohne Angabe der Rang des beendeten |

### BulkPeriodsIn

Body von `POST …/register/people/bulk-periods`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `action` | Text | `assign` gibt den Wert ab `valid_from`, `end` beendet ihn am Tag `valid_to` |
| `kind` | Text | `status` oder `areas` |
| `person_ids` | Liste von UUID | die Personen, 1 bis 500 |
| `value_id` | UUID | der Status oder Bereich |
| `valid_from` | Datum? | nur `assign`: Beginn, ohne Angabe heute |
| `valid_to` | Datum? | nur `end`: letzter Tag, ohne Angabe heute |
| `dry_run` | Boolean | nichts ändern, nur melden, was geschähe; Standard `false` |

### BulkRowOut

Ergebnis einer Sammelaktion für eine Person.

| Feld | Typ | Bedeutung |
|---|---|---|
| `person_id` | UUID | die angefragte Id |
| `name` | Text? | Name der Person, `null` für eine unbekannte Id |
| `ok` | Boolean | geändert (im Probelauf: würde geändert) |
| `reason` | Text? | Grund, warum die Person übersprungen wurde, sonst `null` |
| `warnings` | Liste von Text | Überschneidungen des angelegten Zeitraums |
| `ended_fees` | Liste von [EndedFeeOut](#endedfeeout) | die Beiträge, die mit einem Austritt enden, sonst leer, ebenso ohne `mitglieder.beitraege` |
| `ended_fee_count` | Zahl | wie viele Beiträge damit enden, auch ohne `mitglieder.beitraege` |

### BulkPeriodsOut

Antwort der Sammelaktion.

| Feld | Typ | Bedeutung |
|---|---|---|
| `dry_run` | Boolean | war es ein Probelauf |
| `done` | Zahl | geänderte (oder zu ändernde) Personen |
| `skipped` | Zahl | übersprungene Personen |
| `results` | Liste von [BulkRowOut](#bulkrowout) | eine Zeile je Person in der angefragten Reihenfolge |

### PeriodOut

Ein Status, Bereich oder eine Funktion einer Person für eine Zeit.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Zeitraums |
| `value_id` | UUID | Id des Eintrags der Werteliste |
| `name` | Text | Name des Eintrags |
| `valid_from` | Datum? | Beginn, `null` wenn unbekannt |
| `valid_to` | Datum? | Ende, `null`, solange der Zeitraum läuft |
| `remark` | Text? | Bemerkung |
| `current` | Boolean | gilt am Stichtag `on` der Anfrage |
| `counts_for_honours` | Boolean? | nur bei Status: ob die Zeit für Ehrungen zählt, sonst `null` |
| `ended_fee_count` | Zahl? | nur bei einem Status, der Austritt oder Tod bedeutet, und nur mit `mitglieder.bearbeiten`: wie viele Beiträge mit ihm geendet haben, nach den Tagen gerechnet; sie bleiben beendet, wenn er geändert oder gelöscht wird |

### PersonInstrumentOut

Ein Instrument, das eine Person spielt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Zuordnung |
| `instrument_id` | UUID | Id des Instruments im Katalog |
| `name` | Text | Name des Instruments |
| `rank` | Zahl | 1 ist das Hauptinstrument |
| `valid_from` | Datum? | Beginn, `null` ohne Angabe |
| `valid_to` | Datum? | Ende, `null` ohne Angabe |
| `remark` | Text? | Bemerkung |
| `current` | Boolean | gilt am Stichtag |

### RegisterImportResult

Antwort von `POST /g/{slug}/register/import/analyze` und `…/apply` (#722).

| Feld | Typ | Bedeutung |
|---|---|---|
| `sheets` | [`ImportSheetOut`](#importsheetout)[] | Listen mit den gelesenen Spalten |
| `values` | [`ImportValueOut`](#importvalueout)[] | Namen der Listen und wofür sie stehen |
| `salutations` | [`ImportSalutationOut`](#importsalutationout)[] | Anreden der Listen |
| `questions` | [`ImportQuestionOut`](#importquestionout)[] | Zeilen, die jemand zuordnen muss |
| `people` | [`ImportPersonOut`](#importpersonout)[] | je Person, was geschieht |
| `dropped` | [`ImportProblemOut`](#importproblemout)[] | Zeilen, die zu niemandem gehören |
| `notices` | Text[] | Hinweise zur ganzen Prüfung, für Menschen |
| `importable` | Zahl | Personen, die `apply` anlegt oder ändert |
| `digest` | Text | steht für alles, was `apply` schreiben würde, für `options.checked` |
| `outcome` | [`RegisterImportOutcomeOut`](#registerimportoutcomeout)? | was geschrieben wurde, `null` bei `analyze` |

### ImportSheetOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Name der Datei, bei mehreren Blättern mit dem Blatt |
| `headers` | Text[] | Überschriften |
| `columns` | Objekt | Spaltenindex (als Text, ab 0) auf Rolle, nicht gelesene Spalten fehlen |
| `rows` | Zahl | Zeilen ohne Überschrift |
| `unused` | Text[] | Überschriften gefüllter Spalten, die nicht übernommen werden |

### ImportValueOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | Text | `status`, `area`, `function`, `instrument` oder `qualification` |
| `source` | Text | Name in den Listen, leer für die neuen Personen, bei denen keine Liste etwas zu Status, Bereich oder Funktion sagt |
| `target` | Text | `new` (wird angelegt), `skip` (bleibt draußen), eine Id aus `options` oder leer (noch offen, bleibt draußen) |
| `rows` | Zahl | Zeilen mit diesem Namen |
| `association_name` | Text | Verbandsbezeichnung einer Funktion, sonst leer |
| `note` | Text | Grund, warum der Name draußen bleibt, sonst leer |
| `options` | [`ImportTargetOut`](#importtargetout)[] | Werte oder Instrumente zur Auswahl |

### ImportTargetOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | Text | Id des Werts oder Instruments |
| `name` | Text | Name in Tutti |

### ImportSalutationOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `source` | Text | Anrede in den Listen |
| `target` | Text | `keep` (unverändert), `empty` (leer), `Frau` oder `Herr` |
| `suggestion` | Text | was das Wort nahelegt (`Frau`, `Herr` oder leer), gilt nur, wenn es gewählt wird |
| `rows` | Zahl | Zeilen mit dieser Anrede |

### ImportQuestionOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | Schlüssel für `options.people` |
| `source` | Text | Liste und Zeile |
| `name` | Text | Name in der Zeile |
| `reason` | Text | warum die Zeile nicht klar ist |
| `candidates` | [`ImportCandidateOut`](#importcandidateout)[] | wer es sein könnte |
| `decision` | Text | `new`, `skip`, ein Schlüssel oder leer (offen, die Zeile bleibt draußen) |

### ImportCandidateOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | Schlüssel der Person |
| `label` | Text | Name, Nummer, Geburtsdatum und Straße |

### ImportPersonOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | Schlüssel für `options.left_out` |
| `label` | Text | Name mit Nummer, Geburtsdatum und Straße |
| `person_id` | UUID? | Person der Kartei, `null` für eine neue |
| `action` | Text | `create`, `update`, `unchanged` oder `skip` |
| `sources` | Text[] | Listen und Zeilen der Person |
| `changes` | Objekt | deutscher Feldname auf alten und neuen Wert |
| `contacts` | Text[] | Nummern und Adressen, die dazukommen |
| `entries` | Text[] | Status, Bereiche, Funktionen, Instrumente und Qualifikationen, die dazukommen |
| `warnings` | Text[] | unlesbare Zellen, Widersprüche zwischen den Listen, abweichende oder fehlende Daten |

### ImportProblemOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `source` | Text | Zeile, Person oder Datei |
| `reason` | Text | Grund, für Menschen |

### RegisterImportOutcomeOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `created` | Zahl | neue Personen |
| `updated` | Zahl | geänderte Personen |
| `values` | Zahl | neue Einträge in den Wertelisten |
| `problems` | [`ImportProblemOut`](#importproblemout)[] | was eine Regel abgelehnt hat, der Rest ist geschrieben |

### RegisterPhotoImportResult

Antwort von `POST /g/{slug}/register/import/photos` (#722).

| Feld | Typ | Bedeutung |
|---|---|---|
| `stored` | Zahl | gespeicherte Fotos |
| `kept` | Zahl | Personen, die schon ein Foto haben und es behalten |
| `problems` | [`ImportProblemOut`](#importproblemout)[] | Bilder, die draußen blieben |

### RegisterHistoryResult

Antwort von `POST /g/{slug}/register/import/history/analyze` und `…/apply` (#1376).

| Feld | Typ | Bedeutung |
|---|---|---|
| `sheets` | [`HistorySheetOut`](#historysheetout)[] | Blätter der Mappe |
| `names` | [`HistoryNameOut`](#historynameout)[] | Namen in der Mappe und wofür sie stehen |
| `people` | [`HistoryPersonOut`](#historypersonout)[] | was die Mappe für jede Person bringt |
| `dropped` | [`ImportProblemOut`](#importproblemout)[] | Zeilen, die sich nicht lesen lassen oder zu niemandem gehören |
| `notices` | Text[] | Hinweise zur ganzen Prüfung, für Menschen |
| `fees_from` | Datum? | erster Tag für Beiträge ohne eigenen, `null` ohne Angabe |
| `importable` | Zahl | Einträge, die `apply` schreibt |
| `digest` | Text | steht für alles, was `apply` schreiben würde, für `options.checked` |
| `outcome` | [`RegisterHistoryOutcomeOut`](#registerhistoryoutcomeout)? | was geschrieben wurde, `null` bei `analyze` |

### HistorySheetOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Name der Datei, bei einer Arbeitsmappe mit dem Blatt |
| `kind` | Text | `details`, `period`, `honour`, `qualification`, `relation`, `fee`, `bank` oder leer für ein unbekanntes Blatt, das wegbleibt |
| `rows` | Zahl | Zeilen ohne die Überschrift |

### HistoryNameOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | Text | `status`, `area`, `function`, `instrument`, `honour`, `qualification`, `relation` oder `fee` |
| `source` | Text | Name in der Mappe |
| `target` | Text | `new` (wird angelegt), `skip` (bleibt weg), eine Id aus `options` oder leer (noch offen, bleibt weg) |
| `rows` | Zahl | Zeilen mit diesem Namen |
| `note` | Text | worauf zu achten ist, sonst leer |
| `options` | [`ImportTargetOut`](#importtargetout)[] | was zur Auswahl steht. Bei `relation` nennt die Id Beziehungsart und Seite |

### HistoryPersonOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `person_id` | UUID | Person in der Kartei |
| `label` | Text | Nachname, Vorname |
| `entries` | [`HistoryEntryOut`](#historyentryout)[] | ihre Zeilen |

### HistoryEntryOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | Text | `details`, `status`, `area`, `function`, `instrument`, `honour`, `qualification`, `relation`, `fee` oder `bank` |
| `source` | Text | Blatt und Zeile |
| `text` | Text | was eingetragen wird, für Menschen |
| `action` | Text | `add` (neu), `change` (füllt etwas Leeres), `same` (schon da) oder `skip` (bleibt weg) |
| `reason` | Text | warum der Eintrag wegbleibt, sonst leer |

### RegisterHistoryOutcomeOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `people` | Zahl | Personen mit neuen Einträgen |
| `entries` | Zahl | geschriebene Einträge |
| `names` | Zahl | neue Werte, Ehrungen und Beitragsarten |
| `problems` | [`ImportProblemOut`](#importproblemout)[] | was eine Regel abgelehnt hat, der Rest ist geschrieben |

### RegisterPersonOut

Das Stammblatt einer Person. Antwort von `GET`, `POST` und `PATCH …/register/people`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Person |
| `member_number` | Text | Mitgliedsnummer, im Verein eindeutig |
| `salutation` | Text? | Anrede |
| `first_name` | Text? | Vorname |
| `last_name` | Text? | Nachname |
| `birth_name` | Text? | Geburtsname |
| `birth_date` | Datum? | Geburtsdatum |
| `birth_place` | Text? | Geburtsort |
| `marital_status` | Text? | Familienstand |
| `wedding_date` | Datum? | Hochzeitsdatum |
| `occupation` | Text? | Beruf |
| `street` | Text? | Straße und Hausnummer |
| `postal_code` | Text? | Postleitzahl |
| `city` | Text? | Ort |
| `district` | Text? | Ortsteil |
| `country` | Text? | Land |
| `remark` | Text? | kurze Bemerkung für Listen |
| `memo` | Text? | lange Notiz; `null` für jeden ohne `mitglieder.bearbeiten` |
| `gema_free` | Boolean | von der GEMA-Meldung ausgenommen |
| `no_honours` | Boolean | möchte keine weiteren Ehrungen und steht nie unter den fälligen (#1410) |
| `user_id` | UUID? | Anmeldung der Person, falls es eine gibt |
| `linked_user` | [LinkedUserOut](#linkeduserout)? | das verknüpfte Konto mit Namen, `null` ohne eines |
| `access_link` | [AccessLinkInfoOut](#accesslinkinfoout)? | der offene Zugangslink, `null` ohne einen und ohne Schreibrecht (`mitglieder.bearbeiten`); das Token steht nie hier |
| `age` | Zahl? | volle Jahre am Tag `on`, `null` ohne Geburtsdatum |
| `minor` | Boolean | unter 18 am Tag `on`, aus dem Geburtsdatum berechnet (#716). Neues Feld |
| `guardian_missing` | Boolean | minderjährig und ohne Beziehung einer Art mit `guardian` (#716). Neues Feld; die Beziehungen liefert `GET …/people/{id}/relations` |
| `on` | Datum | Tag, auf den sich `current`, `age` und `main_status` beziehen |
| `main_status` | [ValueRefOut](#valuerefout)? | erster laufender Status in der Reihenfolge der Statusliste |
| `active_years` | [ActiveYearsOut](#activeyearsout) | Zeit, die für Ehrungen zählt, bis zum Tag `on` |
| `contacts` | Liste von [RegisterContactOut](#registercontactout) | Kontakte in ihrer Reihenfolge |
| `consents` | Liste von [ConsentOut](#consentout) | die vier Einwilligungen mit Datum und Urheber (#715) |
| `photo` | [PhotoOut](#photoout)? | das Foto, das der Aufruf bekommt, `null` ohne; das Bild selbst ist `GET …/people/{id}/photo` (#716). Neues optionales Feld |
| `fields` | Liste von [FieldValueOut](#fieldvalueout) | die eigenen Felder der Kartei, die der Aufruf sehen darf, mit den Werten der Person; Felder mit Sichtbarkeit `bearbeiten` nur für `mitglieder.bearbeiten` (#716). Neues optionales Feld |
| `statuses` | Liste von [PeriodOut](#periodout) | alle Status, neuester Beginn zuerst |
| `areas` | Liste von [PeriodOut](#periodout) | alle Bereiche, neuester Beginn zuerst |
| `functions` | Liste von [PeriodOut](#periodout) | alle Funktionen, neuester Beginn zuerst |
| `instruments` | Liste von [PersonInstrumentOut](#personinstrumentout) | Instrumente der Person |
| `created_at` | Zeitstempel | angelegt |
| `updated_at` | Zeitstempel | zuletzt geändert |

### RelationOtherOut

Die andere Person einer Beziehung (#716). Teil von `RelationOut`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Person |
| `member_number` | Text | Mitgliedsnummer |
| `name` | Text | Name, wie die Liste ihn zeigt |
| `external` | Boolean | die Person hat den Status „Extern“: außerhalb des Vereins, kein Mitglied |

### RelationOut

Eine Beziehung, wie das Blatt einer Person sie zeigt (#716). Antwort von `GET` und `POST …/register/people/{person_id}/relations`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der gespeicherten Beziehung, zum Entfernen |
| `kind_id` | UUID | Beziehungsart, siehe `/register/values` |
| `label` | Text | was die andere Person für diese ist: der Name der Art oder ihr `reverse_name`, je nach Seite |
| `other` | [RelationOtherOut](#relationotherout) | die andere Person |
| `guardian` | Boolean | die andere Person ist für diese erziehungsberechtigt (Art mit `guardian`) |

### NewExternalPerson

Eine Person außerhalb des Vereins, die zusammen mit einer Beziehung entsteht (#716). Sie bekommt den Status „Extern“ und zählt nicht als Mitglied. Teil von `RelationIn`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `first_name` | Text? | Vorname, höchstens 120 Zeichen; Vor- oder Nachname muss gefüllt sein |
| `last_name` | Text? | Nachname, höchstens 120 Zeichen |
| `contact_kind` | Text | Art des Kontakts, Standard `phone` (Werte wie [ContactIn](#contactin)) |
| `contact_value` | Text? | Nummer oder Adresse, höchstens 255 Zeichen; leer legt keinen Kontakt an |

### RelationIn

Body von `POST …/register/people/{person_id}/relations` (#716). Genau eines von `other_id` und `new_person` ist anzugeben, sonst `422`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind_id` | UUID | Beziehungsart (Liste `relation`), nicht archiviert |
| `label` | Text | `name` (Standard): die andere Person heißt beim Namen der Art, sie ist Person A; `reverse`: sie heißt beim `reverse_name`, diese Person ist Person A. Eine Art ohne `reverse_name` liest sich gleich |
| `other_id` | UUID? | eine Person des Vereins |
| `new_person` | [NewExternalPerson](#newexternalperson)? | statt `other_id`: eine neue Person mit dem Status „Extern“ |

### MaintainedOut

Ein Eintrag, den der Aufruf selbst pflegt: der eigene oder ein minderjähriges Kind (#716). Element der Antwort von `GET …/register/me/people`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Person, auch in `…/register/me/people/{id}` |
| `member_number` | Text | Mitgliedsnummer |
| `name` | Text | Name |
| `own` | Boolean | `true` für den eigenen Eintrag |
| `minor` | Boolean | heute unter 18 |

### LinkedUserOut

Das mit einer Person verknüpfte Konto (#713). Teil von `RegisterPersonOut`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Kontos |
| `display_name` | Text | Anzeigename |

### AccessLinkInfoOut

Der offene Zugangslink einer Person (#713). Teil von `RegisterPersonOut`, nie mit dem Token.

| Feld | Typ | Bedeutung |
|---|---|---|
| `expires_at` | Zeitstempel | bis wann der Link gilt |

### AccessLinkOut

Antwort von `POST …/register/people/{person_id}/access-link` (#713).

| Feld | Typ | Bedeutung |
|---|---|---|
| `url` | Text | absolute Adresse für die Person, enthält das Token und wird nie wieder angezeigt |
| `expires_at` | Zeitstempel | bis wann der Link gilt (14 Tage), einmal verwendbar |

### UserCandidateOut

Ein Konto, mit dem sich eine Person verknüpfen lässt (#713). Antwort von `GET …/register/users`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Kontos |
| `display_name` | Text | Anzeigename, keine E-Mail-Adresse |

### UserLinkIn

Body von `PUT …/register/people/{person_id}/user` (#713).

| Feld | Typ | Bedeutung |
|---|---|---|
| `user_id` | UUID | Konto aus `GET …/register/users` |

### AdmissionCandidateOut

Wer sich angemeldet hat und nicht in der Gruppe ist (#1375). Antwort von `GET …/register/admissions`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Kontos, `user_id` von `POST …/register/admissions` |
| `display_name` | Text | Anzeigename |
| `email` | Text? | E-Mail-Adresse |
| `person` | [`AdmissionPersonOut`](#admissionpersonout)? | die Person der Kartei, mit der das Konto schon verknüpft ist; `null`, wenn der Aufruf eine nennen muss |

### AdmissionPersonOut

Die Person, mit der ein Konto schon verknüpft ist. Teil von [`AdmissionCandidateOut`](#admissioncandidateout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Person |
| `member_number` | Text | Mitgliedsnummer |
| `name` | Text | Vor- und Nachname |

### AdmissionIn

Body von `POST …/register/admissions` (#1375).

| Feld | Typ | Bedeutung |
|---|---|---|
| `user_id` | UUID, **Pflicht** | Konto aus `GET …/register/admissions` |
| `email` | Text? | die Adresse, mit der `GET …/register/admissions?email=` das Konto gefunden hat; nötig, wenn es ohne Gruppe wartet und die Installation mehrere Konten hat |
| `person_id` | UUID? | die Person der Kartei, zu der das Konto gehört; darf fehlen, wenn es schon verknüpft ist |
| `person` | [`PersonIn`](#personin)? | statt `person_id` eine neue Person, wie bei `POST …/register/people` |
| `area_id` | UUID? | Bereich dieser Gruppe, beginnt heute; ohne Angabe der erste der Gruppe |
| `function_id` | UUID? | Funktion, beginnt heute und bringt ihre Rolle mit |
| `role_ids` | Liste von UUID | weitere Rollen der Gruppe neben „Mitglied“, höchstens 50, braucht `gruppe.rollen`; Standard leer |

### AdmissionOut

Was beim Aufnehmen entstanden ist (#1375).

| Feld | Typ | Bedeutung |
|---|---|---|
| `person` | [`RegisterPersonOut`](#registerpersonout) | das Stammblatt der Person |
| `member` | [`MemberOut`](#memberout) | das neue Mitglied der Gruppe |

### PersonIn

Body von `POST …/register/people`. Ein Vorname oder Nachname ist nötig, alle Texte sind sonst optional und leer, wenn sie fehlen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `member_number` | Text? | Mitgliedsnummer, 1 bis 32 Zeichen; ohne Angabe die nächste freie |
| `salutation` | Text? | Anrede, höchstens 64 Zeichen |
| `first_name` | Text? | Vorname, höchstens 120 Zeichen |
| `last_name` | Text? | Nachname, höchstens 120 Zeichen |
| `birth_name` | Text? | Geburtsname, höchstens 120 Zeichen |
| `birth_date` | Datum? | Geburtsdatum, nicht in der Zukunft |
| `birth_place` | Text? | Geburtsort, höchstens 120 Zeichen |
| `marital_status` | Text? | Familienstand, höchstens 64 Zeichen |
| `wedding_date` | Datum? | Hochzeitsdatum |
| `occupation` | Text? | Beruf, höchstens 120 Zeichen |
| `street` | Text? | Straße, höchstens 200 Zeichen |
| `postal_code` | Text? | Postleitzahl, höchstens 32 Zeichen |
| `city` | Text? | Ort, höchstens 120 Zeichen |
| `district` | Text? | Ortsteil, höchstens 120 Zeichen |
| `country` | Text? | Land, höchstens 120 Zeichen |
| `remark` | Text? | kurze Bemerkung, höchstens 255 Zeichen |
| `memo` | Text? | lange Notiz, höchstens 20000 Zeichen |
| `gema_free` | Boolean | von der GEMA-Meldung ausgenommen, Standard `false` |
| `no_honours` | Boolean | möchte keine weiteren Ehrungen (#1410), Standard `false`; verliehene und vorgesehene bleiben |
| `contacts` | Liste von [ContactIn](#contactin) | Kontakte, höchstens 50 |
| `initial_status_id` | UUID? | Status, mit dem die Person beginnt (Eintrag der Statusliste, nicht archiviert); ohne Angabe keiner. Es gelten die Regeln eines Zeitraums, der später dazukommt: Die Zeit als „Aushilfe“, „Gast“ oder „Extern“ zählt nicht für Ehrungen, und der Verlauf nennt den Zeitraum (#1069) |
| `initial_status_from` | Datum? | Beginn dieses Status, ohne Angabe heute |
| `confirm_duplicate` | Boolean | anlegen, obwohl es eine Person mit gleichem Namen und Geburtsdatum gibt (sonst `409` mit den Treffern), Standard `false` |

### PersonPatch

Body von `PATCH …/register/people/{person_id}`. Ausgelassene Felder bleiben, `null` leert einen Text oder ein Datum (nicht aber `member_number`, `gema_free`, `no_honours` und `contacts`).

| Feld | Typ | Bedeutung |
|---|---|---|
| `member_number` | Text | neue Mitgliedsnummer, 1 bis 32 Zeichen, nicht leer |
| `salutation`, `first_name`, `last_name`, `birth_name`, `birth_date`, `birth_place`, `marital_status`, `wedding_date`, `occupation`, `street`, `postal_code`, `city`, `district`, `country`, `remark`, `memo`, `gema_free`, `no_honours` | wie in [PersonIn](#personin)? | die Felder mit denselben Grenzen; Vor- und Nachname dürfen danach nicht beide leer sein |
| `contacts` | Liste von [ContactIn](#contactin) | ersetzt alle Kontakte der Person in dieser Reihenfolge, höchstens 50; `[]` leert die Liste, kein `null` |

### ContactKind

Art eines Kontakts ([ContactIn](#contactin)).

| Wert | Bedeutung |
|---|---|
| `phone` | Telefon (Festnetz) |
| `mobile` | Mobiltelefon |
| `fax` | Fax |
| `email` | E-Mail-Adresse |

### ContactScope

Ob ein Kontakt privat oder geschäftlich ist.

| Wert | Bedeutung |
|---|---|
| `private` | privat |
| `business` | geschäftlich |

### Sharing

Bis zu welcher Ebene ein Kontakt weitergegeben werden darf.

| Wert | Bedeutung |
|---|---|
| `intern` | nur intern, für die Verwaltung des Vereins |
| `verein` | innerhalb des Vereins |
| `verband` | auch an den Verband |

### OwnRegisterOut

Das eigene Stammblatt, Antwort von `GET` und `PATCH …/register/me` (#715). Alle Felder von [RegisterPersonOut](#registerpersonout) außer `memo`, `user_id`, `linked_user`, `access_link`, `on` und den Verknüpfungen, dazu die Einwilligungen und die Bankdaten.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Eintrags |
| `member_number` | Text | Mitgliedsnummer |
| `salutation` | Text? | Anrede |
| `first_name` | Text? | Vorname |
| `last_name` | Text? | Nachname |
| `birth_name` | Text? | Geburtsname |
| `birth_date` | Datum? | Geburtsdatum |
| `birth_place` | Text? | Geburtsort |
| `marital_status` | Text? | Familienstand |
| `wedding_date` | Datum? | Hochzeitsdatum |
| `occupation` | Text? | Beruf |
| `street` | Text? | Straße und Hausnummer |
| `postal_code` | Text? | Postleitzahl |
| `city` | Text? | Ort |
| `district` | Text? | Ortsteil |
| `country` | Text? | Land |
| `remark` | Text? | kurze Bemerkung für Listen |
| `gema_free` | Boolean | von der GEMA-Meldung ausgenommen |
| `no_honours` | Boolean | Vermerk „Keine weiteren Ehrungen“ der Kartei (#1410), nur lesbar |
| `age` | Zahl? | volle Jahre heute, `null` ohne Geburtsdatum |
| `main_status` | [ValueRefOut](#valuerefout)? | erster laufender Status in der Reihenfolge der Statusliste |
| `active_years` | [ActiveYearsOut](#activeyearsout) | Zeit, die für Ehrungen zählt |
| `contacts` | Liste von [OwnContactOut](#owncontactout) | Kontakte in ihrer Reihenfolge, mit Id |
| `consents` | Liste von [ConsentOut](#consentout) | alle vier Einwilligungen, auch die nie gesetzten |
| `photo` | [PhotoOut](#photoout)? | das eigene Foto (das der Kartei, sonst das Profilbild), `null` ohne; das Bild ist `GET …/register/me/photo` (#716). Neues optionales Feld |
| `fields` | Liste von [FieldValueOut](#fieldvalueout) | die eigenen Felder der Kartei mit Sichtbarkeit `lesen` und die eigenen Werte, nur lesbar; Felder mit Sichtbarkeit `bearbeiten` fehlen (#716). Neues optionales Feld |
| `statuses` | Liste von [PeriodOut](#periodout) | alle Status, neuester Beginn zuerst |
| `areas` | Liste von [PeriodOut](#periodout) | alle Bereiche, neuester Beginn zuerst |
| `functions` | Liste von [PeriodOut](#periodout) | alle Funktionen, neuester Beginn zuerst |
| `instruments` | Liste von [PersonInstrumentOut](#personinstrumentout) | Instrumente der Person |
| `bank` | [OwnBankOut](#ownbankout)? | die eigenen Bankdaten, IBAN nur verkürzt; `null` ohne gespeicherte Daten und immer auf dem Blatt einer minderjährigen Person, auch für sie selbst (#1240) |
| `created_at` | Zeitstempel | angelegt |
| `updated_at` | Zeitstempel | zuletzt geändert |

### OwnBankOut

Die eigenen Bankdaten in [OwnRegisterOut](#ownregisterout) (#1240), nur lesbar. Die Felder heißen und bedeuten dasselbe wie in [BankOut](#bankout). BIC, Mandatsreferenz, die Benutzung des Mandats und die Person hinter dem Kontoinhaber fehlen, sie braucht nur, wer die Beiträge verwaltet.

| Feld | Typ | Bedeutung |
|---|---|---|
| `payment_method` | [PaymentMethod](#paymentmethod) | Zahlungsart |
| `iban_hint` | Text? | Land und letzte vier Stellen, etwa `DE•• •••• 3000`, `null` ohne IBAN |
| `holder_name` | Text? | Name des Kontoinhabers, wie er eingetragen ist |
| `mandate_date` | Datum? | Tag der Unterschrift, `null` ohne Mandat |
| `mandate_state` | [MandateState](#mandatestate) | Stand des Mandats |
| `mandates` | Liste von [OwnMandateOut](#ownmandateout) | Mandate für weitere Rechtsträger, nach Name; leer ohne (#1391) |

### OwnMandateOut

Dein SEPA-Mandat für einen weiteren Rechtsträger, etwa einen Förderverein (#1391), in [OwnBankOut](#ownbankout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `legal_entity` | Text | Name des Rechtsträgers |
| `mandate_date` | Datum? | Tag der Unterschrift |
| `mandate_state` | [MandateState](#mandatestate) | Stand des Mandats |

### OwnPatch

Body von `PATCH …/register/me` (#715): was ein Mitglied an seinem Eintrag selbst ändern darf. Jedes andere Feld, etwa ein Name, das Geburtsdatum, der Status oder die Notiz, wird mit `422` abgelehnt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `street` | Text? | Straße und Hausnummer, höchstens 200 Zeichen; `null` leert |
| `postal_code` | Text? | Postleitzahl, höchstens 32 Zeichen |
| `city` | Text? | Ort, höchstens 120 Zeichen |
| `district` | Text? | Ortsteil, höchstens 120 Zeichen |
| `country` | Text? | Land, höchstens 120 Zeichen |
| `consents` | [ConsentChanges](#consentchanges) | Einwilligungen, die erteilt oder widerrufen werden; ausgelassene bleiben |

### OwnContactOut

Ein Kontakt des eigenen Eintrags mit seiner Id: alle Felder von [ContactIn](#contactin), dazu:

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Kontakts, für die Routen `…/register/me/contacts/{own_contact_id}` |
| `position` | Zahl | Platz in der Liste, der erste ist 0 |

### OwnContactPatch

Body von `PATCH …/register/me/contacts/{own_contact_id}`. Ausgelassene Felder bleiben; ein unbekanntes Feld wird mit `422` abgelehnt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | [ContactKind](#contactkind) | Art des Kontakts |
| `scope` | [ContactScope](#contactscope) | privat oder geschäftlich |
| `value` | Text | Nummer oder Adresse, höchstens 255 Zeichen |
| `remark` | Text? | Bemerkung, höchstens 255 Zeichen |
| `sharing` | [Sharing](#sharing) | bis zu welcher Ebene der Kontakt weitergegeben werden darf |

### ConsentOut

Eine Einwilligung einer Person (#715), Element von `consents` in [OwnRegisterOut](#ownregisterout) und [RegisterPersonOut](#registerpersonout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | [ConsentKind](#consentkind) | welche Einwilligung |
| `granted` | Boolean | ob sie jetzt erteilt ist; nie gesetzt heißt `false` |
| `changed_at` | Zeitstempel? | wann sie zuletzt erteilt oder widerrufen wurde, `null` solange sie nie gesetzt wurde |
| `changed_by_id` | UUID? | wer sie zuletzt gesetzt hat (die Person selbst oder der Mitgliederwart auf Papier) |
| `changed_by_name` | Text? | Name dieses Benutzers, `null` ohne einen |

### ConsentChanges

Body von `PUT …/register/people/{person_id}/consents` und Feld `consents` von [OwnPatch](#ownpatch). `true` erteilt, `false` widerruft; ausgelassene Felder und `null` lassen die Einwilligung wie sie ist. Unbekannte Felder gibt es mit `422` zurück.

| Feld | Typ | Bedeutung |
|---|---|---|
| `photo_web` | Boolean? | Foto auf der Website |
| `photo_tutti` | Boolean? | Foto in Tutti |
| `association` | Boolean? | Weitergabe an den Verband |
| `birthday` | Boolean? | Geburtstag in Listen |

### ConsentKind

Welche Einwilligung gemeint ist ([ConsentOut](#consentout)).

| Wert | Bedeutung |
|---|---|
| `photo_web` | Foto auf der Website |
| `photo_tutti` | Foto in Tutti |
| `association` | Weitergabe an den Verband; für den Verbandsexport, der sie vor der Weitergabe prüft (#723) |
| `birthday` | Geburtstag in Listen; ohne sie zeigt die Mitgliederliste (Spalte „Geburtstag“) kein Geburtsdatum |

### ChangeNoticeOut

Ein Hinweis „Geänderte Daten“ (#715): ein Mitglied hat einen Teil seines Eintrags geändert. Nie mit den Werten.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Hinweises |
| `person_id` | UUID | Id der Person |
| `person_name` | Text | Name der Person |
| `member_number` | Text | Mitgliedsnummer |
| `part` | [ChangeGroup](#changegroup) | was sich geändert hat |
| `changed_at` | Zeitstempel | Zeit der letzten Änderung dieses Teils |
| `changed_by_id` | UUID? | Konto, das geändert hat |
| `changed_by_name` | Text? | Name dieses Kontos, `null` ohne eines |
| `done_at` | Zeitstempel? | wann der Hinweis erledigt wurde, `null` solange er offen ist |

### ChangeNoticePage

Antwort von `GET /g/{slug}/register/changes`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [ChangeNoticeOut](#changenoticeout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### ChangeGroup

Welcher Teil des Eintrags sich geändert hat ([ChangeNoticeOut](#changenoticeout)).

| Wert | Bedeutung |
|---|---|
| `address` | Anschrift |
| `contact` | ein Kontakt wurde hinzugefügt, geändert oder gelöscht |
| `sharing` | die Weitergabe-Stufe eines Kontakts |
| `consent` | eine Einwilligung |
| `photo` | das eigene Foto wurde hochgeladen oder entfernt (#716) |

### FieldOut

Ein eigenes Feld der Kartei (#716). Antwort der Routen unter `…/register/fields`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Feldes |
| `name` | Text | Name, im Verein eindeutig (ohne Beachtung der Schreibweise) |
| `kind` | [FieldKind](#fieldkind) | Art des Feldes |
| `choices` | Liste von Text | Auswahlmöglichkeiten eines `choice`-Feldes, sonst leer |
| `visibility` | [FieldVisibility](#fieldvisibility) | wer die Werte sieht |
| `position` | Zahl | Platz in der Liste, das erste ist 0 |
| `usage` | Zahl | Zahl der Personen mit einem Wert in diesem Feld |

### FieldIn

Body von `POST …/register/fields`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Name, im Verein eindeutig |
| `kind` | [FieldKind](#fieldkind) | Art des Feldes |
| `choices` | Liste von Text | Auswahlmöglichkeiten, Pflicht bei `choice`, sonst ignoriert; Standard leer |
| `visibility` | [FieldVisibility](#fieldvisibility) | Standard `lesen` |

### FieldPatch

Body von `PATCH …/register/fields/{field_id}`; ausgelassene Felder bleiben.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | neuer Name |
| `kind` | [FieldKind](#fieldkind) | nur die gespeicherte Art wird angenommen, jede andere mit `422` abgelehnt |
| `choices` | Liste von Text | neue Auswahlmöglichkeiten eines `choice`-Feldes; eine, die noch Werte benutzen, lässt sich nicht entfernen (`409`) |
| `visibility` | [FieldVisibility](#fieldvisibility) | neue Sichtbarkeit |

### FieldOrder

Body von `PUT …/register/fields/order`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `ids` | Liste von UUID | Ids der Felder in der neuen Reihenfolge; nicht genannte folgen in ihrer alten Reihenfolge |

### FieldValueOut

Der Wert eines eigenen Feldes bei einer Person (#716). Element von `fields` in [RegisterPersonOut](#registerpersonout) und [OwnRegisterOut](#ownregisterout), Antwort von `PUT …/people/{person_id}/fields`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `field_id` | UUID | Id des Feldes |
| `name` | Text | Name des Feldes |
| `kind` | [FieldKind](#fieldkind) | Art des Feldes |
| `choices` | Liste von Text | Auswahlmöglichkeiten eines `choice`-Feldes |
| `visibility` | [FieldVisibility](#fieldvisibility) | wer die Werte sieht |
| `value` | Text? | gespeicherte Schreibweise: Text wie eingegeben, Zahl mit Punkt (`12.5`), Datum als `JJJJ-MM-TT`, Ja/Nein als `1` oder `0`, eine Auswahl mit ihrem Namen; `null` ohne Wert |

### FieldValuesIn

Body von `PUT …/register/people/{person_id}/fields`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `values` | Objekt | neuer Wert je Feld-Id; `null` oder leerer Text entfernt einen Wert, ausgelassene Felder bleiben. Eine Zahl als Zahl oder Text, Ja/Nein als Wahrheitswert, `1`/`0` oder `ja`/`nein` |

### FieldKind

Art eines eigenen Feldes ([FieldOut](#fieldout)).

| Wert | Bedeutung |
|---|---|
| `text` | Text |
| `number` | Zahl |
| `date` | Datum |
| `bool` | Ja/Nein |
| `choice` | Auswahl aus `choices` |

### FieldVisibility

Wer die Werte eines eigenen Feldes sieht ([FieldOut](#fieldout)).

| Wert | Bedeutung |
|---|---|
| `lesen` | jeder, der die Kartei lesen darf, und die Person selbst in „Meine Daten“ |
| `bearbeiten` | nur Mitglieder mit `mitglieder.bearbeiten`; für alle anderen fehlt das Feld beim Lesen, auch als Filter über seine Id (`404`) |

### PhotoOut

Das Foto, das ein Aufruf für eine Person bekommt (#716). Antwort von `POST …/photo`, Teil von `RegisterPersonOut` und `OwnRegisterOut`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `source` | Text | `register` für das Foto der Kartei, `profile` für das Profilbild des verknüpften Kontos (gilt, wenn die Person kein eigenes Foto hat) |
| `consent` | Boolean | ob die Person in „Foto in Tutti“ (`photo_tutti`) eingewilligt hat; `false` sehen nur Mitglieder mit `mitglieder.bearbeiten` und die Person selbst |
| `version` | Text | ändert sich mit jedem neuen Bild, für den Zwischenspeicher |

### HonourOut

Eine Ehrung des Katalogs (#717). Antwort der Routen unter `…/register/honour-catalog`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Ehrung |
| `name` | Text | Name, im Verein eindeutig (ohne Beachtung der Schreibweise) |
| `issuer` | [HonourIssuer](#honourissuer) | wer sie verleiht |
| `basis` | [HonourBasis](#honourbasis) | was die Jahre zählen |
| `years` | Zahl? | volle Jahre, die erreicht sein müssen, `null` ohne Regel und bei `conditions` |
| `function_value_id` | UUID? | die Funktion einer Regel `function_years`, die genau eine zählt, `null` für jede Funktion und bei mehreren (dann stehen sie in `offices`, #1454) |
| `function_name` | Text? | Name dieser Funktion, `null` ohne |
| `min_active_years` | Zahl | aktive Jahre, die eine Regel `total_years` mindestens verlangt, 0 ohne Mindestzahl |
| `max_years_after_end` | Zahl? | Frist: so viele Jahre darf das Ende der gezählten Zeit am Stichtag höchstens zurückliegen, `null` ohne Frist |
| `own_club_only` | Boolean | nur die Zeit im eigenen Verein zählt, die Status mit `other_club` zählen weder für `years` noch für `min_active_years` (#1440). Neues Feld |
| `conditions` | Liste von [HonourConditionOut](#honourconditionout) | die Voraussetzungen bei `conditions`, eine genügt, sonst leer (#1441). Neues Feld |
| `offices` | Liste von [HonourOfficeOut](#honourofficeout) | die Funktionen, deren Zeit zählt, nach Name: bei `function_years` alle ausgewählten, auch eine einzelne, leer für jede Funktion (#1454), bei `conditions` die für die Amtsjahre (#1441). Neues Feld |
| `grants_honorary` | Boolean | die Ehrung ist die Ehrenmitgliedschaft: Ehrenmitglieder werden für sie nicht vorgeschlagen (#1441). Neues Feld |
| `position` | Zahl | Platz im Katalog, der erste ist 0 |
| `archived` | Boolean | eine archivierte Ehrung wird nicht mehr angeboten und nicht berechnet |
| `usage` | Zahl | Zahl der Personen, die die Ehrung haben (vorgesehen oder verliehen) |

### HonourIn

Body von `POST …/register/honour-catalog`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Name, im Verein eindeutig |
| `issuer` | [HonourIssuer](#honourissuer) | Standard `verein` |
| `basis` | [HonourBasis](#honourbasis) | Standard `none` |
| `years` | Zahl? | 1 bis 100, Pflicht mit einer Regel, ohne Regel und bei `conditions` nicht erlaubt (`422`) |
| `function_value_id` | UUID? | nur bei `function_years`: Id der einzigen Funktion, die zählt, aus `…/register/values`. Mehrere stehen in `office_value_ids`; nennt der Body in beiden eine Funktion, muss es dieselbe sein (`422`) |
| `min_active_years` | Zahl | nur bei `total_years`: 0 bis 100, Standard 0 (keine Mindestzahl) |
| `max_years_after_end` | Zahl? | nur mit einer Regel außer `conditions`: 1 bis 100, `null` (Standard) ohne Frist |
| `own_club_only` | Boolean | nur bei `active_years`, `member_years`, `supporting_years`, `total_years` und `conditions`: nur die Zeit im eigenen Verein zählt, Standard `false` (#1440) |
| `conditions` | Liste von [HonourConditionIn](#honourconditionin) | nur bei `conditions` und dort Pflicht: 1 bis 5 Voraussetzungen, eine genügt (#1441) |
| `office_value_ids` | Liste von UUID | nur bei `function_years` und `conditions`: Ids der Funktionen aus `…/register/values`. Bei `function_years` zählt ihre Zeit zusammen, leer zählt jede Funktion (#1454). Bei `conditions` zählt sie als Amtsjahre, Pflicht, sobald eine Voraussetzung Amtsjahre verlangt (#1441) |
| `grants_honorary` | Boolean | die Ehrung ist die Ehrenmitgliedschaft, bei jeder Grundlage möglich, Standard `false` (#1441) |

### HonourPatch

Body von `PATCH …/register/honour-catalog/{honour_id}`; ausgelassene Felder bleiben.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | neuer Name |
| `issuer` | [HonourIssuer](#honourissuer) | neuer Herausgeber |
| `basis` | [HonourBasis](#honourbasis) | neue Grundlage; was nicht zu ihr gehört, entfällt: bei `none` und `conditions` Jahre und Frist, ohne `conditions` die Voraussetzungen, bei jedem Wechsel die Funktionen, ohne `total_years` die Mindestzahl, bei `none` und `function_years` auch `own_club_only` |
| `years` | Zahl? | neue Jahre |
| `function_value_id` | UUID? | ersetzt die Funktionen einer Regel `function_years` durch diese eine. `null` nimmt eine einzelne weg (dann zählt jede), mehrere ausgewählte bleiben dabei stehen: Sie leert `office_value_ids: []` (#1454) |
| `min_active_years` | Zahl | neue Mindestzahl aktiver Jahre, 0 für keine |
| `max_years_after_end` | Zahl? | neue Frist, `null` für keine |
| `own_club_only` | Boolean | nur die Zeit im eigenen Verein zählen oder wieder alle (#1440) |
| `conditions` | Liste von [HonourConditionIn](#honourconditionin) | ersetzt alle Voraussetzungen (#1441) |
| `office_value_ids` | Liste von UUID | ersetzt alle Funktionen, bei `function_years` auch die aus `function_value_id` (#1441, #1454) |
| `grants_honorary` | Boolean | ob die Ehrung die Ehrenmitgliedschaft ist (#1441) |
| `archived` | Boolean | archivieren oder wieder anbieten |

### HonourConditionOut

Eine Voraussetzung einer Ehrung (#1441). Element von `conditions` in [HonourOut](#honourout), in [HonourDueOut](#honourdueout) die erfüllte.

| Feld | Typ | Bedeutung |
|---|---|---|
| `member_years` | Zahl | volle Mitgliedsjahre, die sie verlangt |
| `office_years` | Zahl | volle Amtsjahre in den Funktionen aus `offices`, die sie dazu verlangt, 0 ohne |

### HonourConditionIn

Eine Voraussetzung im Body von [HonourIn](#honourin) und [HonourPatch](#honourpatch) (#1441).

| Feld | Typ | Bedeutung |
|---|---|---|
| `member_years` | Zahl | Pflicht, 1 bis 100 |
| `office_years` | Zahl | 0 bis 100, Standard 0 (keine Amtsjahre nötig) |

### HonourOfficeOut

Eine Funktion, deren Zeit bei einer Ehrung zählt (#1441, #1454). Element von `offices` in [HonourOut](#honourout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Funktion in `…/register/values` |
| `name` | Text | Name der Funktion |

### HonourOrder

Body von `PUT …/register/honour-catalog/order`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `ids` | Liste von UUID | Ids der Ehrungen in der neuen Reihenfolge; nicht genannte folgen in ihrer alten Reihenfolge |

### PersonHonourOut

Eine Ehrung einer Person (#717). Antwort der Routen unter `…/register/people/{person_id}/honours` und von `plan` und `award`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Eintrags |
| `honour_id` | UUID | Id der Ehrung im Katalog |
| `honour_name` | Text | Name der Ehrung |
| `issuer` | [HonourIssuer](#honourissuer) | wer sie verleiht |
| `state` | [HonourState](#honourstate) | `planned` (vorgesehen) oder `awarded` (verliehen) |
| `year` | Zahl? | Jahr der Ehrung, bei vorgesehenen das geplante Jahr |
| `awarded_on` | Datum? | Tag der Verleihung, nur bei verliehenen |
| `occasion` | Text? | wo sie überreicht wurde oder wird |
| `remark` | Text? | Bemerkung |
| `has_certificate` | Boolean | ob eine Urkunde gespeichert ist |
| `certificate_name` | Text? | Dateiname der Urkunde, `null` ohne |
| `created_at` | Zeitpunkt | Zeitpunkt des Anlegens |

### PersonHonourIn

Body von `POST …/register/people/{person_id}/honours`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `honour_id` | UUID | Id der Ehrung im Katalog |
| `state` | [HonourState](#honourstate) | `planned` oder `awarded` |
| `year` | Zahl? | Jahr der Ehrung, Pflicht bei `planned`, bei `awarded` das Jahr des Tages, wenn ausgelassen |
| `awarded_on` | Datum? | Tag der Verleihung, Pflicht bei `awarded`, nicht in der Zukunft (`422`) |
| `occasion` | Text? | Anlass, höchstens 200 Zeichen |
| `remark` | Text? | Bemerkung, höchstens 255 Zeichen |

### PersonHonourPatch

Body von `PATCH …/register/people/{person_id}/honours/{honour_entry_id}`; ausgelassene Felder bleiben.

| Feld | Typ | Bedeutung |
|---|---|---|
| `state` | [HonourState](#honourstate) | von `planned` auf `awarded` und zurück; bei `planned` entfällt das Datum |
| `year` | Zahl? | Jahr der Ehrung |
| `awarded_on` | Datum? | Tag der Verleihung |
| `occasion` | Text? | Anlass |
| `remark` | Text? | Bemerkung |

### HonourDueListOut

Was in einem Jahr fällig ist und was dafür vorgesehen ist (#717). Antwort von `GET …/register/honours/due`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `year` | Zahl | das Jahr |
| `cutoff` | Datum | Stichtag, der 31. Dezember des Jahres |
| `due` | Liste von [HonourDueOut](#honourdueout) | Personen, die eine Ehrung erreichen, die sie weder haben noch vorgesehen haben |
| `planned` | Liste von [HonourPlannedOut](#honourplannedout) | die für das Jahr vorgesehenen Ehrungen |

### HonourDueOut

Eine Person, die im Jahr eine Ehrung erreicht (#717). Element von `due` in [HonourDueListOut](#honourduelistout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `person_id` | UUID | Id der Person |
| `person_name` | Text | Name der Person |
| `member_number` | Text | Mitgliedsnummer |
| `honour_id` | UUID | Id der Ehrung |
| `honour_name` | Text | Name der Ehrung |
| `issuer` | [HonourIssuer](#honourissuer) | wer sie verleiht |
| `years` | Zahl | volle Kalenderjahre, die die Grundlage am Stichtag zählt |
| `years_exact` | Dezimalzahl als Text | dieselbe Zeit mit einer Nachkommastelle: volle Jahre plus die Zehntel des laufenden, abgeschnitten, z. B. `25.0`, bisher eine Zahl (#1275) |
| `since` | Datum? | erster Tag, den die Grundlage zählt |
| `joined` | Datum? | erster Tag eines Status als Mitglied (der Eintritt), `null` wenn er nicht bekannt ist |
| `incomplete` | Wahrheitswert | ein Zeitraum der Grundlage hat keinen Beginn, die Zeit ist also länger |
| `condition` | [HonourConditionOut](#honourconditionout)? | die erste Voraussetzung, die die Person erfüllt, `null` bei einer anderen Grundlage (#1441). Neues Feld |
| `office_years_exact` | Dezimalzahl als Text? | Amtsjahre in den Funktionen der Ehrung mit einer Nachkommastelle, `null`, wenn sie keine zählt (#1441). Neues Feld |
| `function_names` | Liste von Text | bei `function_years` die Funktionen, aus denen die Jahre stammen, die früheste zuerst, sonst leer (#1454). Neues Feld |

### HonourPlannedOut

Eine für das Jahr vorgesehene Ehrung (#717). Element von `planned` in [HonourDueListOut](#honourduelistout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Eintrags, für `unplan` |
| `person_id` | UUID | Id der Person |
| `person_name` | Text | Name der Person |
| `member_number` | Text | Mitgliedsnummer |
| `honour_id` | UUID | Id der Ehrung |
| `honour_name` | Text | Name der Ehrung |
| `issuer` | [HonourIssuer](#honourissuer) | wer sie verleiht |
| `year` | Zahl | das Jahr, für das sie vorgesehen ist |
| `occasion` | Text? | Anlass |
| `honorary_member` | Boolean | die Person ist inzwischen Ehrenmitglied und bekommt nach der Regel des Vereins keine Vereinsehrungen mehr (`honorary_ends_club_honours` in [HonourSettingsOut](#honoursettingsout), #1442). Die vorgesehene Ehrung bleibt, bis sie jemand zurücknimmt. Neues Feld |

### HonoraryListOut

Wem der Status „Ehrenmitglied“ noch fehlt (#1441). Antwort von `GET …/register/honours/honorary`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `values` | Liste von [HonoraryValueOut](#honoraryvalueout) | die Status mit der Bedeutung `honorary`, der erste ist der Standard; leer, wenn der Verein keinen hat, dann lässt sich niemand eintragen |
| `people` | Liste von [HonoraryPersonOut](#honorarypersonout) | die Personen nach Name |

### HonoraryValueOut

Ein Status für die Ehrenmitgliedschaft (#1441). Element von `values` in [HonoraryListOut](#honorarylistout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Werts |
| `name` | Text | Name des Status |

### HonoraryPersonOut

Eine Person mit der Ehrenmitgliedschaft als Ehrung und ohne den Status (#1441). Element von `people` in [HonoraryListOut](#honorarylistout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `person_id` | UUID | Id der Person |
| `person_name` | Text | Name der Person |
| `member_number` | Text | Mitgliedsnummer |
| `honour_entry_id` | UUID | Id der Ehrung der Person, für `POST …/honorary-status` |
| `honour_name` | Text | Name der Ehrung |
| `state` | [HonourState](#honourstate) | vorgesehen oder verliehen |
| `year` | Zahl? | Jahr einer vorgesehenen Ehrung |
| `awarded_on` | Datum? | Tag der Verleihung, nur wenn verliehen |
| `statuses` | Liste von [HonoraryRunningOut](#honoraryrunningout) | die Status der Person, die heute laufen |

### HonoraryRunningOut

Ein laufender Status einer solchen Person (#1441). Element von `statuses` in [HonoraryPersonOut](#honorarypersonout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `period` | [PeriodItemOut](#perioditemout) | der Zeitraum |
| `ends` | Boolean | endet ohne weitere Angabe am Tag vor der Ehrenmitgliedschaft: ein fördernder Status endet, ein aktiver läuft weiter |

### HonoraryStatusIn

Body von `POST …/register/people/{person_id}/honours/{honour_entry_id}/honorary-status` (#1441).

| Feld | Typ | Bedeutung |
|---|---|---|
| `on` | Datum? | erster Tag als Ehrenmitglied, auch in der Zukunft, Standard heute |
| `value_id` | UUID? | der Status, einer aus `values` von [HonoraryListOut](#honorarylistout), Standard der erste |
| `end_period_ids` | Liste von UUID? | Statuszeiträume, die am Tag davor enden, höchstens 50. Ohne Angabe enden die fördernden und ein aktiver läuft weiter, eine leere Liste beendet keinen |

### HonoraryStatusOut

Das Ergebnis des Eintragens (#1441).

| Feld | Typ | Bedeutung |
|---|---|---|
| `period` | [PeriodItemOut](#perioditemout) | der neue Status |
| `ended` | Liste von [PeriodItemOut](#perioditemout) | die Status, die am Tag davor enden |
| `warnings` | Liste von Text | Überschneidungen mit einem Zeitraum desselben Status, gespeichert wird trotzdem |

### HonourSettingsOut

Die Regeln des Vereins für alle Ehrungen (#1440, #1442). Antwort von `GET` und `PATCH …/register/honour-settings`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `active_covers_supporting` | Boolean | eine verliehene Ehrung für aktive Jahre (`active_years`) ersetzt beim selben Herausgeber die Stufen `supporting_years` und `total_years` bis zur gleichen Zahl von Jahren |
| `honorary_ends_club_honours` | Boolean | Ehrenmitglieder bekommen keine weiteren Ehrungen des Herausgebers `verein`, sobald der Status eingetragen ist; die von `verband` und `kreis` werden weiter fällig |

### HonourSettingsPatch

Body von `PATCH …/register/honour-settings`; ausgelassene Felder bleiben.

| Feld | Typ | Bedeutung |
|---|---|---|
| `active_covers_supporting` | Boolean | siehe `HonourSettingsOut` |
| `honorary_ends_club_honours` | Boolean | siehe `HonourSettingsOut` |

### HonourPairIn

Eine ausgewählte Person mit einer Ehrung (#717). Element von `items` in [HonourPlanIn](#honourplanin) und [HonourAwardIn](#honourawardin).

| Feld | Typ | Bedeutung |
|---|---|---|
| `person_id` | UUID | Id der Person |
| `honour_id` | UUID | Id der Ehrung |

### HonourPlanIn

Body von `POST …/register/honours/plan`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `year` | Zahl | Jahr der Ehrung, 1900 bis 2200 |
| `items` | Liste von [HonourPairIn](#honourpairin) | die Auswahl, 1 bis 500 Paare ohne Doppelte |

### HonourAwardIn

Body von `POST …/register/honours/award`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `year` | Zahl | das Jahr, für das die Liste gemacht wurde |
| `items` | Liste von [HonourPairIn](#honourpairin) | die Auswahl, 1 bis 500 Paare ohne Doppelte |
| `awarded_on` | Datum | Tag der Verleihung, nicht in der Zukunft (`422`) |
| `occasion` | Text? | Anlass, höchstens 200 Zeichen |

### HonourUnplanIn

Body von `POST …/register/honours/unplan`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `entry_ids` | Liste von UUID | Ids vorgesehener Einträge (`HonourPlannedOut.id`), 1 bis 500 |

### HonourTopicIn

Body von `POST …/register/honours/topic`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `year` | Zahl? | das Jahr, 1900 bis 2200 (Standard: das laufende Jahr) |

### HonourTopicOut

Antwort von `POST …/register/honours/topic`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `topic_id` | UUID | Id des Themas in `/committee/topics` |
| `title` | Text | `Ehrungen <Jahr>`, in der Sprache der Anfrage |
| `confidential` | Wahrheitswert | `true`, wenn das Mitglied das Recht für vertrauliche Punkte hat; nur dann nennt der Text das Eintrittsdatum |

### HonourIssuer

Wer eine Ehrung verleiht ([HonourOut](#honourout)).

| Wert | Bedeutung |
|---|---|
| `verband` | der Verband |
| `verein` | der Verein |
| `kreis` | der Kreis |

### HonourBasis

Was die Jahre einer Ehrung zählen ([HonourOut](#honourout)).

| Wert | Bedeutung |
|---|---|
| `active_years` | aktive Jahre: Statuszeiträume, die für Ehrungen zählen |
| `member_years` | Mitgliedsjahre: alle Statuszeiträume eines Mitglieds |
| `function_years` | Funktionsjahre: die Zeiträume der ausgewählten Funktionen zusammen oder aller Funktionen |
| `supporting_years` | fördernde Jahre: die Statuszeiträume mit der Bedeutung `supporting`, dazu die mit `honorary`, soweit die Person nicht zugleich aktiv war |
| `total_years` | Gesamtmitgliedschaft: aktive und fördernde Jahre zusammen, mit mindestens `min_active_years` aktiven |
| `conditions` | eine von mehreren Voraussetzungen genügt: Mitgliedsjahre, auf Wunsch zusammen mit Amtsjahren in ausgewählten Funktionen (#1441). Neuer Wert |
| `none` | ohne Regel, die Ehrung wird nie fällig und nur von Hand eingetragen |

### HonourState

Stand einer Ehrung einer Person ([PersonHonourOut](#personhonourout)).

| Wert | Bedeutung |
|---|---|
| `planned` | vorgesehen für ein Jahr |
| `awarded` | verliehen an einem Tag |

### QualificationOut

Eine Qualifikation einer Person (#718). Antwort der Routen unter `…/register/people/{person_id}/qualifications`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Eintrags |
| `kind_value_id` | UUID | Eintrag der Werteliste `qualification` des Vereins |
| `name` | Text | Name dieses Eintrags |
| `obtained_on` | Datum? | Tag des Erwerbs, beim Führungszeugnis der Tag der Einsicht; `null` wenn unbekannt |
| `valid_to` | Datum? | letzter Tag der Gültigkeit, `null` wenn sie nie abläuft |
| `state` | [QualificationState](#qualificationstate) | Stand heute |
| `days_left` | Zahl? | Tage bis `valid_to`, negativ wenn vorbei, `null` ohne Ende |
| `remark` | Text? | Bemerkung |
| `has_proof` | Boolean | ob ein Nachweis gespeichert ist |
| `proof_name` | Text? | Dateiname des Nachweises, `null` ohne |
| `created_at` | Zeitpunkt | Zeitpunkt des Anlegens |

### QualificationRowOut

Ein Eintrag der Übersicht des Vereins (`GET …/register/qualifications`): alle Felder von [QualificationOut](#qualificationout) und dazu die Person.

| Feld | Typ | Bedeutung |
|---|---|---|
| `person_id` | UUID | Id der Person |
| `person_name` | Text | Name der Person |
| `member_number` | Text | Mitgliedsnummer |

### QualificationPage

Antwort von `GET /g/{slug}/register/qualifications`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [QualificationRowOut](#qualificationrowout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### QualificationIn

Body von `POST …/register/people/{person_id}/qualifications`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind_value_id` | UUID | Id eines Eintrags der Werteliste `qualification` (`GET …/register/values?kind=qualification`) |
| `obtained_on` | Datum? | Tag des Erwerbs, nicht in der Zukunft (`422`); Pflichtfeld, `null` wenn unbekannt |
| `valid_to` | Datum? | letzter Tag der Gültigkeit, nicht vor `obtained_on` (`422`) |
| `remark` | Text? | Bemerkung, höchstens 255 Zeichen |

### QualificationPatch

Body von `PATCH …/register/people/{person_id}/qualifications/{entry_id}`; ausgelassene Felder bleiben.

| Feld | Typ | Bedeutung |
|---|---|---|
| `obtained_on` | Datum? | Tag des Erwerbs, `null` wenn unbekannt |
| `valid_to` | Datum? | letzter Tag der Gültigkeit, `null` entfernt das Ende |
| `remark` | Text? | Bemerkung |

### TeacherOut

Die Ausbilder-Angaben einer Person (#718). Antwort der Routen unter `…/register/people/{person_id}/teacher`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `exists` | Boolean | `false`, wenn für die Person nichts gespeichert ist |
| `instruments` | Text? | unterrichtete Instrumente, freier Text |
| `students` | Zahl? | Anzahl der Schüler, `null` wenn nicht angegeben |
| `weekly_hours` | Dezimalzahl als Text? | Wochenstunden, `null` wenn nicht angegeben |
| `hourly_rate` | Dezimalzahl als Text? | Stundensatz in Euro; `null`, wenn nicht angegeben oder dem Mitglied `mitglieder.beitraege` fehlt |
| `hourly_rate_visible` | Boolean | ob das Mitglied den Stundensatz sehen und ändern darf |
| `remark` | Text? | Bemerkung |

### TeacherPatch

Body von `PATCH …/register/people/{person_id}/teacher`; ausgelassene Felder bleiben, `null` leert eine Zahl.

| Feld | Typ | Bedeutung |
|---|---|---|
| `instruments` | Text? | unterrichtete Instrumente, höchstens 255 Zeichen |
| `students` | Zahl? | Anzahl der Schüler, 0 bis 10000 |
| `weekly_hours` | Dezimalzahl als Text? | Wochenstunden, höchstens 168, zwei Nachkommastellen |
| `hourly_rate` | Dezimalzahl als Text? | Stundensatz in Euro, höchstens 9999,99, zwei Nachkommastellen; nur mit `mitglieder.beitraege` (`403` ohne) |
| `remark` | Text? | Bemerkung, höchstens 255 Zeichen |

### FeeKindOut

Eine Beitragsart des Vereins (#719). Antwort der Routen unter `…/register/fee-kinds`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Art |
| `name` | Text | Name, im Verein eindeutig |
| `amount` | Dezimalzahl als Text | Euro je Zahlung |
| `rhythm` | [FeeRhythm](#feerhythm) | Rhythmus der Zahlung |
| `due_month` | Zahl | Monat der Fälligkeit (erster Monat des Zyklus), 1 bis 12 |
| `due_day` | Zahl | Tag dieses Monats, 1 bis 28 |
| `suggest_max_age` | Zahl? | vorgeschlagen bis zu diesem Alter, `null` für keinen Vorschlag |
| `suggest_status_id` | UUID? | vorgeschlagen für Personen mit diesem Status |
| `family` | Boolean | eine Person zahlt für mehrere |
| `archived` | Boolean | archivierte Arten lassen sich nicht zuweisen |
| `in_use` | Zahl | Zahl der Beiträge von Personen, die die Art benutzen |
| `books_id` | UUID | Bücher des Rechtsträgers, an den der Beitrag geht, für den Verein selbst die Id des Kontos (#1391) |
| `legal_entity` | Text | Name dieses Rechtsträgers |

### FeeKindIn

Body von `POST …/register/fee-kinds`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Name, 1 bis 100 Zeichen, im Verein eindeutig (`409`) |
| `amount` | Dezimalzahl als Text | Euro, 0 bis 99999,99, zwei Nachkommastellen |
| `rhythm` | [FeeRhythm](#feerhythm) | Standard `yearly` |
| `due_month` | Zahl | Standard 1, 1 bis 12 |
| `due_day` | Zahl | Standard 1, 1 bis 28 |
| `suggest_max_age` | Zahl? | 0 bis 120 |
| `suggest_status_id` | UUID? | Status des Vereins |
| `family` | Boolean | Standard `false` |
| `books_id` | UUID? | Bücher des Rechtsträgers, an den der Beitrag geht, aus `legal_entities` von [FeeSettingsOut](#feesettingsout); ohne Angabe der Verein selbst (#1391) |

### FeeKindPatch

Body von `PATCH …/register/fee-kinds/{fee_kind_id}`; ausgelassene Felder bleiben.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | wie bei [FeeKindIn](#feekindin) |
| `amount` | Dezimalzahl als Text | wie bei [FeeKindIn](#feekindin) |
| `rhythm` | [FeeRhythm](#feerhythm) | Rhythmus |
| `due_month` | Zahl | 1 bis 12 |
| `due_day` | Zahl | 1 bis 28 |
| `suggest_max_age` | Zahl? | 0 bis 120, `null` entfernt den Vorschlag |
| `suggest_status_id` | UUID? | `null` entfernt den Vorschlag |
| `family` | Boolean | Familienart |
| `archived` | Boolean | archiviert die Art oder holt sie zurück |
| `books_id` | UUID | anderer Rechtsträger, `409`, sobald jemand den Beitrag hat oder ein Lauf ihn benutzt hat (#1391) |

### FeeRhythm

Rhythmus einer Beitragsart ([FeeKindOut](#feekindout)).

| Wert | Bedeutung |
|---|---|
| `yearly` | jährlich |
| `half_yearly` | halbjährlich |
| `quarterly` | vierteljährlich |
| `monthly` | monatlich |

### FeeSettingsOut

Einstellungen der Beiträge (#719). Antwort der Routen unter `…/register/fee-settings`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `creditor_id` | Text? | Gläubiger-ID für Lastschriften, `null` ohne |
| `has_iban` | Boolean | ob das Konto des Vereins für die Gutschrift gespeichert ist |
| `iban_hint` | Text? | Land und letzte vier Stellen davon, etwa `DE•• •••• 3000` |
| `account_holder` | Text? | Kontoinhaber, `null` für den Namen des Vereins |
| `honorary_exempt` | Boolean | Ehrenmitglieder zahlen dem Verein keinen Beitrag (#1409) |
| `data_encryption_available` | Boolean | `false`, solange `DATA_ENCRYPTION_KEY` nicht gesetzt ist: IBANs lassen sich weder speichern noch ändern |
| `legal_entities` | Liste von [LegalEntityOut](#legalentityout) | alle Rechtsträger, die Beiträge erheben können (#1391): zuerst der Verein selbst, dessen Angaben auch die Felder darüber sind, dann weitere wie ein Förderverein |

### LegalEntityOut

Womit ein Rechtsträger des Vereins seine Beiträge einzieht (#1391), in [FeeSettingsOut](#feesettingsout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `books_id` | UUID | seine Bücher, für den Verein selbst die Id des Kontos |
| `name` | Text | Name des Rechtsträgers |
| `main` | Boolean | es ist der Verein selbst |
| `creditor_id` | Text? | Gläubiger-ID für Lastschriften, `null` ohne |
| `has_iban` | Boolean | ob das Konto für die Gutschrift gespeichert ist |
| `iban_hint` | Text? | Land und letzte vier Stellen davon |
| `account_holder` | Text? | Kontoinhaber, `null` für den Namen des Rechtsträgers |
| `honorary_exempt` | Boolean | Ehrenmitglieder zahlen ihm keinen Beitrag (#1409) |

### FeeSettingsPatch

Body von `PATCH …/register/fee-settings`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `creditor_id` | Text? | Gläubiger-ID der Form `DE98ZZZ09999999999`, höchstens 40 Zeichen; leer entfernt sie (`422` bei falscher Form) |
| `iban` | Text? | Konto des Vereins, dem die Lastschriften gutgeschrieben werden, wird verschlüsselt gespeichert; `null` entfernt es (`409` ohne `DATA_ENCRYPTION_KEY`, `403` für einen KI-Assistenten) |
| `account_holder` | Text? | Kontoinhaber, leer für den Namen des Vereins |
| `honorary_exempt` | Boolean | Ehrenmitglieder zahlen dem Rechtsträger keinen Beitrag, egal welcher Art; es zählt der Status am Tag der Fälligkeit, schon berechnete Beiträge bleiben (#1409) |
| `books_id` | UUID? | Bücher des Rechtsträgers, dessen Angaben sich ändern; ohne Angabe der Verein selbst (#1391) |

### JoiningFormOut

Die Beitrittserklärung eines Rechtsträgers (#1429). Antwort der Routen unter `…/register/joining-forms`. Die Texte enthalten ihre Platzhalter `{verein}` und `{beitrag}`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `books_id` | UUID | Bücher des Rechtsträgers, für den Verein selbst die Id des Kontos |
| `legal_entity` | Text | Name des Rechtsträgers |
| `main` | Boolean | es ist der Verein selbst |
| `mandate` | Boolean | die zweite Seite mit dem SEPA-Mandat gehört dazu |
| `intro` | Text? | über den Feldern zum Ausfüllen, `null` ohne |
| `note` | Text? | unter der Unterschrift, `null` ohne |
| `privacy` | Text? | was mit den Angaben geschieht, `null` ohne |
| `link` | Text? | Adresse hinter dem QR-Code neben `privacy`, `null` ohne |
| `fee` | Text? | auf der Seite mit dem Mandat; `{beitrag}` steht für die Beitragsarten des Rechtsträgers, `null` ohne |
| `mandate_note` | Text? | unter dem Mandat, `null` ohne |
| `address` | Text? | Anschrift des Rechtsträgers als Zahlungsempfänger, `null` ohne |
| `footer` | Text? | unten auf jeder Seite, eine Leerzeile beginnt die nächste von drei Spalten, `null` ohne |
| `as_of` | Text? | Stand des Formulars, etwa „Januar 2027“, `null` ohne |
| `own` | Liste von Text | Namen der Felder, die von der Vorgabe abweichen |

### JoiningFormPatch

Body von `PATCH …/register/joining-forms/{books_id}`. Ausgelassene Felder bleiben, `null` oder ein leerer Text lässt den Abschnitt weg.

| Feld | Typ | Bedeutung |
|---|---|---|
| `mandate` | Boolean | die zweite Seite mit dem SEPA-Mandat gehört dazu |
| `intro` | Text? | über den Feldern zum Ausfüllen, höchstens 1000 Zeichen |
| `note` | Text? | unter der Unterschrift, höchstens 1000 Zeichen |
| `privacy` | Text? | was mit den Angaben geschieht, höchstens 4000 Zeichen |
| `link` | Text? | Adresse hinter dem QR-Code neben `privacy`, höchstens 500 Zeichen |
| `fee` | Text? | auf der Seite mit dem Mandat; `{beitrag}` steht für die Beitragsarten des Rechtsträgers, höchstens 1000 Zeichen |
| `mandate_note` | Text? | unter dem Mandat, höchstens 1000 Zeichen |
| `address` | Text? | Anschrift des Rechtsträgers als Zahlungsempfänger, höchstens 300 Zeichen |
| `footer` | Text? | unten auf jeder Seite, eine Leerzeile beginnt die nächste von drei Spalten, höchstens 1000 Zeichen |
| `as_of` | Text? | Stand des Formulars, etwa „Januar 2027“, höchstens 40 Zeichen |
| `use_built_in` | Liste von [FormField](#formfield) | Felder, die ihre Vorgabe zurückbekommen, auch wenn sie im selben Body stehen |

### FormField

Ein Feld der Beitrittserklärung, für `use_built_in`.

| Wert | Bedeutung |
|---|---|
| `intro` | über den Feldern zum Ausfüllen |
| `note` | unter der Unterschrift |
| `privacy` | was mit den Angaben geschieht |
| `link` | Adresse hinter dem QR-Code neben `privacy` |
| `fee` | auf der Seite mit dem Mandat; `{beitrag}` steht für die Beitragsarten des Rechtsträgers |
| `mandate_note` | unter dem Mandat |
| `address` | Anschrift des Rechtsträgers als Zahlungsempfänger |
| `footer` | unten auf jeder Seite, eine Leerzeile beginnt die nächste von drei Spalten |
| `as_of` | Stand des Formulars, etwa „Januar 2027“ |
| `mandate` | die zweite Seite mit dem SEPA-Mandat |

### PersonFeeOut

Ein Beitrag einer Person (#719). Antwort der Routen unter `…/register/people/{person_id}/fees`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Beitrags |
| `fee_kind_id` | UUID | Id der Beitragsart |
| `fee_kind_name` | Text | Name der Art |
| `valid_from` | Datum | erster Tag |
| `valid_to` | Datum? | letzter Tag, `null` ohne Ende |
| `amount` | Dezimalzahl als Text | Euro je Zahlung: 0 bei Befreiung und für beitragsfreie Ehrenmitglieder, sonst `own_amount` oder der Betrag der Art |
| `own_amount` | Dezimalzahl als Text? | eigener Betrag dieser Zuweisung, `null` für den der Art |
| `exempt` | Boolean | befreit |
| `honorary_exempt` | Boolean | heute beitragsfrei, weil Ehrenmitglieder dem Rechtsträger keinen Beitrag zahlen (`honorary_exempt` in [FeeSettingsOut](#feesettingsout)) |
| `payer_person_id` | UUID? | wer bei einer Familienart zahlt |
| `payer_name` | Text? | Name des Zahlungspflichtigen, `null` ohne |
| `remark` | Text? | Bemerkung |

### PersonFeeIn

Body von `POST …/register/people/{person_id}/fees`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `fee_kind_id` | UUID | Beitragsart des Vereins, nicht archiviert (`409`) |
| `valid_from` | Datum | erster Tag |
| `valid_to` | Datum? | letzter Tag, nicht vor `valid_from` (`422`) |
| `amount` | Dezimalzahl als Text? | eigener Betrag, 0 bis 99999,99; `null` nimmt den der Art |
| `exempt` | Boolean | Standard `false` |
| `payer_person_id` | UUID? | andere Person des Vereins, die zahlt (`422` für die Person selbst) |
| `remark` | Text? | Bemerkung, höchstens 255 Zeichen |

### PersonFeePatch

Body von `PATCH …/register/people/{person_id}/fees/{fee_id}`; ausgelassene Felder bleiben.

| Feld | Typ | Bedeutung |
|---|---|---|
| `fee_kind_id` | UUID | andere Art |
| `valid_from` | Datum | erster Tag |
| `valid_to` | Datum? | `null` entfernt das Ende |
| `amount` | Dezimalzahl als Text | `null` nimmt den Betrag der Art |
| `exempt` | Boolean | befreit |
| `payer_person_id` | UUID? | `null` entfernt den Zahlungspflichtigen |
| `remark` | Text? | Bemerkung, höchstens 255 Zeichen |

### BankOut

Die Bankdaten einer Person (#719), die IBAN nur maskiert. Antwort der Routen unter `…/register/people/{person_id}/bank`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `exists` | Boolean | `false`, wenn für die Person nichts gespeichert ist |
| `data_encryption_available` | Boolean | `false`, solange `DATA_ENCRYPTION_KEY` nicht gesetzt ist |
| `payment_method` | [PaymentMethod](#paymentmethod) | Zahlungsart, ohne Daten `transfer` |
| `has_iban` | Boolean | ob eine IBAN gespeichert ist |
| `iban_hint` | Text? | Land und letzte vier Stellen, etwa `DE•• •••• 3000`, `null` ohne IBAN |
| `bic` | Text? | BIC, `null` ohne |
| `holder_name` | Text? | Name des Kontoinhabers |
| `holder_person_id` | UUID? | Person als Kontoinhaber |
| `mandate_reference` | Text? | Mandatsreferenz |
| `mandate_date` | Datum? | Tag der Unterschrift |
| `mandate_first_used` | Datum? | erste Benutzung |
| `mandate_last_used` | Datum? | letzte Benutzung |
| `mandate_state` | [MandateState](#mandatestate) | Stand des Mandats |
| `mandates` | Liste von [MandateOut](#mandateout) | die Mandate für weitere Rechtsträger, je einer ein Eintrag, auch ohne Mandat; leer, wenn es keinen weiteren gibt (#1391). Die Felder darüber sind das Mandat für den Verein selbst |

### MandateOut

Das SEPA-Mandat einer Person für einen weiteren Rechtsträger (#1391), in [BankOut](#bankout). Es gilt für das Konto der Person.

| Feld | Typ | Bedeutung |
|---|---|---|
| `books_id` | UUID | Bücher des Rechtsträgers |
| `legal_entity` | Text | Name des Rechtsträgers |
| `mandate_reference` | Text? | Mandatsreferenz |
| `mandate_date` | Datum? | Tag der Unterschrift |
| `mandate_first_used` | Datum? | erste Benutzung |
| `mandate_last_used` | Datum? | letzte Benutzung |
| `mandate_state` | [MandateState](#mandatestate) | Stand des Mandats, `none` ohne |

### MandateFieldsPatch

Body von `PATCH …/register/people/{person_id}/bank/mandates/{books_id}` (#1391); ausgelassene Felder bleiben.

| Feld | Typ | Bedeutung |
|---|---|---|
| `mandate_reference` | Text? | höchstens 35 Zeichen, je Rechtsträger eindeutig (`409`); leer: aus der Mitgliedsnummer, sobald ein Mandatstag gesetzt ist |
| `mandate_date` | Datum? | Tag der Unterschrift |
| `mandate_first_used` | Datum? | erste Benutzung |
| `mandate_last_used` | Datum? | letzte Benutzung |

### BankPatch

Body von `PATCH …/register/people/{person_id}/bank`; ausgelassene Felder bleiben.

| Feld | Typ | Bedeutung |
|---|---|---|
| `payment_method` | [PaymentMethod](#paymentmethod) | Zahlungsart |
| `iban` | Text? | neue IBAN, wird geprüft und verschlüsselt gespeichert; `null` entfernt sie (`409` ohne `DATA_ENCRYPTION_KEY`, `422` bei ungültiger IBAN) |
| `bic` | Text? | BIC, höchstens 20 Zeichen |
| `holder_name` | Text? | Kontoinhaber, höchstens 100 Zeichen |
| `holder_person_id` | UUID? | `null` entfernt ihn |
| `mandate_reference` | Text? | höchstens 35 Zeichen, im Verein eindeutig (`409`); leer: aus der Mitgliedsnummer, sobald ein Mandatstag gesetzt ist |
| `mandate_date` | Datum? | Tag der Unterschrift |
| `mandate_first_used` | Datum? | erste Benutzung |
| `mandate_last_used` | Datum? | letzte Benutzung |

### PaymentMethod

Zahlungsart einer Person ([BankOut](#bankout)).

| Wert | Bedeutung |
|---|---|
| `direct_debit` | Lastschrift |
| `transfer` | Überweisung |
| `cash` | bar |

### MandateState

Stand des Lastschriftmandats ([BankOut](#bankout), [OwnBankOut](#ownbankout)).

| Wert | Bedeutung |
|---|---|
| `none` | kein Mandat |
| `active` | Mandat vorhanden und benutzbar |
| `expired` | 36 Monate nicht benutzt, ein neues Mandat ist nötig |
| `iban_changed` | die IBAN ist eine andere als die, für die das Mandat eingetragen wurde: Es gilt erst wieder mit neuer Referenz oder neuem Tag der Unterschrift |

### QualificationState

Stand einer Qualifikation ([QualificationOut](#qualificationout)).

| Wert | Bedeutung |
|---|---|
| `valid` | gilt, das Ende liegt weiter als 60 Tage weg oder fehlt |
| `expiring` | läuft bald ab: das Ende liegt in den nächsten 60 Tagen |
| `expired` | abgelaufen: das Ende liegt vor heute |
| `superseded` | erneuert: ein späterer Eintrag derselben Qualifikation ersetzt ihn |

### RegisterSyncOut

Antwort von `GET /g/{slug}/register/sync` (#726).

| Feld | Typ | Bedeutung |
|---|---|---|
| `cursor` | Text | Undurchsichtiger Cursor für den nächsten Aufruf als `since`. Die App speichert ihn erst, wenn sie die Seite übernommen hat |
| `has_more` | Bool | Es folgt sofort eine weitere Seite |
| `full` | Bool | Die Seite gehört zu einem vollständigen Abgleich (der Aufruf hatte keinen Cursor). Nach dessen letzter Seite (`has_more` falsch) löscht die App alle Personen, die der Vollabgleich nicht genannt hat |
| `people` | Liste von [RegisterPersonOut](#registerpersonout) | Neue oder geänderte Personen als ganzes Stammblatt, ohne `memo` und `access_link` (beide `null`). Felder mit Sichtbarkeit `bearbeiten` und Fotos nicht freigegebener Personen nur mit `mitglieder.bearbeiten`. Tagesabhängige Werte (`age`, `minor`, `main_status`, `current`, `active_years`) gelten für den Tag der Antwort |
| `deleted` | Liste von [DeletedOut](#deletedout) | Gelöschte Personen; die App entfernt sie samt allem, was sie lokal dazu hält |

### UpcomingOut

Antwort von `GET …/register/upcoming` (#727). Ein Teil, den das Mitglied nicht sehen darf, ist leer bzw. `0`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `occasions` | Liste von [OccasionOut](#occasionout) | Geburtstage (nur mit der Einwilligung „Geburtstag“) und Jubiläen der nächsten 14 Tage, nach Tag |
| `honours_due` | Zahl | Personen, die dieses Jahr eine Ehrung erreichen und noch nicht vorgesehen sind |
| `qualifications` | Liste von [QualificationRowOut](#qualificationrowout) | Nachweise, die bald enden, der früheste zuerst, höchstens 8 |
| `mandates` | Liste von [MandateDueOut](#mandatedueout) | Mandate, die bald ablaufen; nur mit `mitglieder.beitraege`, sonst leer |
| `open_changes` | Zahl | offene Hinweise „Geänderte Daten“; nur mit `mitglieder.bearbeiten`, sonst `0` |
| `erasures_due` | Zahl | Personen, deren Aufbewahrungsfrist vorbei ist; nur mit `mitglieder.einrichten`, sonst `0` |

### OccasionOut

Ein Geburtstag oder Jubiläum in [UpcomingOut](#upcomingout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `person_id` | UUID | Id der Person |
| `name` | Text | Name der Person |
| `day` | Datum | Tag des Anlasses |
| `years` | Zahl | erreichtes Alter (Geburtstag) oder volle Mitgliedsjahre (Jubiläum, ohne Unterbrechungen) |
| `kind` | Text | `birthday` oder `anniversary` |

### MandateDueOut

Ein Lastschriftmandat, das bald abläuft, in [UpcomingOut](#upcomingout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `person_id` | UUID | Id der Person |
| `name` | Text | Name der Person |
| `expires_on` | Datum | Tag, an dem das Mandat abläuft |
| `legal_entity` | Text? | wem es erteilt ist, wenn das nicht der Verein selbst ist, sonst `null` (#1391) |

### ErasureCheckOut

Antwort von `GET …/register/people/{person_id}/erasure` (#1152).

| Feld | Typ | Bedeutung |
|---|---|---|
| `blocked` | Wahrheitswert | ob erst etwas zu erledigen ist, das Löschen antwortet sonst mit `409` |
| `findings` | Liste von [ErasureFindingOut](#erasurefindingout) | Daten der Person in anderen Modulen, leer ohne Fund |

### ErasureFindingOut

Eine Art von Daten, die ein anderes Modul über die Person gespeichert hat, in [ErasureCheckOut](#erasurecheckout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `module` | Text | Schlüssel des Moduls, z. B. `inventar` |
| `module_name` | Text | Name des Moduls |
| `key` | Text | Art der Daten: `loans_open`, `loans_returned`, `loans_unlinked` (Ausleihen, bei denen nur der Name gleich ist), `part_requests` (Notenanfragen), `part_requests_unlinked` (Notenanfragen, bei denen nur der Name gleich ist), `helpers` (Helferkarten) oder `birthdays` (beim Ausschuss) |
| `label` | Text | Anzahl und Art als Text, „2 offene Ausleihen“ |
| `count` | Zahl | Anzahl in allen Gruppen des Vereins |
| `effect` | Text | was damit geschieht oder was vorher zu tun ist |
| `blocks` | Wahrheitswert | ob das Löschen nicht geht, solange es sie gibt |
| `stays` | Wahrheitswert | nur ein Hinweis: Eine Verbindung zur Person gibt es nicht, die Einträge werden nicht geändert |
| `removable` | Wahrheitswert | ob `remove` mit diesem `key` sie ganz löscht, statt sie zu leeren |
| `details` | Liste von Text | die Einträge der Gruppe aus dem Pfad, höchstens zehn; leer ohne das Recht, sie in ihrem Modul zu sehen |

### PrivacyOut

Antwort von `GET …/register/privacy` (#724).

| Feld | Typ | Bedeutung |
|---|---|---|
| `retention` | [RetentionOut](#retentionout) | Aufbewahrungsfristen des Vereins |
| `due` | Liste von [DuePersonOut](#duepersonout) | Personen, deren Frist vorbei ist (Löschung fällig) |
| `left_on_unknown` | Liste von [UndatedLeaverOut](#undatedleaverout) | Personen, deren Tag des Austritts oder (mit Frist nach dem Tod) des Todes unbekannt ist, nach Namen (#1256) |

### RetentionIn

Body von `PUT …/register/privacy` (#960). Alle drei Werte werden ersetzt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `left_months` | Zahl | Monate nach dem Austritt, 1 bis 240 |
| `deceased_months` | Zahl? | Monate nach dem Tod, 1 bis 600, `null` oder weggelassen für nie |
| `keep_chronicle` | Wahrheitswert | ob Name, Nummer, Ehrungen und Zeiträume nach einer Löschung bleiben, Standard `true` |

### RetentionOut

Aufbewahrungsfristen in [PrivacyOut](#privacyout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `left_months` | Zahl | Monate nach dem Austritt, bis die Daten gelöscht werden dürfen |
| `deceased_months` | Zahl? | Monate nach dem Tod, bis die Daten gelöscht werden dürfen, `null` für nie |
| `keep_chronicle` | Wahrheitswert | ob Name, Nummer, Ehrungen und Zeiträume nach einer Löschung bleiben |

### DuePersonOut

Eine Person, deren Aufbewahrungsfrist vorbei ist, in [PrivacyOut](#privacyout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `person_id` | UUID | Id der Person |
| `name` | Text | Name der Person |
| `member_number` | Text | Mitgliedsnummer |
| `status` | Text | Name des Austrittsstatus |
| `left_on` | Datum | erster Tag dieses Status |
| `due_on` | Datum | Tag, an dem die Frist endete |

### FeeRunOut

Ein Beitragslauf (#720). Antwort der Routen unter `…/register/fee-runs`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Laufs |
| `title` | Text | Name in der Liste |
| `starts_on` | Datum | erste Fälligkeit, die er berechnet |
| `ends_on` | Datum | letzte Fälligkeit, die er berechnet |
| `collect_on` | Datum | Tag, an dem die Bank einzieht |
| `fee_kind_ids` | Liste von UUID | Beitragsarten |
| `status` | [FeeRunStatus](#feerunstatus) | Stand |
| `reference` | Text? | Kennung der Datei, steht auch auf dem Kontoauszug, `null` im Entwurf |
| `charge_count` | Zahl? | Zahl der Forderungen, `null` im Entwurf |
| `charge_total` | Dezimalzahl als Text? | Summe der Forderungen in Euro |
| `debit_count` | Zahl? | Zahl der Lastschriften, `null` im Entwurf |
| `debit_total` | Dezimalzahl als Text? | Summe der Lastschriften in Euro |
| `has_file` | Boolean | ob `…/file` eine Datei für die Bank hat |
| `created_at` | Zeit | angelegt |
| `closed_at` | Zeit? | abgeschlossen |
| `cancelled_at` | Zeit? | zurückgenommen |
| `books_id` | UUID | Bücher des Rechtsträgers, für den er einzieht, für den Verein selbst die Id des Kontos (#1391) |
| `legal_entity` | Text | Name dieses Rechtsträgers |

### FeeRunsOut

Antwort von `GET …/register/fee-runs`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [FeeRunOut](#feerunout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### FeeRunStatus

Stand eines Beitragslaufs ([FeeRunOut](#feerunout)).

| Wert | Bedeutung |
|---|---|
| `draft` | Entwurf, noch nichts berechnet |
| `closed` | abgeschlossen, nicht mehr zu ändern |
| `cancelled` | zurückgenommen, die Bank hat ihn nicht ausgeführt |

### FeeRunIn

Body von `POST …/register/fee-runs`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `title` | Text | Name, 1 bis 100 Zeichen |
| `starts_on` | Datum? | erste Fälligkeit, ohne Angabe der 1. Januar des Jahres von `ends_on` |
| `ends_on` | Datum | letzte Fälligkeit |
| `collect_on` | Datum | Bankarbeitstag, mindestens zwei Bankarbeitstage voraus und nicht vor `ends_on` |
| `fee_kind_ids` | Liste von UUID | mindestens eine Beitragsart, alle an denselben Rechtsträger (#1391) |

### FeeRunPatch

Body von `PATCH …/register/fee-runs/{fee_run_id}`; ausgelassene Felder bleiben.

| Feld | Typ | Bedeutung |
|---|---|---|
| `title` | Text | wie in [FeeRunIn](#feerunin) |
| `starts_on` | Datum | erste Fälligkeit |
| `ends_on` | Datum | letzte Fälligkeit |
| `collect_on` | Datum | Tag des Einzugs |
| `fee_kind_ids` | Liste von UUID | alle Beitragsarten des Laufs, alle an denselben Rechtsträger (#1391) |

### FeeRunPreviewOut

Was ein Entwurf jetzt berechnen und einziehen würde. Antwort von `GET …/fee-runs/{fee_run_id}/preview`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `fingerprint` | Text | wird mit `…/close` zurückgeschickt |
| `earliest_collect_on` | Datum | erster Tag, an dem die Bank einziehen könnte |
| `blockers` | Liste von [Blocker](#blocker) | was dem Abschließen im Weg steht, leer, wenn nichts |
| `warnings` | Liste von [Caution](#caution) | was `…/close` bestätigt haben will, leer, wenn nichts |
| `debits` | [FeeTotalsOut](#feetotalsout) | was per Lastschrift eingezogen wird |
| `others` | [FeeTotalsOut](#feetotalsout) | was offen bleibt, bis es anders bezahlt wird |
| `positions` | Liste von [FeePositionOut](#feepositionout) | je Zahler eine, nach Namen |
| `skipped` | Liste von [SkippedFeeOut](#skippedfeeout) | zugewiesene Beiträge, die der Lauf auslässt |

### Blocker

Warum sich ein Lauf nicht abschließen lässt ([FeeRunPreviewOut](#feerunpreviewout)).

| Wert | Bedeutung |
|---|---|
| `empty` | im Zeitraum ist nichts offen |
| `no_creditor_id` | die Gläubiger-ID des Vereins fehlt |
| `no_bank_account` | das Konto des Vereins für die Gutschrift fehlt |
| `data_locked` | `DATA_ENCRYPTION_KEY` fehlt oder passt nicht |
| `collect_too_soon` | der Einzugstag ist zu nah, `earliest_collect_on` nennt den ersten möglichen |
| `collect_too_late` | der Einzugstag liegt mehr als 90 Tage voraus |
| `no_bank_day` | Wochenende oder Bankfeiertag |

### Caution

Was vor dem Abschließen zu bestätigen ist ([FeeRunPreviewOut](#feerunpreviewout)).

| Wert | Bedeutung |
|---|---|
| `creditor_id_changed` | die Gläubiger-ID des Vereins ist eine andere als beim letzten Einzug mit einem dieser Mandate, bestätigt wird mit `confirm_creditor_id` |

### FeeTotalsOut

Zahl und Summe von Positionen ([FeeRunPreviewOut](#feerunpreviewout)).

| Feld | Typ | Bedeutung |
|---|---|---|
| `count` | Zahl | Zahl |
| `amount` | Dezimalzahl als Text | Summe in Euro |

### FeePositionOut

Was ein Zahler in einem Lauf schuldet ([FeeRunPreviewOut](#feerunpreviewout)).

| Feld | Typ | Bedeutung |
|---|---|---|
| `payer_person_id` | UUID | wer zahlt |
| `payer_name` | Text | Name |
| `payer_number` | Text | Mitgliedsnummer |
| `amount` | Dezimalzahl als Text | Summe in Euro |
| `method` | [PaymentMethod](#paymentmethod) | Zahlungsart |
| `debited` | Boolean | ob der Lauf sie per Lastschrift einzieht |
| `sequence` | [DebitSequence](#debitsequence)? | Erst- oder Folgelastschrift, `null` ohne Lastschrift |
| `excluded` | Boolean | von Hand ausgenommen |
| `problems` | Liste von [Problem](#problem) | warum nichts eingezogen wird, die Forderungen bleiben offen |
| `items` | Liste von [FeeItemOut](#feeitemout) | die einzelnen Forderungen |

### DebitSequence

Art einer Lastschrift ([FeeDebitOut](#feedebitout)).

| Wert | Bedeutung |
|---|---|
| `first` | erste Lastschrift eines Mandats (`FRST`) |
| `recurring` | Folgelastschrift (`RCUR`) |

### Problem

Warum bei einem Zahler nichts eingezogen wird ([FeePositionOut](#feepositionout)).

| Wert | Bedeutung |
|---|---|
| `no_iban` | die IBAN fehlt |
| `iban_abroad` | das Konto liegt außerhalb des Europäischen Wirtschaftsraums, dafür verlangt die Bank weitere Angaben |
| `no_mandate` | das Mandat fehlt |
| `mandate_expired` | das Mandat wurde 36 Monate nicht benutzt |
| `iban_changed` | die IBAN hat sich seit dem Mandat geändert, das Mandat ist zu erneuern |
| `payer_deceased` | der Zahler ist verstorben |
| `no_direct_debit` | eine offene Forderung soll eingezogen werden, der Zahler zahlt aber nicht mehr per Lastschrift |

### FeeItemOut

Eine Forderung einer Position ([FeePositionOut](#feepositionout)).

| Feld | Typ | Bedeutung |
|---|---|---|
| `person_id` | UUID? | für wen der Beitrag ist |
| `person_name` | Text | Name |
| `title` | Text | Name der Beitragsart oder wofür |
| `fee_kind_id` | UUID? | Beitragsart, `null` bei der Gebühr einer Rücklastschrift |
| `starts_on` | Datum? | Beginn des Zeitraums |
| `ends_on` | Datum? | Ende des Zeitraums |
| `due_on` | Datum | fällig |
| `amount` | Dezimalzahl als Text | Euro |
| `fee_charge_id` | UUID? | offene Forderung eines früheren Laufs, `null` für eine neue |
| `other_kind` | Text? | andere Beitragsart, die für denselben Zeitraum schon berechnet und nicht mehr zugewiesen ist: bitte prüfen |

### SkippedFeeOut

Ein zugewiesener Beitrag, den der Lauf nicht berechnet ([FeeRunPreviewOut](#feerunpreviewout)).

| Feld | Typ | Bedeutung |
|---|---|---|
| `person_id` | UUID | Person |
| `person_name` | Text | Name |
| `title` | Text | Beitragsart |
| `due_on` | Datum | fällig |
| `reason` | [Skipped](#skipped) | Grund |
| `payer_name` | Text | wer zahlen würde |
| `charged_to` | Text? | bei `other_family`: wer für einen Teil der zusammenhängenden Familien schon zahlt |

### Skipped

Warum ein Beitrag ausgelassen wird ([SkippedFeeOut](#skippedfeeout)).

| Wert | Bedeutung |
|---|---|
| `left` | die Person war am Tag der Fälligkeit ausgetreten oder verstorben, der Beitrag läuft aber noch: bitte beenden |
| `other_family` | für jemanden aus der Familie oder einer Familie, mit der sie zusammenhängt (A zahlt für B, B für C), ist der Zeitraum schon mit einem anderen Zahler berechnet, in einem früheren oder in diesem Lauf: bitte für alle dieselbe Person als Zahler eintragen |

### FeeRunCloseIn

Body von `POST …/fee-runs/{fee_run_id}/close`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `fingerprint` | Text | `fingerprint` der Vorschau, die gezeigt wurde |
| `confirm_creditor_id` | Boolean | die Mandate gelten auch für die geänderte Gläubiger-ID, Standard `false`, nötig bei `creditor_id_changed` in `warnings` |

### FeeRunCancelIn

Body von `POST …/fee-runs/{fee_run_id}/cancel`, darf fehlen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `confirm_not_collected` | Boolean | die Bank hat nichts eingezogen, Standard `false`, nötig ab dem Tag des Einzugs |

### FeeDebitOut

Eine Lastschrift eines abgeschlossenen Laufs. Antwort der Routen unter `…/fee-runs/{fee_run_id}/debits`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Lastschrift |
| `payer_person_id` | UUID? | Zahler, `null`, sobald die Person gelöscht ist |
| `payer_name` | Text | Name beim Abschließen |
| `payer_number` | Text | Mitgliedsnummer beim Abschließen |
| `amount` | Dezimalzahl als Text | Euro |
| `sequence` | [DebitSequence](#debitsequence) | Erst- oder Folgelastschrift |
| `mandate_reference` | Text | Mandatsreferenz |
| `end_to_end_id` | Text | Referenz der Lastschrift auf dem Kontoauszug |
| `purpose` | Text | Verwendungszweck |
| `returned_on` | Datum? | Tag der Rücklastschrift, `null` ohne |
| `return_reason` | Text? | Grund laut Bank |
| `return_fee` | Dezimalzahl als Text? | Gebühr der Bank in Euro |

### FeeDebitReturnIn

Body von `POST …/debits/{fee_debit_id}/return`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `returned_on` | Datum | Tag der Rücklastschrift |
| `reason` | Text | Grund, höchstens 200 Zeichen, Standard leer |
| `fee` | Dezimalzahl als Text? | was die Bank dem Verein berechnet hat |
| `charge_fee` | Boolean | ob der Zahler die Gebühr schuldet, Standard `false` |
| `collect_again` | Boolean | ob der nächste Lauf es noch einmal versucht, Standard `false` |
| `confirm_refused` | Boolean | die Bank hat die Lastschrift abgelehnt und führt sie nicht mehr aus, Standard `false`, nötig vor dem Tag des Einzugs |

### FeeChargeOut

Was jemand schuldet, bezahlt hat oder nicht mehr zahlen muss. Antwort der Routen unter `…/register/fee-charges`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Forderung |
| `fee_run_id` | UUID? | Lauf, der sie berechnet hat |
| `payer_person_id` | UUID? | Zahler, `null`, sobald die Person gelöscht ist |
| `payer_name` | Text | Name des Zahlers |
| `payer_number` | Text | Mitgliedsnummer des Zahlers |
| `person_id` | UUID? | für wen der Beitrag ist |
| `person_name` | Text | Name dieser Person |
| `title` | Text | Name der Beitragsart beim Berechnen |
| `fee_kind_id` | UUID? | Beitragsart, `null` bei der Gebühr einer Rücklastschrift |
| `starts_on` | Datum? | Beginn des Zeitraums |
| `ends_on` | Datum? | Ende des Zeitraums |
| `due_on` | Datum | fällig |
| `amount` | Dezimalzahl als Text | Euro |
| `status` | [FeeChargeStatus](#feechargestatus) | offen, bezahlt oder erlassen |
| `to_collect` | Boolean | ob der nächste Lauf sie per Lastschrift einzieht |
| `paid_on` | Datum? | bezahlt am |
| `paid_via` | [PaymentMethod](#paymentmethod)? | wie sie bezahlt wurde |
| `waived_on` | Datum? | erlassen am, nur bei `waived` |
| `waive_reason` | Text? | Grund des Erlasses, `null` ohne Erlass und wenn die Person gelöscht ist oder ihre Daten gelöscht sind |
| `books_id` | UUID | Bücher des Rechtsträgers, dem das Geld zusteht, für den Verein selbst die Id des Kontos (#1391) |
| `legal_entity` | Text | Name dieses Rechtsträgers |

### FeeChargeStatus

Stand einer Forderung ([FeeChargeOut](#feechargeout)).

| Wert | Bedeutung |
|---|---|
| `open` | offen |
| `paid` | bezahlt oder eingezogen |
| `waived` | erlassen, der Verein verzichtet auf das Geld |

### FeeChargesOut

Antwort von `GET …/register/fee-charges`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [FeeChargeOut](#feechargeout) | die Einträge der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |
| `amount` | Dezimalzahl als Text | Summe aller Treffer in Euro |

### FeeChargePatch

Body von `PATCH …/fee-charges/{fee_charge_id}`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `to_collect` | Boolean | ob der nächste Lauf sie einzieht |

### FeePaymentIn

Body von `POST …/fee-charges/payments`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `fee_charge_ids` | Liste von UUID | offene Forderungen, höchstens 200 |
| `paid_on` | Datum? | Tag des Eingangs, nötig ohne `bank_transaction_id` |
| `method` | [PaymentMethod](#paymentmethod) | `transfer` (Standard) oder `cash` |
| `bank_transaction_id` | UUID? | Umsatz des Kontoauszugs über genau denselben Betrag |

### FeeWaiverIn

Body von `POST …/fee-charges/{fee_charge_id}/waiver`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `reason` | Text | warum der Verein verzichtet, Pflicht, höchstens 200 Zeichen |

### FeeMatchOut

Ein Geldeingang, der zu Forderungen passt. Antwort von `GET …/fee-charges/bank-matches`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `bank_transaction_id` | UUID | Umsatz |
| `booked_on` | Datum | gebucht am |
| `amount` | Dezimalzahl als Text | Euro |
| `counterparty` | Text | wer gezahlt hat |
| `purpose` | Text | Verwendungszweck |
| `charges` | Liste von [FeeChargeOut](#feechargeout) | die passenden Forderungen, zusammen genau dieser Betrag |

### FeeAccountYearOut

Ein Jahr des Beitragskontos einer Person. Antwort von `GET …/people/{person_id}/fee-account`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `year` | Zahl | Kalenderjahr der Fälligkeit |
| `paid` | Dezimalzahl als Text | bezahlt in Euro |
| `open` | Dezimalzahl als Text | offen in Euro |
| `waived` | Dezimalzahl als Text | erlassen in Euro |
| `charges` | Liste von [FeeChargeOut](#feechargeout) | die Forderungen, auch was andere für die Person zahlen (nicht in den Summen) |

### UndatedLeaverOut

Eine ausgetretene oder verstorbene Person, deren Tag niemand kennt, in [PrivacyOut](#privacyout) (#1256). Für sie läuft keine Frist, bis der Tag am Status eingetragen ist.

| Feld | Typ | Bedeutung |
|---|---|---|
| `person_id` | UUID | Id der Person |
| `name` | Text | Name der Person |
| `member_number` | Text | Mitgliedsnummer |
| `status` | Text | Name des Austrittsstatus |

### BankLogOut

Antwort von `GET …/register/bank-log` (#928): eine Seite des Protokolls, neueste zuerst. Kein Eintrag enthält einen Bankwert.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [BankAccessOut](#bankaccessout) | Einträge dieser Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### BankAccessOut

Ein Zugriff auf Bankdaten in [BankLogOut](#banklogout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Eintrags |
| `person_id` | UUID? | Id der Person, `null` nach deren Löschung |
| `member_number` | Text | Mitgliedsnummer der Person |
| `user_id` | UUID? | Id des Benutzers, `null` nach dessen Löschung |
| `user_name` | Text | Name des Benutzers |
| `action` | Text | `view` (angesehen), `change` (geändert), `delete` (gelöscht), `information` (Auskunft) oder `collect` (Datei eines Beitragslaufs mit der IBAN, #720) |
| `at` | Zeitpunkt | wann |

### LineupOut

Antwort von `GET …/register/lineup`: die Besetzung des Vereins an einem Tag.

| Feld | Typ | Bedeutung |
|---|---|---|
| `on` | Datum | Tag, für den die Zahlen gelten |
| `total` | Zahl | Summe von `total` über alle Instrumente |
| `rows` | Liste von [LineupRowOut](#lineuprowout) | eine Zeile je Instrument |

### LineupRowOut

Die Personen eines Instruments in [LineupOut](#lineupout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `instrument_id` | UUID | Id des Instruments (Eintrag der Werteliste) |
| `instrument_name` | Text | Name des Instruments |
| `total` | Zahl | Personen mit laufendem Eintrag für das Instrument |
| `main` | Zahl | davon Personen, für die es der niedrigste Rang ist |
| `without_login` | Zahl | davon Personen ohne verknüpftes Konto |

### RegisterListOut

Antwort von `GET …/register/lists/{list_kind}` (#727): eine Liste als Tabelle aus Text, ohne Bankdaten und Notiz.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | Text | `address`, `phone`, `birthdays`, `round_birthdays`, `anniversaries`, `areas` oder `report` |
| `title` | Text | Überschrift der Liste |
| `columns` | Liste von Text | Spaltenüberschriften |
| `rows` | Liste von Listen von Text | eine Liste von Text je Zeile, so lang wie `columns` |
| `note` | Text? | was die Liste auslässt (etwa fehlende Einwilligungen oder Kürzung), `null` ohne |
| `starts_on` | Datum? | erster Tag des Zeitraums, nur bei `birthdays`, `round_birthdays` und `anniversaries`, sonst `null` |
| `ends_on` | Datum? | letzter Tag des Zeitraums |
| `on` | Datum? | Stichtag der Filter |

### OwnListOut

Eine Liste, die der Verein selbst zusammengestellt hat (#1439), ohne Personen. Antwort der Routen unter `…/register/own-lists`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Liste |
| `name` | Text | Name, im Verein eindeutig (ohne Beachtung der Schreibweise) |
| `description` | Text? | Beschreibung |
| `columns` | Liste von [OwnListColumnOut](#ownlistcolumnout) | Spalten von links nach rechts, ohne die, die das Mitglied nicht bekommt (siehe `missing`) |
| `search_text` | Text? | Suchwörter des Filters |
| `status_id` | UUID? | nur Personen mit diesem Status (Id aus `…/register/values`) |
| `area_id` | UUID? | nur Personen in diesem Bereich |
| `function_id` | UUID? | nur Personen mit dieser Funktion |
| `instrument_id` | UUID? | nur Personen, die dieses Instrument spielen |
| `field_id` | UUID? | eigenes Feld (Id aus `…/register/fields`), das den Wert `field_value` haben muss; `null` auch, wenn das Mitglied das Feld nicht sehen darf |
| `field_value` | Text? | dieser Wert: Text, Zahl, `JJJJ-MM-TT`, `1`/`0` oder der Name einer Auswahl |
| `unguarded` | Boolean | nur Minderjährige ohne Erziehungsberechtigte |
| `incomplete` | [Incomplete](#incomplete)? | nur Personen, denen etwas fehlt |
| `former` | Boolean | auch Ausgetretene und Verstorbene |
| `age_from` | Zahl? | Mindestalter am Tag |
| `age_to` | Zahl? | Höchstalter am Tag |
| `birth_month` | Zahl? | nur Personen mit Geburtstag in diesem Monat (1 bis 12) und der Einwilligung „Geburtstag in Listen“ |
| `sort_mode` | Text | `name`, `number`, `city`, `status`, `age` oder `birthday` (Tag im Jahr), ein vorangestelltes `-` kehrt um |
| `group_by` | [ListGrouping](#listgrouping)? | Gruppierung, `null` ohne |
| `landscape` | Boolean | PDF im Querformat |
| `missing` | Liste von Text | was die Liste nennt und das Mitglied nicht bekommt, weil es gelöscht wurde oder es nicht sehen darf, je ein Satz |
| `shows_nobody` | Boolean | unter `missing` ist ein Filter, die Liste bleibt leer, bis ihn jemand ändert |

### OwnListColumnOut

Eine Spalte einer solchen Liste.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | [ListColumnKind](#listcolumnkind) | was die Spalte zeigt |
| `field_id` | UUID? | das eigene Feld, nur bei `field` |
| `title` | Text | Überschrift in der Sprache des Mitglieds |

### OwnListIn

Body von `POST …/register/own-lists`. Was fehlt, ist aus.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Pflicht, höchstens 120 Zeichen, im Verein eindeutig |
| `columns` | Liste von [OwnListColumnIn](#ownlistcolumnin) | Pflicht, 1 bis 15 Spalten von links nach rechts |
| `description` | Text? | höchstens 500 Zeichen |
| `search_text` | Text? | Suchwörter, höchstens 200 Zeichen |
| `status_id` | UUID? | nur Personen mit diesem Status (Id aus `…/register/values`) |
| `area_id` | UUID? | nur Personen in diesem Bereich |
| `function_id` | UUID? | nur Personen mit dieser Funktion |
| `instrument_id` | UUID? | nur Personen, die dieses Instrument spielen |
| `field_id` | UUID? | eigenes Feld, zusammen mit `field_value` |
| `field_value` | Text? | dieser Wert: Text, Zahl, `JJJJ-MM-TT`, `1`/`0` oder der Name einer Auswahl |
| `unguarded` | Boolean | nur Minderjährige ohne Erziehungsberechtigte |
| `incomplete` | [Incomplete](#incomplete)? | nur Personen, denen etwas fehlt; `any` und `mandate` brauchen `mitglieder.beitraege` |
| `former` | Boolean | auch Ausgetretene und Verstorbene |
| `age_from` | Zahl? | Mindestalter, 0 bis 150 |
| `age_to` | Zahl? | Höchstalter, 0 bis 150, nicht kleiner als `age_from` |
| `birth_month` | Zahl? | nur Personen mit Geburtstag in diesem Monat (1 bis 12) und der Einwilligung „Geburtstag in Listen“ |
| `sort_mode` | Text | `name`, `number`, `city`, `status`, `age` oder `birthday` (Tag im Jahr), ein vorangestelltes `-` kehrt um, Standard `name` |
| `group_by` | [ListGrouping](#listgrouping)? | Gruppierung, `null` ohne |
| `landscape` | Boolean | PDF im Querformat |

### OwnListPatch

Body von `PATCH …/register/own-lists/{own_list_id}`; ausgelassene Felder bleiben, `null` nimmt einen Filter weg.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | höchstens 120 Zeichen, im Verein eindeutig |
| `columns` | Liste von [OwnListColumnIn](#ownlistcolumnin) | alle Spalten neu, 1 bis 15 Spalten von links nach rechts |
| `description` | Text? | höchstens 500 Zeichen |
| `search_text` | Text? | Suchwörter, höchstens 200 Zeichen |
| `status_id` | UUID? | nur Personen mit diesem Status (Id aus `…/register/values`) |
| `area_id` | UUID? | nur Personen in diesem Bereich |
| `function_id` | UUID? | nur Personen mit dieser Funktion |
| `instrument_id` | UUID? | nur Personen, die dieses Instrument spielen |
| `field_id` | UUID? | eigenes Feld, zusammen mit `field_value` |
| `field_value` | Text? | dieser Wert: Text, Zahl, `JJJJ-MM-TT`, `1`/`0` oder der Name einer Auswahl |
| `unguarded` | Boolean | nur Minderjährige ohne Erziehungsberechtigte |
| `incomplete` | [Incomplete](#incomplete)? | nur Personen, denen etwas fehlt; `any` und `mandate` brauchen `mitglieder.beitraege` |
| `former` | Boolean | auch Ausgetretene und Verstorbene |
| `age_from` | Zahl? | Mindestalter, 0 bis 150 |
| `age_to` | Zahl? | Höchstalter, 0 bis 150, nicht kleiner als `age_from` |
| `birth_month` | Zahl? | nur Personen mit Geburtstag in diesem Monat (1 bis 12) und der Einwilligung „Geburtstag in Listen“ |
| `sort_mode` | Text | `name`, `number`, `city`, `status`, `age` oder `birthday` (Tag im Jahr), ein vorangestelltes `-` kehrt um |
| `group_by` | [ListGrouping](#listgrouping)? | Gruppierung, `null` ohne |
| `landscape` | Boolean | PDF im Querformat |

### OwnListColumnIn

Eine Spalte im Body.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | [ListColumnKind](#listcolumnkind) | was die Spalte zeigt; jede Art außer `blank` und `field` höchstens einmal, jedes Feld auch |
| `field_id` | UUID? | Id aus `…/register/fields`, Pflicht bei `field` |
| `label` | Text? | Überschrift, Pflicht bei `blank`, höchstens 120 Zeichen |

### OwnListTableOut

Antwort von `GET …/register/own-lists/{own_list_id}/table`: die Liste mit den Personen von heute.

| Feld | Typ | Bedeutung |
|---|---|---|
| `title` | Text | Name der Liste |
| `columns` | Liste von Text | Spaltenüberschriften |
| `rows` | Liste von Listen von Text | eine Liste von Text je Zeile, so lang wie `columns`; eine leere Spalte hat leeren Text |
| `groups` | Liste von [OwnListGroupOut](#ownlistgroupout) | die Gruppen, leer ohne Gruppierung. Wer in zwei Bereichen ist, steht in beiden |
| `group_label` | Text? | wonach gruppiert ist, etwa „Bereich“ |
| `note` | Text? | was die Liste auslässt, `null` ohne |
| `missing` | Liste von Text | wie bei [OwnListOut](#ownlistout) |
| `on` | Datum? | der Tag, heute |

### OwnListGroupOut

Eine Gruppe der Zeilen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `title` | Text | Überschrift der Gruppe |
| `count` | Zahl | Zahl ihrer Zeilen; die Gruppen folgen in `rows` aufeinander |

### ListColumnKind

Was eine Spalte zeigt.

| Wert | Bedeutung |
|---|---|
| `number` | Mitgliedsnummer |
| `name` | Vor- und Nachname |
| `first_name` | Vorname |
| `last_name` | Nachname |
| `street` | Straße |
| `postal_code` | PLZ |
| `city` | Ort |
| `birthday` | Geburtsdatum, nur mit Einwilligung |
| `age` | Alter, nur mit Einwilligung |
| `mobile` | Mobilnummern, nur mit Freigabe |
| `phone` | Festnetznummern, nur mit Freigabe |
| `email` | E-Mail-Adressen, nur mit Freigabe |
| `status` | alle laufenden Status |
| `areas` | laufende Bereiche |
| `functions` | laufende Funktionen |
| `instruments` | Instrumente |
| `joined` | erster Tag der Mitgliedschaft im eigenen Verein, leer, wenn er unbekannt ist |
| `member_years` | volle Mitgliedsjahre im eigenen Verein ohne Unterbrechungen, mit „mind.“, wenn ein Beginn unbekannt ist |
| `field` | ein eigenes Feld (`field_id`) |
| `blank` | leere Spalte zum Ausfüllen auf Papier |

### ListGrouping

Wonach eine Liste gruppiert.

| Wert | Bedeutung |
|---|---|
| `area` | Bereich |
| `status` | Status |
| `function` | Funktion |
| `instrument` | Instrument |
| `city` | Ort |

## Buchhaltung

### AccountingInfoOut

Antwort von `GET /api/v1/g/{slug}/accounting`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `module` | Text | Schlüssel des Moduls, immer `buchhaltung` |
| `scope` | Text | wem die Bücher gehören, immer `account`: einem Rechtsträger des Kontos, geführt in einer seiner Gruppen |
| `legal_entity` | Text | wessen Bücher das sind, z. B. der Verein oder sein Förderverein (#1390) |
| `several_entities` | Wahrheitswert | das Konto führt Bücher für mehr als einen Rechtsträger, `legal_entity` gehört dann über die Buchhaltung (#1390) |

### AccountingSettingsOut

Allgemeine Einstellungen der Bücher (#693). Antwort der Routen `…/accounting/setup/settings`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `account_number_length` | Zahl | Ziffern jeder Kontonummer, 4 bis 8; änderbar nur ohne Sachkonten (`409`) |
| `chart` | Text? | übernommener Kontenrahmen, `skr42` oder `null` |
| `data_encryption_available` | Boolean | `false`, solange `DATA_ENCRYPTION_KEY` nicht gesetzt ist: IBANs lassen sich nicht speichern |
| `datev_client_number` | Text? | Mandantennummer bei DATEV, 1 bis 5 Ziffern, `null` ohne |
| `datev_consultant_number` | Text? | Beraternummer bei DATEV, 4 bis 7 Ziffern, `null` ohne |
| `expense_sheet_footer` | Text? | Fußzeile des Vordrucks für Auslagen (#1429), eine Leerzeile beginnt die nächste von drei Spalten |
| `expense_sheet_note` | Text? | Hinweis auf diesem Vordruck, `null` für den vorgegebenen |
| `fiscal_year_start_month` | Zahl | Monat, in dem ein Geschäftsjahr beginnt, 1 bis 12 |
| `nonprofit` | Boolean | ob der Verein als gemeinnützig anerkannt ist |
| `second_approval_from` | Dezimalzahl als Text? | Betrag, ab dem eine Auslage eine zweite Freigabe braucht (#699), `null` für nie |
| `tax_number` | Text? | Steuernummer |
| `tax_office` | Text? | Finanzamt |
| `vat_status` | [VatStatus](#vatstatus) | Umsatzsteuerstatus von heute |

### AccountingSettingsPatch

Body von `PATCH …/accounting/setup/settings`. Ausgelassene Felder bleiben unverändert. `null` leert einen Text und `second_approval_from`, bei `fiscal_year_start_month`, `nonprofit` und `account_number_length` ist es `422`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `account_number_length` | Zahl | Ziffern jeder Kontonummer, 4 bis 8; änderbar nur ohne Sachkonten (`409`) |
| `datev_client_number` | Text? | Mandantennummer bei DATEV, 1 bis 5 Ziffern, leer ohne |
| `datev_consultant_number` | Text? | Beraternummer bei DATEV, 4 bis 7 Ziffern, leer ohne |
| `expense_sheet_footer` | Text? | Fußzeile des Vordrucks für Auslagen (#1429), eine Leerzeile beginnt die nächste von drei Spalten, höchstens 1000 Zeichen |
| `expense_sheet_note` | Text? | Hinweis auf diesem Vordruck, höchstens 1000 Zeichen, leer für den vorgegebenen |
| `fiscal_year_start_month` | Zahl | Monat, in dem ein Geschäftsjahr beginnt, 1 bis 12 |
| `nonprofit` | Boolean | ob der Verein als gemeinnützig anerkannt ist |
| `second_approval_from` | Dezimalzahl als Text? | Betrag, ab dem eine Auslage eine zweite Freigabe braucht (#699), `null` für nie (anders als bei den anderen Feldern ändert `null` hier etwas); ein KI-Assistent darf es nicht mitschicken |
| `tax_number` | Text? | Steuernummer |
| `tax_office` | Text? | Finanzamt |

### AccountingChecklistOut

Was zum Buchen noch fehlt. Antwort von `GET …/accounting/setup/checklist`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `chart` | Boolean | es gibt Sachkonten |
| `complete` | Boolean | alle Schritte sind erledigt |
| `fiscal_year` | Boolean | es gibt ein Geschäftsjahr für heute |
| `money_accounts` | Boolean | es gibt ein benutztes Geldkonto |
| `opening_balances` | Boolean | jedes benutzte Geldkonto hat einen Anfangsbestand im ersten Geschäftsjahr |
| `vat_status` | Boolean | der Umsatzsteuerstatus ist festgelegt |

### VatStatus

Umsatzsteuerstatus des Vereins.

| Wert | Bedeutung |
|---|---|
| `small_business` | Kleinunternehmer nach § 19 UStG |
| `standard` | Regelbesteuerung, der Verein weist Umsatzsteuer aus |

### VatPeriodOut

Ein Eintrag im Verlauf des Umsatzsteuerstatus.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `status` | [VatStatus](#vatstatus) | Status ab diesem Tag |
| `valid_from` | Datum | erster Tag einer Leistung, für die er gilt |

### VatPeriodsOut

Verlauf des Umsatzsteuerstatus. Antwort der Routen `…/accounting/setup/vat-periods`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `entries_against_status` | Zahl | Buchungen, deren Steuerschlüssel nicht zum Status ihres Tages passt |
| `periods` | Liste von [VatPeriodOut](#vatperiodout) | Verlauf, der neueste zuerst; leer heißt Kleinunternehmer |

### VatPeriodIn

Body von `POST …/accounting/setup/vat-periods`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `status` | [VatStatus](#vatstatus) | neuer Status |
| `valid_from` | Datum | erster Tag, an dem er gilt |

### TaxKey

Steuerschlüssel einer Buchungszeile. „Ohne Steuer“ sind mehrere, weil sie bei den Umsatzgrenzen verschieden zählen.

| Wert | Bedeutung |
|---|---|
| `not_taxable` | nicht steuerbar, etwa Beiträge und Spenden |
| `exempt` | steuerfrei, zählt nicht zum Gesamtumsatz |
| `exempt_counting` | steuerfrei, zählt zum Gesamtumsatz |
| `small_business` | ohne Umsatzsteuer als Kleinunternehmer, zählt zum Gesamtumsatz |
| `output_reduced` | Umsatzsteuer zum ermäßigten Satz (7 %) |
| `output_standard` | Umsatzsteuer zum Regelsatz (19 %) |
| `input_reduced` | Vorsteuer zum ermäßigten Satz (7 %) |
| `input_standard` | Vorsteuer zum Regelsatz (19 %) |
| `reverse_charge` | Leistung aus dem Ausland, der Verein schuldet die Steuer selbst (§ 13b UStG) |
| `no_input_tax` | Ausgabe ohne Vorsteuerabzug |

### TaxKeyOut

Ein Steuerschlüssel mit seinen Eigenschaften an einem Tag.

| Feld | Typ | Bedeutung |
|---|---|---|
| `available` | Boolean | mit dem Status dieses Tages wählbar |
| `counts_to_turnover` | Boolean | zählt zum Gesamtumsatz des Kleinunternehmers |
| `datev_key` | Text? | BU-Schlüssel im Export an DATEV, `null` ohne |
| `key` | [TaxKey](#taxkey) | Schlüssel |
| `kinds` | Liste von [LedgerKind](#ledgerkind) | Arten von Sachkonten, zu denen er passt |
| `label` | Text | Name in der Sprache der Anfrage |
| `on_top` | Boolean | die Steuer kommt zum Betrag dazu (§ 13b UStG) |
| `rate` | Dezimalzahl als Text | Steuersatz in Prozent, `0` ohne Steuer |

### TaxKeysOut

Antwort von `GET …/accounting/setup/tax-keys`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `day` | Datum | Tag, für den die Werte gelten |
| `keys` | Liste von [TaxKeyOut](#taxkeyout) | alle Schlüssel |
| `values_from` | Zahl | Jahr, aus dem die Steuersätze stammen |
| `values_known` | Boolean | `false`, wenn die Sätze dieses Jahres noch nicht hinterlegt sind |
| `vat_status` | [VatStatus](#vatstatus) | Umsatzsteuerstatus an diesem Tag |

### LedgerKind

Art eines Sachkontos.

| Wert | Bedeutung |
|---|---|
| `income` | Einnahmen |
| `expense` | Ausgaben |
| `asset` | Anschaffungen, die über Jahre abgeschrieben werden |
| `money` | gehört zu einem Geldkonto, nicht für Buchungszeilen |
| `transit` | durchlaufende Posten |
| `tax` | Zahlungen von und an das Finanzamt für die Umsatzsteuer |

### Sphere

Steuerlicher Bereich eines Vereins.

| Wert | Bedeutung |
|---|---|
| `ideal` | ideeller Bereich |
| `asset_management` | Vermögensverwaltung |
| `purpose_business` | Zweckbetrieb |
| `commercial` | wirtschaftlicher Geschäftsbetrieb |

### LedgerAccountOut

Ein Sachkonto. Antwort der Routen `…/accounting/setup/ledger-accounts`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `archived` | Boolean | wird für neue Buchungen nicht mehr angeboten |
| `default_tax_key` | [TaxKey](#taxkey)? | üblicher Steuerschlüssel wie bei Regelbesteuerung; `null` heißt bei der Buchung wählen |
| `entries` | Zahl | Buchungszeilen darauf; ab der ersten steht die Nummer fest |
| `from_chart` | Boolean | kam mit dem Kontenrahmen |
| `id` | UUID | Id |
| `in_use` | Boolean | lässt sich nicht löschen, nur archivieren |
| `kind` | [LedgerKind](#ledgerkind) | Art |
| `ledger_group_id` | UUID? | Kontengruppe für Budget und Berichte |
| `name` | Text | Name |
| `number` | Text | Kontonummer, so lang wie `account_number_length` |
| `sphere` | [Sphere](#sphere)? | üblicher Bereich, eine Buchung darf abweichen; `null` heißt bei der Buchung wählen |

### LedgerAccountIn

Body von `POST …/accounting/setup/ledger-accounts`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `default_tax_key` | [TaxKey](#taxkey)? | üblicher Steuerschlüssel, passend zur Art |
| `kind` | [LedgerKind](#ledgerkind) | Art |
| `ledger_group_id` | UUID? | Kontengruppe derselben Seite (Einnahmen oder Ausgaben) |
| `name` | Text | Name, 1 bis 100 Zeichen |
| `number` | Text | Kontonummer, so lang wie `account_number_length` |
| `sphere` | [Sphere](#sphere)? | üblicher Bereich |

### LedgerAccountPatch

Body von `PATCH …/accounting/setup/ledger-accounts/{ledger_account_id}`. Ausgelassene Felder bleiben.

| Feld | Typ | Bedeutung |
|---|---|---|
| `archived` | Boolean | wird für neue Buchungen nicht mehr angeboten |
| `default_tax_key` | [TaxKey](#taxkey)? | üblicher Steuerschlüssel, `null` entfernt ihn |
| `kind` | [LedgerKind](#ledgerkind) | neue Art, nur wenn das Konto nicht benutzt wird (`409`) |
| `ledger_group_id` | UUID? | Kontengruppe, `null` entfernt sie |
| `name` | Text | Name |
| `number` | Text | neue Nummer, nur ohne Buchungen (`409`) |
| `sphere` | [Sphere](#sphere)? | üblicher Bereich, `null` entfernt ihn |

### LedgerGroupOut

Eine Kontengruppe (#701). Antwort der Routen `…/accounting/setup/ledger-groups`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `budget_lines` | Zahl | Planwerte dafür; mit einem lässt sie sich nicht löschen |
| `direction` | [EntryDirection](#entrydirection) | `in` für Einnahmen, `out` für Ausgaben |
| `id` | UUID | Id |
| `ledger_accounts` | Zahl | Sachkonten darin, archivierte eingeschlossen |
| `name` | Text | Name |
| `position` | Zahl | Stelle unter den Gruppen ihrer Seite, ab 1 |

### LedgerGroupIn

Body von `POST …/accounting/setup/ledger-groups`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `direction` | [EntryDirection](#entrydirection) | `in` für Einnahmen, `out` für Ausgaben, danach fest |
| `name` | Text | Name, 1 bis 100 Zeichen, je Seite einmal |

### LedgerGroupPatch

Body von `PATCH …/accounting/setup/ledger-groups/{ledger_group_id}`. Ausgelassene Felder bleiben.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | neuer Name |
| `position` | Zahl | neue Stelle von 1 bis 100, die übrigen rücken nach |

### ChartIn

Body von `POST …/accounting/setup/ledger-accounts/load-chart`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `chart` | Text | `skr42`, der einzige mitgelieferte Kontenrahmen (Vorgabe) |
| `dry_run` | Boolean | `true` zeigt nur, was entstehen würde, und speichert nichts, Standard `false` (#707) |

### ChartAccountOut

Ein Sachkonto, das aus dem Kontenrahmen dazukam.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Name |
| `number` | Text | Nummer |

### ChartOut

Antwort von `POST …/accounting/setup/ledger-accounts/load-chart`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `added` | Zahl | neue Sachkonten; vorhandene Nummern bleiben, wie sie sind |
| `ledger_accounts` | Liste von [ChartAccountOut](#chartaccountout) | die neuen, nach Nummer |

### ProposalTopic

Anlass, zu dem ein anderes Modul eine Buchung vorschlägt.

| Wert | Bedeutung |
|---|---|
| `score_purchase` | Kauf von Noten |
| `item_purchase` | Kauf im Inventar |
| `repair` | Reparatur und Wartung |
| `cash_desk` | Einnahmen einer Festkasse |
| `expense` | Auslage eines Mitglieds (#699) |
| `membership_fee` | eingezogene Mitgliedsbeiträge (#720) |

### ProposalAccountOut

Welches Sachkonto ein Vorschlag bekommt. Antwort der Routen `…/accounting/setup/proposal-accounts`, eine Zeile je Anlass.

| Feld | Typ | Bedeutung |
|---|---|---|
| `ledger_account_id` | UUID? | Sachkonto, `null` ohne |
| `topic` | [ProposalTopic](#proposaltopic) | Anlass |

### ProposalAccountsPatch

Body von `PATCH …/accounting/setup/proposal-accounts`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `accounts` | Objekt [ProposalTopic](#proposaltopic) → UUID | Sachkonto je Anlass, `null` entfernt es; ausgelassene Anlässe bleiben |

### MoneyAccountKind

Wo das Geld liegt.

| Wert | Bedeutung |
|---|---|
| `bank` | Bankkonto, als einziges mit IBAN |
| `cash` | Barkasse |
| `paypal` | PayPal |
| `other` | anderes Geldkonto |

### MoneyAccountOut

Ein Geldkonto. Antwort der Routen `…/accounting/setup/money-accounts`. Die IBAN selbst wird nie ausgegeben.

| Feld | Typ | Bedeutung |
|---|---|---|
| `archived` | Boolean | wird für neue Buchungen nicht mehr angeboten |
| `entries` | Zahl | Buchungen darauf; ab der ersten lässt es sich nur archivieren |
| `iban_hint` | Text? | Land und letzte vier Ziffern der IBAN, `null` ohne |
| `id` | UUID | Id |
| `kind` | [MoneyAccountKind](#moneyaccountkind) | Art |
| `ledger_account_id` | UUID | Sachkonto der Art `money`, das kein anderes Geldkonto hat |
| `ledger_account_number` | Text | Nummer dieses Sachkontos |
| `name` | Text | Name |

### MoneyAccountIn

Body von `POST …/accounting/setup/money-accounts`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `iban` | Text? | IBAN, nur bei `bank`, verschlüsselt gespeichert; leer ohne |
| `kind` | [MoneyAccountKind](#moneyaccountkind) | Art |
| `ledger_account_id` | UUID | Sachkonto der Art `money`, das kein anderes Geldkonto hat |
| `name` | Text | Name, 1 bis 100 Zeichen |

### MoneyAccountPatch

Body von `PATCH …/accounting/setup/money-accounts/{money_account_id}`. Ausgelassene Felder bleiben unverändert. `null` entfernt nur die `iban`, sonst ist es `422`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `archived` | Boolean | wird für neue Buchungen nicht mehr angeboten |
| `iban` | Text? | neue IBAN; `null` entfernt die gespeicherte |
| `kind` | [MoneyAccountKind](#moneyaccountkind) | Art |
| `ledger_account_id` | UUID | anderes Sachkonto, nur ohne Buchungen (`409`) |
| `name` | Text | Name |

### CostCenterKind

Wofür eine Kostenstelle steht.

| Wert | Bedeutung |
|---|---|
| `group` | eine Gruppe des Vereins |
| `project` | ein Projekt der Organisation |
| `custom` | eine eigene |

### CostCenterOut

Eine Kostenstelle. Antwort der Routen `…/accounting/setup/cost-centers`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `archived` | Boolean | wird für neue Buchungen nicht mehr angeboten |
| `code` | Text | Kürzel, im Verein eindeutig (Groß- und Kleinschreibung zählt nicht), geht im Export an DATEV in KOST2 |
| `deletable` | Boolean | `false` mit Buchungen oder solange es ihre Gruppe oder ihr Projekt gibt |
| `entries` | Zahl | Zeilen von Buchungen und Vorschlägen darauf |
| `group_id` | UUID? | Gruppe, `null` bei anderen Arten oder nach deren Löschung |
| `id` | UUID | Id |
| `kind` | [CostCenterKind](#costcenterkind) | Art |
| `name` | Text | Name |
| `project_id` | UUID? | Projekt, `null` bei anderen Arten oder nach dessen Löschung |

### CostCenterIn

Body von `POST …/accounting/setup/cost-centers`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `code` | Text | Kürzel, 1 bis 36 Zeichen: Buchstaben ohne Umlaute, Ziffern und `$ & % * + - /` |
| `name` | Text | Name, 1 bis 200 Zeichen |

### CostCenterPatch

Body von `PATCH …/accounting/setup/cost-centers/{cost_center_id}`. Ausgelassene Felder bleiben unverändert, `null` ist `422`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `archived` | Boolean | wird für neue Buchungen nicht mehr angeboten |
| `code` | Text | neues Kürzel |
| `name` | Text | Name |

### FiscalYearStatus

Stand eines Geschäftsjahrs.

| Wert | Bedeutung |
|---|---|
| `open` | offen, es kann gebucht werden |
| `closed` | abgeschlossen |

### FiscalYearOut

Ein Geschäftsjahr. Antwort der Routen `…/accounting/setup/fiscal-years`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `closed_at` | Zeitpunkt? | wann es abgeschlossen wurde, `null`, solange es offen ist |
| `ends_on` | Datum | letzter Tag |
| `id` | UUID | Id |
| `last_number` | Zahl | letzte vergebene Belegnummer, `0` vor der ersten |
| `name` | Text | Name und erster Teil der Belegnummern, `2027` oder `2027-28` |
| `retain_until` | Datum | letzter Tag, an dem seine Daten aufbewahrt werden müssen |
| `starts_on` | Datum | erster Tag |
| `status` | [FiscalYearStatus](#fiscalyearstatus) | Stand |

### FiscalYearIn

Body von `POST …/accounting/setup/fiscal-years`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `year` | Zahl? | Kalenderjahr, in dem es beginnt, 2000 bis 2100; ohne Angabe das nächste, beim ersten das laufende |

### OpeningBalanceOut

Anfangsbestand eines Geldkontos. Antwort der Routen `…/opening-balances`, eine Zeile je Geldkonto.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text? | eingetragener Bestand in Euro, `null` ohne |
| `money_account_id` | UUID | Geldkonto |
| `money_account_name` | Text | Name des Geldkontos |
| `suggestion` | Dezimalzahl als Text? | Endbestand des Vorjahres, `null` ohne Vorjahr |

### OpeningBalanceIn

Ein Anfangsbestand in [OpeningBalancesIn](#openingbalancesin).

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text? | Bestand in Euro, auch negativ, zwei Nachkommastellen; `null` entfernt ihn |
| `money_account_id` | UUID | Geldkonto |

### OpeningBalancesIn

Body von `PUT …/opening-balances`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `balances` | Liste von [OpeningBalanceIn](#openingbalancein) | höchstens 200; Geldkonten, die fehlen, behalten ihren Bestand |

### BudgetPlanOut

Das Budget eines Geschäftsjahrs (#701). Antwort von `GET …/fiscal-years/{fiscal_year_id}/budget`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `editable` | Boolean | `false`, sobald das Jahr abgeschlossen ist |
| `fiscal_year_id` | UUID | Geschäftsjahr |
| `fiscal_year_name` | Text | sein Name |
| `lines` | Liste von [BudgetLineOut](#budgetlineout) | nach Kostenstelle, Einnahmen zuerst |
| `planned_expenses` | Dezimalzahl als Text | Summe der geplanten Ausgaben |
| `planned_income` | Dezimalzahl als Text | Summe der geplanten Einnahmen |
| `previous_year_id` | UUID? | Vorjahr, aus dem sich das Budget übernehmen lässt, `null` beim ersten |

### BudgetLineOut

Ein Planwert für ein ganzes Geschäftsjahr.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Betrag in Euro |
| `cost_center_id` | UUID? | Kostenstelle, `null` für Buchungen ohne |
| `direction` | [EntryDirection](#entrydirection) | `in` für Einnahmen, `out` für Ausgaben |
| `fiscal_year_id` | UUID | Geschäftsjahr |
| `id` | UUID | Id |
| `ledger_account_id` | UUID? | Sachkonto, `null` bei einer Kontengruppe |
| `ledger_account_number` | Text? | seine Nummer, `null` bei einer Kontengruppe |
| `ledger_group_id` | UUID? | Kontengruppe, `null` bei einem Sachkonto |
| `name` | Text | Name des Sachkontos oder der Kontengruppe |
| `note` | Text? | Notiz |

### BudgetLineIn

Body von `POST …/fiscal-years/{fiscal_year_id}/budget`. Entweder ein Sachkonto oder eine Kontengruppe.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Betrag in Euro für das ganze Jahr, größer als 0 |
| `cost_center_id` | UUID? | Kostenstelle; ohne Angabe gilt der Plan für Buchungen ohne Kostenstelle |
| `ledger_account_id` | UUID? | Sachkonto für Einnahmen, Ausgaben, Anschaffungen oder Steuern |
| `ledger_group_id` | UUID? | Kontengruppe statt eines Sachkontos |
| `note` | Text? | Notiz, höchstens 200 Zeichen (Standard leer) |

### BudgetLinePatch

Body von `PATCH …/accounting/setup/budget-lines/{budget_line_id}`. Ausgelassene Felder bleiben.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | neuer Betrag |
| `cost_center_id` | UUID? | andere Kostenstelle, `null` für keine |
| `ledger_account_id` | UUID? | anderes Sachkonto; `ledger_group_id` dabei als `null` mitschicken |
| `ledger_group_id` | UUID? | andere Kontengruppe; `ledger_account_id` dabei als `null` mitschicken |
| `note` | Text? | neue Notiz |

### BudgetSource

Womit ein neues Budget anfängt.

| Wert | Bedeutung |
|---|---|
| `plan` | Planwerte des Vorjahrs |
| `actual` | im Vorjahr gebuchte Beträge, auf ganze Euro gerundet |

### TakeOverIn

Body von `POST …/fiscal-years/{fiscal_year_id}/budget/take-over`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `source` | [BudgetSource](#budgetsource) | was übernommen wird |
| `dry_run` | Boolean | `true` zeigt nur, was entstehen würde, und speichert nichts, Standard `false` (#707) |

### TakenOverOut

Was die Übernahme gemacht hat.

| Feld | Typ | Bedeutung |
|---|---|---|
| `added` | Zahl | neue Planwerte |
| `kept` | Zahl | Zeilen, die schon geplant sind, selbst oder über Gruppe oder Konto |
| `left_out` | Zahl | Zeilen mit einem archivierten Sachkonto oder einer archivierten Kostenstelle |
| `budget_lines` | Liste von [BudgetLineOut](#budgetlineout) | die neuen Planwerte |

### EntryStatus

Stand einer Buchung.

| Wert | Bedeutung |
|---|---|
| `draft` | Entwurf: ohne Nummer, zählt nirgends mit, darf unvollständig sein und gelöscht werden |
| `booked` | gebucht: mit Nummer, nicht löschbar |

### EntryDirection

Richtung einer Buchung.

| Wert | Bedeutung |
|---|---|
| `in` | Einnahme |
| `out` | Ausgabe |
| `transfer` | Umbuchung zwischen zwei Geldkonten |

### ProposalStatus

Stand eines Vorschlags.

| Wert | Bedeutung |
|---|---|
| `open` | wartet auf eine Entscheidung |
| `accepted` | gebucht oder mit einer Buchung verknüpft |
| `rejected` | wird nicht gebucht |
| `changed` | gebucht, aber der Kauf hat sich danach geändert oder ist gelöscht |

### ProposalTab

Auswahl für die Liste der Vorschläge.

| Wert | Bedeutung |
|---|---|
| `open` | offene |
| `changed` | gebuchte, deren Kauf sich danach geändert hat |
| `accepted` | gebuchte |
| `rejected` | abgelehnte |

### SourceKind

Art eines Objekts, das Geld gekostet oder gebracht hat, für `GET …/accounting-status`.

| Wert | Bedeutung |
|---|---|
| `noten.score_set` | Notensatz |
| `inventar.item` | Gegenstand |
| `inventar.maintenance` | Eintrag der Wartung |
| `organisation.cash_register` | Kassenabrechnung einer Veranstaltung (#698) |
| `organisation.drinks` | Getränke einer Veranstaltung (#1005), die Id ist die des Projekts |
| `mitglieder.fee_run` | Beitragslauf (#720) |

### SourceStatus

Was aus einem Kauf in der Buchhaltung geworden ist.

| Wert | Bedeutung |
|---|---|
| `none` | kein Vorschlag, etwa weil er zu alt ist oder Betrag oder Tag fehlen |
| `open` | noch nicht gebucht |
| `booked` | gebucht |
| `rejected` | wird nicht gebucht |

### Missing

Was einem Kauf für einen Vorschlag fehlt.

| Wert | Bedeutung |
|---|---|
| `amount` | die Kosten |
| `day` | das Datum |

### BankFileFormat

Format eines Kontoauszugs.

| Wert | Bedeutung |
|---|---|
| `camt` | CAMT.053 als XML oder ZIP |
| `csv` | CSV der Bank oder von PayPal |

### BankTransactionStatus

Ob ein Umsatz der Bank in den Büchern steht.

| Wert | Bedeutung |
|---|---|
| `open` | offen, noch ohne Buchung |
| `matched` | einer vorhandenen Buchung zugeordnet |
| `booked` | die Buchung ist aus dem Umsatz entstanden |

### SuggestionLevel

Wie sicher ein Vorschlag ist. Der Betrag stimmt immer.

| Wert | Bedeutung |
|---|---|
| `sure` | passt sehr gut |
| `likely` | passt wahrscheinlich |
| `possible` | nur der Betrag passt |

### RecurringRhythm

Wie oft eine wiederkehrende Buchung fällig wird.

| Wert | Bedeutung |
|---|---|
| `monthly` | jeden Monat |
| `quarterly` | alle drei Monate |
| `half_yearly` | jedes halbe Jahr |
| `yearly` | jedes Jahr |

### AccountingDocumentKind

Art eines Belegs.

| Wert | Bedeutung |
|---|---|
| `invoice` | Rechnung |
| `receipt` | Quittung oder Kassenzettel |
| `bank_statement` | Kontoauszug |
| `cash_count` | Zählprotokoll einer Kasse |
| `donation` | Spendenbeleg |
| `other` | sonstiger Beleg |

### EntryLineOut

Eine Zeile einer Buchung mit eigenem Sachkonto, eigener Kostenstelle und eigener Steuer.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | brutto in Euro, negativ für eine einbehaltene Gebühr |
| `cost_center_code` | Text? | Kürzel der Kostenstelle, `null` ohne |
| `cost_center_id` | UUID? | Kostenstelle, `null` ohne |
| `cost_center_name` | Text? | Name der Kostenstelle, `null` ohne |
| `ledger_account_id` | UUID | Sachkonto |
| `ledger_account_name` | Text | Name des Sachkontos |
| `ledger_account_number` | Text | Nummer des Sachkontos |
| `net_amount` | Dezimalzahl als Text | netto |
| `sphere` | [Sphere](#sphere)? | steuerlicher Bereich, `null` in einem Entwurf und bei Sachkonten der Art `transit` und `tax` |
| `tax_amount` | Dezimalzahl als Text | enthaltene Steuer; bei `reverse_charge` kommt sie zum Betrag dazu |
| `tax_key` | [TaxKey](#taxkey) | Steuerschlüssel |
| `tax_rate` | Dezimalzahl als Text | Steuersatz in Prozent, wie er am Tag der Leistung galt |
| `text` | Text? | eigener Text der Zeile |

### EntryDocumentOut

Ein Beleg an einer Buchung. Die Datei liefert `GET …/accounting/documents/{accounting_document_id}/file`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `content_type` | Text | `application/pdf`, `image/jpeg` oder `image/png` |
| `filename` | Text | Dateiname |
| `id` | UUID | Id |

### EntryBankTransactionOut

Ein Umsatz der Bank, der zu einer Buchung gehört.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | negativ, wenn Geld abging |
| `booked_on` | Datum | Buchungstag |
| `counterparty` | Text? | Name der Gegenseite laut Bank |
| `id` | UUID | Id |
| `money_account_id` | UUID | Geldkonto |
| `purpose` | Text? | Verwendungszweck |

### EntryProposalOut

Ein Kauf, zu dem eine Buchung gehört.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Betrag des Kaufs |
| `id` | UUID | Id, siehe `GET …/accounting/proposals/{accounting_proposal_id}` |
| `source_id` | UUID | Id des Objekts |
| `source_kind` | Text | Art des Objekts, `<modul>.<objekt>` |
| `status` | [ProposalStatus](#proposalstatus) | `changed`, wenn sich der Kauf seitdem geändert hat, `open` nach einem Storno |
| `text` | Text? | Text des Vorschlags |

### AccountingEntryOut

Eine Buchung. Antwort der Routen `…/accounting/entries`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Betrag in Euro, positiv; nur eine Stornobuchung ist negativ |
| `bank_transactions` | Liste von [EntryBankTransactionOut](#entrybanktransactionout) | Umsätze der Bank, denen sie zugeordnet ist; solange es welche gibt, bleiben Betrag, Richtung und Geldkonto |
| `booked_at` | Zeitpunkt? | wann gebucht wurde, `null` bei einem Entwurf |
| `booked_on` | Datum | Tag der Zahlung, bestimmt das Geschäftsjahr |
| `counterparty` | Text? | Zahlungspartner: wer gezahlt oder das Geld bekommen hat, höchstens 200 Zeichen |
| `created_at` | Zeitpunkt | Angelegt |
| `direction` | [EntryDirection](#entrydirection) | Einnahme, Ausgabe oder Umbuchung |
| `document_date` | Datum? | Datum auf dem Beleg |
| `document_number` | Text? | eigene Belegnummer des Vereins, höchstens 50 Zeichen |
| `documents` | Liste von [EntryDocumentOut](#entrydocumentout) | Belege |
| `external_reference` | Text? | Rechnungsnummer des Ausstellers, höchstens 100 Zeichen |
| `fiscal_year_id` | UUID? | Geschäftsjahr, `null` bei einem Entwurf |
| `id` | UUID | Id |
| `lines` | Liste von [EntryLineOut](#entrylineout) | Aufteilung, leer bei einer Umbuchung |
| `locked_at` | Zeitpunkt? | wann sie festgeschrieben wurde; ab dann ändert sich nichts mehr |
| `money_account_id` | UUID | Geldkonto |
| `money_account_name` | Text | Name des Geldkontos |
| `no_document_reason` | Text? | warum es keinen Beleg gibt, höchstens 200 Zeichen |
| `number` | Text? | Belegnummer, etwa `2027-0042`; `null` bei einem Entwurf |
| `proposals` | Liste von [EntryProposalOut](#entryproposalout) | Käufe anderer Module, zu denen sie gehört |
| `recurring_entry_id` | UUID? | wiederkehrende Buchung, aus der sie entstanden ist, sonst `null` |
| `recurring_entry_name` | Text? | deren Name, sonst `null` |
| `recurring_on` | Datum? | Termin, für den sie entstanden ist; bleibt, wenn die wiederkehrende Buchung gelöscht wird |
| `reversal_of_id` | UUID? | Buchung, die diese storniert, sonst `null` |
| `reversal_of_number` | Text? | deren Belegnummer, sonst `null` |
| `reversed_by_id` | UUID? | Storno, das diese Buchung aufhebt, sonst `null` |
| `reversed_by_number` | Text? | dessen Belegnummer, `null`, solange die Buchung zählt |
| `service_date` | Datum? | Tag der Leistung, wenn er vom Belegdatum abweicht; er entscheidet über die Umsatzsteuer, ohne ihn das Belegdatum |
| `status` | [EntryStatus](#entrystatus) | Stand |
| `text` | Text? | Buchungstext, höchstens 500 Zeichen |
| `transfer_money_account_id` | UUID? | Ziel einer Umbuchung, sonst `null` |
| `transfer_money_account_name` | Text? | Name des Ziels, `null` ohne Umbuchung |
| `updated_at` | Zeitpunkt | Zuletzt geändert |
| `version` | Zahl | zählt jede Änderung, bei der nächsten mitschicken |

### EntrySumsOut

Summen von Buchungen in Euro.

| Feld | Typ | Bedeutung |
|---|---|---|
| `difference` | Dezimalzahl als Text | Einnahmen minus Ausgaben |
| `expenses` | Dezimalzahl als Text | Ausgaben als positiver Betrag |
| `income` | Dezimalzahl als Text | Einnahmen |

### AccountingEntriesOut

Eine Seite des Journals. Antwort von `GET …/accounting/entries`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [AccountingEntryOut](#accountingentryout) | Buchungen, die neueste zuerst |
| `sums` | [EntrySumsOut](#entrysumsout) | über alle Seiten. Entwürfe zählen nur mit `status=draft`, Umbuchungen nur mit `money_account_id`; mit einem Filter auf Zeilen (Sachkonto, Kostenstelle, Bereich) zählen nur die passenden Zeilen |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### EntryLineIn

Eine Zeile in [AccountingEntryIn](#accountingentryin), [AccountingEntryPatch](#accountingentrypatch), [RecurringEntryIn](#recurringentryin) und [RecurringEntryPatch](#recurringentrypatch).

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | brutto in Euro, zwei Nachkommastellen, auch negativ |
| `cost_center_id` | UUID? | Kostenstelle, `null` ohne |
| `ledger_account_id` | UUID | Sachkonto, nicht von der Art `money` |
| `sphere` | [Sphere](#sphere)? | `null` für den üblichen des Sachkontos |
| `tax_key` | [TaxKey](#taxkey)? | `null` für den üblichen des Sachkontos |
| `text` | Text? | höchstens 200 Zeichen |

### AccountingEntryIn

Body von `POST …/accounting/entries`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Betrag in Euro, größer als 0, zwei Nachkommastellen |
| `bank_transaction_ids` | Liste von UUID | offene Umsätze der Bank, aus denen sie entsteht, höchstens 200; sie müssen den Betrag ergeben |
| `book` | Boolean | `true` bucht sofort; wird das abgelehnt, ist nichts gespeichert |
| `booked_on` | Datum | Tag der Zahlung, bestimmt das Geschäftsjahr |
| `counterparty` | Text? | Zahlungspartner: wer gezahlt oder das Geld bekommen hat, höchstens 200 Zeichen |
| `direction` | [EntryDirection](#entrydirection) | Einnahme, Ausgabe oder Umbuchung |
| `document_date` | Datum? | Datum auf dem Beleg |
| `document_ids` | Liste von UUID | Belege des Vereins, höchstens 20 |
| `document_number` | Text? | eigene Belegnummer des Vereins, höchstens 50 Zeichen |
| `external_reference` | Text? | Rechnungsnummer des Ausstellers, höchstens 100 Zeichen |
| `lines` | Liste von [EntryLineIn](#entrylinein) | Zeilen der Aufteilung, höchstens 50. Sie müssen den Betrag ergeben, bevor gebucht wird; keine bei einer Umbuchung |
| `money_account_id` | UUID | Geldkonto |
| `no_document_reason` | Text? | Pflicht beim Buchen ohne Beleg, höchstens 200 Zeichen |
| `proposal_id` | UUID? | offener Vorschlag eines anderen Moduls, aus dem sie entsteht, siehe [ProposalOut](#proposalout) |
| `proposal_version` | Zahl? | `version` des Vorschlags, aus dem die Werte stammen; hat er sich seitdem geändert, steht er nach dem Buchen auf `changed` |
| `service_date` | Datum? | Tag der Leistung, wenn er vom Belegdatum abweicht; er entscheidet über die Umsatzsteuer, ohne ihn das Belegdatum |
| `text` | Text? | Buchungstext, höchstens 500 Zeichen |
| `transfer_money_account_id` | UUID? | Ziel, Pflicht bei `transfer`, sonst verboten |

### AccountingEntryPatch

Body von `PATCH …/accounting/entries/{accounting_entry_id}`. Ausgelassene Felder bleiben. `null` leert einen Text, `document_date`, `service_date` und `transfer_money_account_id`. Bei `booked_on`, `direction`, `amount`, `money_account_id`, `lines` und `document_ids` ist es `422`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Betrag in Euro, größer als 0 |
| `booked_on` | Datum | Tag der Zahlung; einmal gebucht nur innerhalb des Geschäftsjahrs |
| `counterparty` | Text? | Zahlungspartner: wer gezahlt oder das Geld bekommen hat, höchstens 200 Zeichen |
| `direction` | [EntryDirection](#entrydirection) | Einnahme, Ausgabe oder Umbuchung |
| `document_date` | Datum? | Datum auf dem Beleg |
| `document_ids` | Liste von UUID | ersetzt alle Belege, höchstens 20 |
| `document_number` | Text? | eigene Belegnummer des Vereins, höchstens 50 Zeichen |
| `external_reference` | Text? | Rechnungsnummer des Ausstellers, höchstens 100 Zeichen |
| `lines` | Liste von [EntryLineIn](#entrylinein) | ersetzt alle Zeilen, höchstens 50 |
| `money_account_id` | UUID | Geldkonto |
| `no_document_reason` | Text? | warum es keinen Beleg gibt, höchstens 200 Zeichen |
| `service_date` | Datum? | Tag der Leistung, wenn er vom Belegdatum abweicht; er entscheidet über die Umsatzsteuer, ohne ihn das Belegdatum |
| `text` | Text? | Buchungstext, höchstens 500 Zeichen |
| `transfer_money_account_id` | UUID? | Ziel einer Umbuchung, sonst `null` |
| `version` | Zahl | Pflicht: Version, die der Client gesehen hat |

### BookIn

Body von `POST …/accounting/entries/{accounting_entry_id}/book`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `no_document_reason` | Text? | warum es keinen Beleg gibt; leer behält, was im Entwurf steht |
| `version` | Zahl? | Version, die der Client gesehen hat; `null` prüft sie nicht |

### ReverseIn

Body von `POST …/accounting/entries/{accounting_entry_id}/reverse`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `booked_on` | Datum | Pflicht: Tag des Stornos, nicht vor der Buchung, in einem offenen Geschäftsjahr und nicht festgeschrieben |
| `reason` | Text | Pflicht: warum, 1 bis 200 Zeichen, steht im Buchungstext |
| `version` | Zahl? | Version, die der Client gesehen hat; `null` prüft sie nicht |

### LedgerEntryOut

Eine Zeile des Kontoblatts.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Wirkung auf den Bestand, negativ bei einem Abgang |
| `balance` | Dezimalzahl als Text | Bestand danach |
| `entry` | [AccountingEntryOut](#accountingentryout) | die Buchung |

### MoneyLedgerOut

Kontoblatt eines Geldkontos in einem Geschäftsjahr. Antwort von `GET …/accounting/money-accounts/{money_account_id}/ledger`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `closing_balance` | Dezimalzahl als Text | Bestand nach allem, was in dem Jahr gebucht ist |
| `drafts` | Zahl | Entwürfe des Jahres auf dem Konto, sie stehen nicht im Kontoblatt |
| `ends_on` | Datum | letzter Tag |
| `items` | Liste von [LedgerEntryOut](#ledgerentryout) | Buchungen, die älteste zuerst |
| `fiscal_year_id` | UUID | Geschäftsjahr |
| `fiscal_year_name` | Text | Name des Geschäftsjahrs |
| `money_account_id` | UUID | Geldkonto |
| `money_account_name` | Text | Name des Geldkontos |
| `opening_balance` | Dezimalzahl als Text | Bestand zu Beginn |
| `opening_balance_entered` | Boolean | `false`, wenn ihn niemand eingetragen hat; dann läuft der Bestand des Vorjahres weiter |
| `starts_on` | Datum | erster Tag des Geschäftsjahrs |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### MoneyBalanceOut

Bestand eines Geldkontos.

| Feld | Typ | Bedeutung |
|---|---|---|
| `balance` | Dezimalzahl als Text | Bestand in Euro mit allen Buchungen bis einschließlich heute, ohne Entwürfe |
| `kind` | [MoneyAccountKind](#moneyaccountkind) | Art |
| `money_account_id` | UUID | Geldkonto |
| `name` | Text | Name |
| `upcoming` | Dezimalzahl als Text | schon für spätere Tage gebucht, Eingänge minus Ausgänge, nicht in `balance` |

### RecurringLineOut

Eine Zeile in [RecurringEntryOut](#recurringentryout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | brutto in Euro, auch negativ |
| `cost_center_code` | Text? | Kürzel, `null` ohne Kostenstelle |
| `cost_center_id` | UUID? | Kostenstelle |
| `cost_center_name` | Text? | Name, `null` ohne Kostenstelle |
| `ledger_account_id` | UUID | Sachkonto |
| `ledger_account_name` | Text | Name des Sachkontos |
| `ledger_account_number` | Text | Nummer des Sachkontos |
| `sphere` | [Sphere](#sphere)? | `null` für den üblichen des Sachkontos |
| `tax_key` | [TaxKey](#taxkey)? | `null` für den üblichen des Sachkontos am Tag des Entwurfs |
| `text` | Text? | Text der Zeile |

### RecurringEntryOut

Eine wiederkehrende Buchung (#1004), aus der an jedem Termin ein Entwurf entsteht. Antwort von `GET …/accounting/setup/recurring-entries`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Betrag in Euro, positiv |
| `counterparty` | Text? | Zahlungspartner, höchstens 200 Zeichen |
| `created_at` | Zeitpunkt | Angelegt |
| `direction` | [EntryDirection](#entrydirection) | Einnahme, Ausgabe oder Umbuchung |
| `ended` | Boolean | `true`, wenn vor dem Ende kein Termin mehr kommt |
| `ends_on` | Datum? | letzter Tag, für den ein Entwurf entsteht, `null` ohne Ende |
| `id` | UUID | Id |
| `lines` | Liste von [RecurringLineOut](#recurringlineout) | Aufteilung, leer bei einer Umbuchung |
| `money_account_id` | UUID | Geldkonto |
| `money_account_name` | Text | Name des Geldkontos |
| `name` | Text | Name in der Liste |
| `next_on` | Datum | nächster Termin |
| `no_document_reason` | Text? | Begründung für eine Zahlung, zu der nie ein Beleg kommt, höchstens 200 Zeichen; `null`, wenn es jedes Mal einen gibt |
| `obstacle` | Text? | warum trotz Termin kein Entwurf entstehen kann, sonst `null` |
| `paused` | Boolean | `true`, solange keine Entwürfe entstehen sollen |
| `rhythm` | [RecurringRhythm](#recurringrhythm) | wie oft |
| `text` | Text? | Buchungstext, höchstens 500 Zeichen |
| `transfer_money_account_id` | UUID? | Ziel einer Umbuchung, sonst `null` |
| `transfer_money_account_name` | Text? | Name des Ziels, `null` ohne Umbuchung |
| `updated_at` | Zeitpunkt | Zuletzt geändert |

### RecurringEntrySavedOut

[RecurringEntryOut](#recurringentryout) nach einer Änderung.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Betrag in Euro, positiv |
| `counterparty` | Text? | Zahlungspartner, höchstens 200 Zeichen |
| `created_at` | Zeitpunkt | Angelegt |
| `direction` | [EntryDirection](#entrydirection) | Einnahme, Ausgabe oder Umbuchung |
| `drafts_created` | Zahl | Entwürfe, die sofort entstanden sind, weil ihr Termin da war |
| `ended` | Boolean | `true`, wenn vor dem Ende kein Termin mehr kommt |
| `ends_on` | Datum? | letzter Tag, für den ein Entwurf entsteht, `null` ohne Ende |
| `id` | UUID | Id |
| `lines` | Liste von [RecurringLineOut](#recurringlineout) | Aufteilung, leer bei einer Umbuchung |
| `money_account_id` | UUID | Geldkonto |
| `money_account_name` | Text | Name des Geldkontos |
| `name` | Text | Name in der Liste |
| `next_on` | Datum | nächster Termin |
| `no_document_reason` | Text? | Begründung für eine Zahlung, zu der nie ein Beleg kommt, höchstens 200 Zeichen; `null`, wenn es jedes Mal einen gibt |
| `obstacle` | Text? | warum trotz Termin kein Entwurf entstehen kann, sonst `null` |
| `paused` | Boolean | `true`, solange keine Entwürfe entstehen sollen |
| `rhythm` | [RecurringRhythm](#recurringrhythm) | wie oft |
| `text` | Text? | Buchungstext, höchstens 500 Zeichen |
| `transfer_money_account_id` | UUID? | Ziel einer Umbuchung, sonst `null` |
| `transfer_money_account_name` | Text? | Name des Ziels, `null` ohne Umbuchung |
| `updated_at` | Zeitpunkt | Zuletzt geändert |

### RecurringEntryIn

Body von `POST …/accounting/setup/recurring-entries`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Betrag in Euro, größer als 0, zwei Nachkommastellen |
| `counterparty` | Text? | Zahlungspartner, höchstens 200 Zeichen |
| `direction` | [EntryDirection](#entrydirection) | Einnahme, Ausgabe oder Umbuchung |
| `ends_on` | Datum? | letzter Tag, für den ein Entwurf entsteht; nicht vor `next_on` |
| `lines` | Liste von [EntryLineIn](#entrylinein) | Aufteilung, höchstens 50 Zeilen; darf wie im Entwurf unvollständig sein, keine bei einer Umbuchung |
| `money_account_id` | UUID | Geldkonto |
| `name` | Text | Name in der Liste, 1 bis 200 Zeichen |
| `next_on` | Datum | erster Termin, höchstens zehn Jahre voraus. Am 31. gilt in kürzeren Monaten der letzte Tag |
| `no_document_reason` | Text? | Begründung für eine Zahlung, zu der nie ein Beleg kommt, höchstens 200 Zeichen; leer, wenn es jedes Mal einen gibt |
| `paused` | Boolean | `true` legt sie pausiert an |
| `rhythm` | [RecurringRhythm](#recurringrhythm) | wie oft |
| `text` | Text? | Buchungstext, höchstens 500 Zeichen |
| `transfer_money_account_id` | UUID? | Ziel, Pflicht bei `transfer`, sonst verboten |

### RecurringEntryPatch

Body von `PATCH …/accounting/setup/recurring-entries/{recurring_entry_id}`. Weggelassene Felder bleiben.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Betrag in Euro, größer als 0, zwei Nachkommastellen |
| `counterparty` | Text? | Zahlungspartner, höchstens 200 Zeichen |
| `direction` | [EntryDirection](#entrydirection) | Einnahme, Ausgabe oder Umbuchung |
| `ends_on` | Datum? | letzter Tag, `null` entfernt das Ende |
| `lines` | Liste von [EntryLineIn](#entrylinein) | ersetzt alle Zeilen, höchstens 50 |
| `money_account_id` | UUID | Geldkonto |
| `name` | Text | Name in der Liste, 1 bis 200 Zeichen |
| `next_on` | Datum | nächster Termin, nicht festgeschrieben |
| `no_document_reason` | Text? | Begründung für eine Zahlung, zu der nie ein Beleg kommt, höchstens 200 Zeichen; leer, wenn es jedes Mal einen gibt |
| `paused` | Boolean | `false` geht mit dem nächsten Termin ab heute weiter |
| `rhythm` | [RecurringRhythm](#recurringrhythm) | wie oft |
| `text` | Text? | Buchungstext, höchstens 500 Zeichen |
| `transfer_money_account_id` | UUID? | Ziel einer Umbuchung, `null` entfernt es |

### SkipIn

Body von `POST …/accounting/setup/recurring-entries/{recurring_entry_id}/skip`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `next_on` | Datum | der Termin, den der Client gesehen hat |

### BudgetReportOut

Plan und Ist eines Geschäftsjahrs (#701). Antwort von `GET …/accounting/reports/budget`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `cost_centers` | Liste von [CenterBudgetOut](#centerbudgetout) | je Kostenstelle |
| `detailed` | Boolean | `false`, wenn ohne `buchhaltung.lesen` nur Summen kommen |
| `ends_on` | Datum | letzter Tag der gezählten Buchungen |
| `expenses` | [BudgetFigureOut](#budgetfigureout) | alle Ausgaben |
| `fiscal_year_id` | UUID | Geschäftsjahr |
| `fiscal_year_name` | Text | sein Name |
| `fiscal_years` | Liste von [ReportYearOut](#reportyearout) | alle Geschäftsjahre, das neueste zuerst |
| `income` | [BudgetFigureOut](#budgetfigureout) | alle Einnahmen |
| `planned_result` | Dezimalzahl als Text? | geplante Einnahmen minus geplante Ausgaben, `null` ohne Plan |
| `result` | Dezimalzahl als Text | Einnahmen minus Ausgaben |
| `starts_on` | Datum | erster Tag der gezählten Buchungen |
| `transit` | Dezimalzahl als Text | durchlaufende Posten, nicht Teil des Budgets |

### CenterBudgetOut

Eine Kostenstelle im Vergleich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `code` | Text | Kürzel |
| `cost_center_id` | UUID? | Kostenstelle, `null` für Buchungen ohne |
| `expenses` | [BudgetFigureOut](#budgetfigureout) | Ausgaben |
| `income` | [BudgetFigureOut](#budgetfigureout) | Einnahmen |
| `kind` | [CostCenterKind](#costcenterkind)? | Art, `null` ohne Kostenstelle |
| `name` | Text | Name |
| `planned_result` | Dezimalzahl als Text? | geplante Einnahmen minus geplante Ausgaben, `null` ohne Plan |
| `project_id` | UUID? | Projekt der Organisation, für das sie steht |
| `result` | Dezimalzahl als Text | Einnahmen minus Ausgaben |
| `rows` | Liste von [BudgetRowOut](#budgetrowout) | Sachkonten und Kontengruppen, leer ohne `buchhaltung.lesen` |
| `transit` | Dezimalzahl als Text | durchlaufende Posten |

### BudgetRowOut

Ein Sachkonto oder eine geplante Kontengruppe in einer Kostenstelle, mit den Feldern von [BudgetFigureOut](#budgetfigureout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `actual` | Dezimalzahl als Text | im Zeitraum gebucht, ohne Entwürfe |
| `direction` | [EntryDirection](#entrydirection) | `in` für Einnahmen, `out` für Ausgaben |
| `ledger_account_id` | UUID? | Sachkonto, `null` bei einer Kontengruppe |
| `ledger_account_number` | Text? | seine Nummer, `null` bei einer Kontengruppe |
| `ledger_group_id` | UUID? | geplante Kontengruppe, sonst `null` |
| `name` | Text | Name |
| `note` | Text? | Notiz des Planwerts |
| `percent` | Zahl? | erreichte ganze Prozent des Plans |
| `planned` | Dezimalzahl als Text? | Plan des ganzen Jahres, `null` ohne Planwert |
| `rest` | Dezimalzahl als Text? | Plan minus Ist, negativ bei Überschreitung |
| `state` | [BudgetState](#budgetstate)? | Ampel, nur bei geplanten Ausgaben |

### BudgetFigureOut

Plan und Ist nebeneinander.

| Feld | Typ | Bedeutung |
|---|---|---|
| `actual` | Dezimalzahl als Text | im Zeitraum gebucht, ohne Entwürfe |
| `percent` | Zahl? | erreichte ganze Prozent des Plans |
| `planned` | Dezimalzahl als Text? | Plan des ganzen Jahres, `null` ohne Planwert |
| `rest` | Dezimalzahl als Text? | Plan minus Ist, negativ bei Überschreitung |
| `state` | [BudgetState](#budgetstate)? | Ampel, nur bei geplanten Ausgaben |

### BudgetState

Ampel geplanter Ausgaben.

| Wert | Bedeutung |
|---|---|
| `ok` | unter 90 Prozent des Plans |
| `warning` | ab 90 Prozent |
| `over` | über dem Plan |

### ReportYearOut

Ein Geschäftsjahr zur Auswahl.

| Feld | Typ | Bedeutung |
|---|---|---|
| `closed` | Boolean | ob es abgeschlossen ist |
| `ends_on` | Datum | letzter Tag |
| `id` | UUID | Id |
| `name` | Text | Name |
| `starts_on` | Datum | erster Tag |

### AnnualReportOut

Der Kassenbericht eines Geschäftsjahrs (#703). Antwort von `GET …/accounting/reports/annual`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `closing` | Dezimalzahl als Text | Bestand aller Geldkonten am Ende |
| `cost_centers` | Liste von [ReportCenterOut](#reportcenterout) | Kostenstellen mit Einnahmen oder Ausgaben in einem der beiden Jahre |
| `drafts` | Zahl | Entwürfe mit einem Tag im Jahr, sie zählen noch nicht |
| `ends_on` | Datum | letzter Tag |
| `expenses` | [ReportSideOut](#reportsideout) | Ausgaben |
| `fiscal_year_id` | UUID | Geschäftsjahr |
| `fiscal_year_name` | Text | sein Name |
| `income` | [ReportSideOut](#reportsideout) | Einnahmen |
| `money_accounts` | Liste von [ReportMoneyOut](#reportmoneyout) | Geldkonten mit Bestand oder Bewegung, dazu alle nicht archivierten |
| `opening` | Dezimalzahl als Text | Bestand aller Geldkonten am Anfang |
| `previous_result` | Dezimalzahl als Text? | derselbe Betrag im Vorjahr, `null` ohne Vorjahr |
| `previous_transit` | Dezimalzahl als Text? | derselbe Betrag im Vorjahr, `null` ohne Vorjahr |
| `previous_year_id` | UUID? | Vorjahr, mit dem verglichen wird |
| `previous_year_name` | Text? | sein Name, `null` ohne Vorjahr |
| `provisional` | Boolean | `true`, bis das Geschäftsjahr abgeschlossen ist |
| `result` | Dezimalzahl als Text | Einnahmen minus Ausgaben |
| `starts_on` | Datum | erster Tag |
| `transit` | Dezimalzahl als Text | durchlaufende Posten, weder Einnahme noch Ausgabe |

### ReportMoneyOut

Ein Geldkonto vom ersten bis zum letzten Tag des Jahres.

| Feld | Typ | Bedeutung |
|---|---|---|
| `change` | Dezimalzahl als Text | Eingänge minus Ausgänge, Umbuchungen eingeschlossen |
| `closing` | Dezimalzahl als Text | Bestand am Ende |
| `kind` | [MoneyAccountKind](#moneyaccountkind) | Art |
| `money_account_id` | UUID | Geldkonto |
| `name` | Text | Name |
| `opening` | Dezimalzahl als Text | Bestand am Anfang |

### ReportSideOut

Einnahmen oder Ausgaben im Kassenbericht.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Summe |
| `groups` | Liste von [ReportGroupOut](#reportgroupout) | Kontengruppen in ihrer Reihenfolge, zuletzt die Konten ohne Gruppe |
| `previous` | Dezimalzahl als Text? | derselbe Betrag im Vorjahr, `null` ohne Vorjahr |

### ReportGroupOut

Eine Kontengruppe im Kassenbericht.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Summe |
| `ledger_accounts` | Liste von [ReportAmountOut](#reportamountout) | Sachkonten nach Nummer |
| `ledger_group_id` | UUID? | Kontengruppe, `null` für Konten ohne Gruppe |
| `name` | Text | Name |
| `previous` | Dezimalzahl als Text? | derselbe Betrag im Vorjahr, `null` ohne Vorjahr |

### ReportAmountOut

Ein Sachkonto im Kassenbericht.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Einnahme oder Ausgabe, eine Rückzahlung mindert sie |
| `ledger_account_id` | UUID | Sachkonto |
| `name` | Text | Name |
| `number` | Text | Nummer |
| `previous` | Dezimalzahl als Text? | derselbe Betrag im Vorjahr, `null` ohne Vorjahr |

### ReportCenterOut

Eine Kostenstelle im Kassenbericht.

| Feld | Typ | Bedeutung |
|---|---|---|
| `code` | Text | Kürzel |
| `cost_center_id` | UUID? | Kostenstelle, `null` für Buchungen ohne |
| `expenses` | Dezimalzahl als Text | Ausgaben |
| `income` | Dezimalzahl als Text | Einnahmen |
| `name` | Text | Name |
| `previous_result` | Dezimalzahl als Text? | derselbe Betrag im Vorjahr, `null` ohne Vorjahr |
| `result` | Dezimalzahl als Text | Einnahmen minus Ausgaben |

### SphereReportOut

Einnahmen und Ausgaben nach steuerlichem Bereich (#703). Antwort von `GET …/accounting/reports/spheres`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `assets` | Dezimalzahl als Text | Teil der Ausgaben für Anschaffungen, die der Steuerberater abschreibt |
| `commercial_limit` | [CommercialLimitOut](#commerciallimitout)? | Besteuerungsgrenze, `null` für einen nicht gemeinnützigen Verein |
| `drafts` | Zahl | Entwürfe mit einem Tag im Jahr, sie zählen noch nicht |
| `ends_on` | Datum | letzter Tag |
| `expenses` | Dezimalzahl als Text | alle Ausgaben, brutto |
| `fiscal_year_id` | UUID | Geschäftsjahr |
| `fiscal_year_name` | Text | sein Name |
| `income` | Dezimalzahl als Text | alle Einnahmen, brutto |
| `provisional` | Boolean | `true`, bis das Geschäftsjahr abgeschlossen ist |
| `result` | Dezimalzahl als Text | Einnahmen minus Ausgaben |
| `reversals` | Zahl | Stornos des Jahres, die Einnahmen oder Ausgaben eines anderen Jahres zurücknehmen; sie ändern die Zahlen dieses Jahres |
| `spheres` | Liste von [SphereOut](#sphereout) | die vier Bereiche, auch leere, danach Zeilen ohne Bereich, falls es welche gibt |
| `starts_on` | Datum | erster Tag |
| `transit` | Dezimalzahl als Text | durchlaufende Posten, weder Einnahme noch Ausgabe |

### SphereOut

Ein steuerlicher Bereich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `expenses` | Dezimalzahl als Text | Ausgaben |
| `income` | Dezimalzahl als Text | Einnahmen |
| `ledger_accounts` | Liste von [SphereAmountOut](#sphereamountout) | Sachkonten, Einnahmen zuerst |
| `name` | Text | Name |
| `result` | Dezimalzahl als Text | Einnahmen minus Ausgaben |
| `sphere` | [Sphere](#sphere)? | Bereich, `null` für Zeilen ohne, etwa Umsatzsteuer an das Finanzamt |

### SphereAmountOut

Ein Sachkonto in einem Bereich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Betrag in diesem Bereich |
| `direction` | [EntryDirection](#entrydirection) | `in` für Einnahmen, `out` für Ausgaben |
| `ledger_account_id` | UUID | Sachkonto |
| `name` | Text | Name |
| `number` | Text | Nummer |

### CommercialLimitOut

Die Besteuerungsgrenze nach § 64 Abs. 3 AO neben den Einnahmen des wirtschaftlichen Geschäftsbetriebs.

| Feld | Typ | Bedeutung |
|---|---|---|
| `income` | Dezimalzahl als Text | Einnahmen des Bereichs `commercial` mit Umsatzsteuer |
| `limit` | Dezimalzahl als Text | Grenze: 45.000 € bis 2025, 50.000 € ab 2026 |
| `percent` | Zahl | erreichte ganze Prozent, abgerundet |
| `rest` | Dezimalzahl als Text | Grenze ohne die Einnahmen, negativ, wenn sie überschritten ist |
| `source_year` | Zahl | Kalenderjahr, dessen Grenze verwendet wird; weicht ab, solange Tutti die des Jahres nicht kennt |
| `state` | [LimitState](#limitstate) | Stand |
| `year` | Zahl | Kalenderjahr, in dem das Geschäftsjahr endet |

### LimitState

Wie nah die Einnahmen der Besteuerungsgrenze sind.

| Wert | Bedeutung |
|---|---|
| `ok` | unter 80 Prozent |
| `warning` | ab 80 Prozent bis zur Grenze selbst |
| `exceeded` | über der Grenze, der ganze Geschäftsbetrieb ist steuerpflichtig |

### AccountingSyncOut

Antwort von `GET /g/{slug}/accounting/sync` (#706).

| Feld | Typ | Bedeutung |
|---|---|---|
| `cursor` | Text | Undurchsichtiger Cursor für den nächsten Aufruf als `since`. Die App speichert ihn erst, wenn sie die Seite übernommen hat |
| `has_more` | Boolean | Es folgt sofort eine weitere Seite |
| `full` | Boolean | Die Antwort gehört zu einem vollständigen Abgleich. Nach dessen letzter Seite löscht die App alles, was er nicht genannt hat |
| `fiscal_years` | Liste von [SyncFiscalYearOut](#syncfiscalyearout) | Neue oder geänderte Geschäftsjahre |
| `ledger_groups` | Liste von [SyncLedgerGroupOut](#syncledgergroupout) | Neue oder geänderte Kontengruppen |
| `ledger_accounts` | Liste von [SyncLedgerAccountOut](#syncledgeraccountout) | Neue oder geänderte Sachkonten |
| `money_accounts` | Liste von [SyncMoneyAccountOut](#syncmoneyaccountout) | Neue oder geänderte Geldkonten |
| `cost_centers` | Liste von [SyncCostCenterOut](#synccostcenterout) | Neue oder geänderte Kostenstellen |
| `documents` | Liste von [SyncDocumentOut](#syncdocumentout) | Neue oder geänderte Belege |
| `entries` | Liste von [SyncEntryOut](#syncentryout) | Neue oder geänderte Buchungen |
| `proposals` | Liste von [SyncProposalOut](#syncproposalout) | Neue oder geänderte Vorschläge |
| `expenses` | Liste von [SyncExpenseOut](#syncexpenseout) | Neue oder geänderte Auslagen |
| `deleted` | Liste von [DeletedOut](#deletedout) | Was gelöscht wurde; Zeilen einer Buchung stehen nicht einzeln da |

### SyncFiscalYearOut

Ein Geschäftsjahr im Abgleich der Buchhaltung, mit dem, was die App für Bestände und den Rest des Budgets braucht (#1064). Wie [FiscalYearOut](#fiscalyearout), dazu `opening_balances` und `budget_lines`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `budget_lines` | Liste von [SyncBudgetLineOut](#syncbudgetlineout) | Alle Planwerte des Jahres |
| `closed_at` | Zeitpunkt? | wann es abgeschlossen wurde, `null`, solange es offen ist |
| `ends_on` | Datum | letzter Tag |
| `id` | UUID | Id |
| `last_number` | Zahl | letzte vergebene Belegnummer, `0` vor der ersten |
| `name` | Text | Name und erster Teil der Belegnummern, `2027` oder `2027-28` |
| `opening_balances` | Liste von [SyncOpeningBalanceOut](#syncopeningbalanceout) | Alle Anfangsbestände des Jahres, ein Geldkonto ohne fehlt |
| `retain_until` | Datum | letzter Tag, an dem seine Daten aufbewahrt werden müssen |
| `starts_on` | Datum | erster Tag |
| `status` | [FiscalYearStatus](#fiscalyearstatus) | Stand |

### SyncOpeningBalanceOut

Was ein Geldkonto am Anfang des Geschäftsjahres hatte.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Betrag in Euro, darf negativ sein |
| `money_account_id` | UUID | Geldkonto |

### SyncBudgetLineOut

Ein Planwert für das ganze Geschäftsjahr, für ein Sachkonto oder eine Kontengruppe.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | geplanter Betrag |
| `cost_center_id` | UUID? | Kostenstelle, `null` für Buchungen ohne |
| `id` | UUID | Id |
| `ledger_account_id` | UUID? | Sachkonto, `null` bei einem Planwert für eine Gruppe |
| `ledger_group_id` | UUID? | Kontengruppe, `null` bei einem Planwert für ein Sachkonto |
| `note` | Text? | Notiz |

### SyncLedgerGroupOut

Eine Kontengruppe, wie die App sie offline hält.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `name` | Text | Name |
| `direction` | [EntryDirection](#entrydirection) | `in` für Einnahmen, `out` für Ausgaben |
| `position` | Zahl | Platz unter den Gruppen ihrer Richtung ab 1 |

### SyncLedgerAccountOut

Ein Sachkonto, wie die App es offline hält.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `number` | Text | Kontonummer |
| `name` | Text | Name |
| `kind` | [LedgerKind](#ledgerkind) | Art |
| `sphere` | [Sphere](#sphere)? | üblicher Steuerbereich |
| `default_tax_key` | [TaxKey](#taxkey)? | üblicher Steuerschlüssel |
| `ledger_group_id` | UUID? | Kontengruppe |
| `archived` | Boolean | wird nicht mehr angeboten |

### SyncMoneyAccountOut

Ein Geldkonto, wie die App es offline hält, ohne seine IBAN.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `name` | Text | Name |
| `kind` | [MoneyAccountKind](#moneyaccountkind) | Art |
| `ledger_account_id` | UUID | sein Sachkonto |
| `archived` | Boolean | wird nicht mehr angeboten |

### SyncCostCenterOut

Eine Kostenstelle, wie die App sie offline hält.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `name` | Text | Name, bei einer Gruppe oder einem Projekt der Stand der letzten Änderung |
| `code` | Text | Kürzel |
| `kind` | [CostCenterKind](#costcenterkind) | Art |
| `group_id` | UUID? | Gruppe, `null` bei anderen Arten oder wenn sie gelöscht ist |
| `project_id` | UUID? | Projekt, `null` bei anderen Arten oder wenn es gelöscht ist |
| `archived` | Boolean | wird nicht mehr angeboten |

### SyncDocumentOut

Was über einen Beleg bekannt ist, wie die App es offline hält. Zu welchen Buchungen er gehört, steht in deren `document_ids`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `filename` | Text | Dateiname; bei einem Kontoauszug immer `Kontoauszug` mit seiner Endung, weil Banken die Datei nach der Kontonummer benennen |
| `content_type` | Text | Dateityp |
| `size_bytes` | Zahl | Größe in Byte |
| `sha256` | Text | Prüfsumme; daran erkennt die App, ob sie die Datei schon hat |
| `kind` | [AccountingDocumentKind](#accountingdocumentkind) | Art |
| `document_date` | Datum? | Datum auf dem Beleg |
| `amount` | Dezimalzahl als Text? | Betrag auf dem Beleg |
| `issuer` | Text? | Aussteller |
| `waiting` | Wahrheitswert | Ob der Beleg noch auf eine Buchung wartet, nach derselben Regel wie `unlinked=true` in `GET …/accounting/documents`: Keine Buchung, kein Vorschlag, kein eingelesener Kontoauszug und keine Spende nennt ihn (#1461). Fehlt bei älteren Servern |
| `created_at` | Zeitpunkt | Angelegt |
| `updated_at` | Zeitpunkt | Zuletzt geändert |

### SyncEntryOut

Eine Buchung mit ihren Zeilen, wie die App sie offline hält. Ob sie storniert ist, ergibt sich aus der Buchung, die sie in `reversal_of_id` nennt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `number` | Text? | Belegnummer, etwa `2027-0042`; `null` bei einem Entwurf |
| `status` | [EntryStatus](#entrystatus) | Stand |
| `fiscal_year_id` | UUID? | Geschäftsjahr, `null` bei einem Entwurf |
| `booked_on` | Datum | Tag der Zahlung, bestimmt das Geschäftsjahr |
| `document_date` | Datum? | Datum auf dem Beleg |
| `service_date` | Datum? | Tag der Leistung, wenn er vom Belegdatum abweicht |
| `document_number` | Text? | eigene Belegnummer des Vereins |
| `external_reference` | Text? | Rechnungsnummer des Ausstellers |
| `counterparty` | Text? | Zahlungspartner |
| `text` | Text? | Buchungstext |
| `direction` | [EntryDirection](#entrydirection) | Einnahme, Ausgabe oder Umbuchung |
| `amount` | Dezimalzahl als Text | Betrag in Euro, positiv; nur eine Stornobuchung ist negativ |
| `money_account_id` | UUID | Geldkonto |
| `transfer_money_account_id` | UUID? | Ziel einer Umbuchung |
| `no_document_reason` | Text? | warum es keinen Beleg gibt |
| `lines` | Liste von [SyncEntryLineOut](#syncentrylineout) | Aufteilung, leer bei einer Umbuchung |
| `document_ids` | Liste von UUID | ihre Belege |
| `reversal_of_id` | UUID? | Buchung, die diese storniert |
| `booked_at` | Zeitpunkt? | wann gebucht wurde |
| `locked_at` | Zeitpunkt? | wann sie festgeschrieben wurde; ab dann ändert sich nichts mehr |
| `version` | Zahl | zählt jede Änderung, bei der nächsten mitschicken |
| `created_at` | Zeitpunkt | Angelegt |
| `updated_at` | Zeitpunkt | Zuletzt geändert |

### SyncEntryLineOut

Eine Zeile einer Buchung.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `ledger_account_id` | UUID | Sachkonto |
| `cost_center_id` | UUID? | Kostenstelle |
| `sphere` | [Sphere](#sphere)? | Steuerbereich |
| `tax_key` | [TaxKey](#taxkey) | Steuerschlüssel |
| `tax_rate` | Dezimalzahl als Text | Steuersatz in Prozent, wie er am Tag der Leistung galt |
| `amount` | Dezimalzahl als Text | brutto, negativ bei einer einbehaltenen Gebühr |
| `net_amount` | Dezimalzahl als Text | netto |
| `tax_amount` | Dezimalzahl als Text | Steuer, bei `reverse_charge` zusätzlich zum Betrag |
| `text` | Text? | Text der Zeile |

### SyncProposalOut

Ein Vorschlag, wie die App ihn offline hält.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `version` | Zahl | Änderungsnummer, geht mit der Entscheidung zurück |
| `status` | [ProposalStatus](#proposalstatus) | Stand |
| `source_kind` | Text | Art des Objekts, `<modul>.<objekt>` |
| `source_id` | UUID | Id des Objekts |
| `group_id` | UUID? | Gruppe des Vereins, die das Geld ausgegeben hat |
| `direction` | [EntryDirection](#entrydirection) | Einnahme oder Ausgabe |
| `amount` | Dezimalzahl als Text | Betrag |
| `occurred_on` | Datum? | Tag des Kaufs, nicht der Zahlung |
| `text` | Text? | Text des Vorschlags |
| `counterparty` | Text? | Zahlungspartner |
| `external_reference` | Text? | Rechnungsnummer |
| `money_account_id` | UUID? | vorgeschlagenes Geldkonto |
| `document_id` | UUID? | Beleg des Kaufs |
| `entry_id` | UUID? | Buchung, die daraus entstanden ist; solange er offen ist, die stornierte, in der er war |
| `lines` | Liste von [SyncProposalLineOut](#syncproposallineout) | womit die Zeilen der Buchung beginnen |
| `reason` | Text? | Grund der Ablehnung |
| `decided_at` | Zeitpunkt? | wann entschieden wurde |
| `created_at` | Zeitpunkt | Angelegt |
| `updated_at` | Zeitpunkt | Zuletzt geändert |

### SyncProposalLineOut

Eine Zeile eines Vorschlags. Alles außer dem Betrag kann fehlen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `ledger_account_id` | UUID? | Sachkonto |
| `cost_center_id` | UUID? | Kostenstelle |
| `sphere` | [Sphere](#sphere)? | Steuerbereich |
| `tax_key` | [TaxKey](#taxkey)? | Steuerschlüssel |
| `amount` | Dezimalzahl als Text | Betrag |
| `text` | Text? | Text der Zeile |

### SyncExpenseOut

Eine Auslage, wie die App des Kassiers sie offline hält, ohne Bankdaten.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `client_id` | UUID? | Id, die die App beim Erfassen vergeben hat, `null` für eine Auslage aus dem Web |
| `number` | Text | Nummer, etwa `AL-00017` |
| `version` | Zahl | Änderungsnummer, geht mit einer Änderung zurück, ein anderer Stand ist ein `409` |
| `status` | [ExpenseStatus](#expensestatus) | Stand |
| `amount` | Dezimalzahl als Text | Betrag |
| `spent_on` | Datum | Tag auf dem Beleg |
| `purpose` | Text? | wofür das Geld ausgegeben wurde |
| `cost_center_id` | UUID? | Gruppe oder Projekt, wofür sie war |
| `donate` | Boolean | das Mitglied verzichtet auf das Geld und spendet es |
| `filename` | Text | Dateiname des Belegs |
| `content_type` | Text | `application/pdf`, `image/jpeg` oder `image/png` |
| `size_bytes` | Zahl | Größe des Belegs in Byte |
| `question` | Text? | letzte Rückfrage des Kassiers |
| `answer` | Text? | Antwort des Mitglieds darauf, `null`, solange sie fehlt |
| `reason` | Text? | Grund der Ablehnung |
| `approved_at` | Zeitpunkt? | wann sie freigegeben wurde |
| `done_at` | Zeitpunkt? | wann sie erstattet, abgelehnt oder gespendet wurde |
| `created_at` | Zeitpunkt | Eingereicht |
| `updated_at` | Zeitpunkt | Zuletzt geändert |
| `member_name` | Text | wer sie eingereicht hat |
| `ledger_account_id` | UUID? | worauf sie gebucht wird, sobald sie freigegeben ist |
| `second_approved_at` | Zeitpunkt? | wann die zweite Freigabe kam |
| `payment_id` | UUID? | Zahlungsdatei, in der sie ist oder war |

### MyExpensesSyncOut

Antwort von `GET /g/{slug}/accounting/my-expenses/sync` (#706).

| Feld | Typ | Bedeutung |
|---|---|---|
| `cursor` | Text | Undurchsichtiger Cursor für den nächsten Aufruf als `since`. Die App speichert ihn erst, wenn sie die Seite übernommen hat |
| `has_more` | Boolean | Es folgt sofort eine weitere Seite |
| `full` | Boolean | Die Antwort gehört zu einem vollständigen Abgleich. Nach dessen letzter Seite löscht die App alles, was er nicht genannt hat |
| `expenses` | Liste von [SyncMyExpenseOut](#syncmyexpenseout) | Neue oder geänderte eigene Auslagen |
| `deleted` | Liste von [DeletedOut](#deletedout) | Gelöschte eigene Auslagen |

### SyncMyExpenseOut

Eine eigene Auslage, wie die App sie offline hält, ohne Bankdaten.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `client_id` | UUID? | Id, die die App beim Erfassen vergeben hat, `null` für eine Auslage aus dem Web |
| `number` | Text | Nummer, etwa `AL-00017` |
| `version` | Zahl | Änderungsnummer, geht mit einer Änderung zurück, ein anderer Stand ist ein `409` |
| `status` | [ExpenseStatus](#expensestatus) | Stand |
| `amount` | Dezimalzahl als Text | Betrag |
| `spent_on` | Datum | Tag auf dem Beleg |
| `purpose` | Text? | wofür das Geld ausgegeben wurde |
| `cost_center_id` | UUID? | Gruppe oder Projekt, wofür sie war |
| `donate` | Boolean | das Mitglied verzichtet auf das Geld und spendet es |
| `filename` | Text | Dateiname des Belegs |
| `content_type` | Text | `application/pdf`, `image/jpeg` oder `image/png` |
| `size_bytes` | Zahl | Größe des Belegs in Byte |
| `question` | Text? | letzte Rückfrage des Kassiers |
| `answer` | Text? | Antwort des Mitglieds darauf, `null`, solange sie fehlt |
| `reason` | Text? | Grund der Ablehnung |
| `approved_at` | Zeitpunkt? | wann sie freigegeben wurde |
| `done_at` | Zeitpunkt? | wann sie erstattet, abgelehnt oder gespendet wurde |
| `created_at` | Zeitpunkt | Eingereicht |
| `updated_at` | Zeitpunkt | Zuletzt geändert |
| `cost_center_name` | Text? | ihr Name beim letzten Ändern der Auslage, `null` ohne oder wenn das Mitglied das Projekt nicht sehen darf |

### AccountingOverviewOut

Zahlen der Startseite und was zu tun ist. Antwort von `GET …/accounting/overview`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `balances` | Liste von [MoneyBalanceOut](#moneybalanceout) | Geldkonten, archivierte nur, solange Geld darauf liegt oder für einen späteren Tag gebucht ist |
| `budget_rest` | Dezimalzahl als Text? | Rest der geplanten Ausgaben dieses Jahres, negativ bei Überschreitung, `null` ohne Plan |
| `commercial_limit` | [CommercialLimitOut](#commerciallimitout)? | Besteuerungsgrenze, `null` vor der Einrichtung und für einen nicht gemeinnützigen Verein |
| `expired_fiscal_years` | Liste von Text | Namen der Geschäftsjahre, deren Aufbewahrungsfrist abgelaufen ist |
| `fiscal_year_id` | UUID? | Geschäftsjahr von heute, sonst das neueste; `null` vor der Einrichtung |
| `fiscal_year_name` | Text | Name des Geschäftsjahrs, leer vor der Einrichtung |
| `integrity_ok` | Boolean | `false`, wenn eine Prüfung Protokoll, festgeschriebene Buchungen oder Belege verändert fand |
| `locked_until` | Datum? | letzter festgeschriebener Tag, `null`, solange nichts festgeschrieben ist |
| `locking_overdue_since` | Datum? | erster Tag des ältesten offenen Monats mit Buchungen, der seit über 60 Tagen vorbei ist |
| `sums` | [EntrySumsOut](#entrysumsout) | gebucht in diesem Geschäftsjahr |
| `tasks` | Liste von [AccountingTaskOut](#accountingtaskout) | was zu tun ist, das Dringendste zuerst, ohne Punkte mit 0 |
| `total_balance` | Dezimalzahl als Text | Summe aller `balance`, bis einschließlich heute |
| `total_upcoming` | Dezimalzahl als Text | Summe aller `upcoming` |

### AccountingTaskOut

Etwas, das in den Büchern wartet.

| Feld | Typ | Bedeutung |
|---|---|---|
| `count` | Zahl | wie viele |
| `kind` | [TaskKind](#taskkind) | was |
| `path` | Text | Seite mit genau diesen Einträgen, unter der Adresse der Instanz |

### TaskKind

Was in den Büchern warten kann, in der Reihenfolge der Startseite.

| Wert | Bedeutung |
|---|---|
| `audit_questions` | Rückfragen der Kassenprüfer, nur mit `buchhaltung.buchen` |
| `audit_answers` | Antworten auf Rückfragen, nur für einen Kassenprüfer der laufenden Prüfung |
| `open_expenses` | Auslagen, die auf eine Freigabe oder auf eine Antwort des Mitglieds warten |
| `expenses_to_pay` | freigegebene Auslagen, die noch auszuzahlen sind |
| `open_proposals` | offene Vorschläge |
| `changed_proposals` | gebuchte Vorschläge, deren Kauf sich danach geändert hat |
| `open_bank_transactions` | Umsätze der Bank ohne Buchung |
| `unlinked_documents` | Belege ohne Buchung, ohne die von Vorschlägen |
| `drafts` | Entwürfe, die noch zu buchen sind |
| `entries_without_document` | ohne Beleg gebucht, solange sich einer ergänzen lässt |
| `blocked_recurring_entries` | wiederkehrende Buchungen, für deren Termin kein Entwurf entstehen konnte |
| `overdue_months` | Monate mit Buchungen, die seit über 60 Tagen vorbei und nicht festgeschrieben sind |

### AccountingSearchOut

Treffer der Suche über die Bücher, je Art die neuesten zuerst. Antwort von `GET …/accounting/search`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount_from` | Dezimalzahl als Text? | kleinster gesuchter Betrag, `null`, wenn `q` kein Betrag ist |
| `amount_to` | Dezimalzahl als Text? | größter gesuchter Betrag, bei einem genauen derselbe |
| `documents` | Liste von [AccountingDocumentOut](#accountingdocumentout) | Belege |
| `documents_total` | Zahl | Belege insgesamt |
| `donations` | Liste von [DonationOut](#donationout) | Spenden |
| `donations_total` | Zahl | Spenden insgesamt |
| `entries` | Liste von [AccountingEntryOut](#accountingentryout) | Buchungen |
| `entries_total` | Zahl | Buchungen insgesamt |

### DocumentEntryOut

Eine Buchung, zu der ein Beleg gehört.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Betrag in Euro |
| `booked_on` | Datum | Tag der Zahlung |
| `id` | UUID | Id |
| `number` | Text? | Belegnummer, `null` bei einem Entwurf |
| `status` | [EntryStatus](#entrystatus) | Stand |
| `text` | Text? | Buchungstext |

### AccountingDocumentOut

Ein Beleg. Antwort der Routen `…/accounting/documents`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text? | Betrag auf dem Beleg, `null` ohne |
| `bank_import_id` | UUID? | eingelesener Kontoauszug, dessen Datei er ist, sonst `null` |
| `content_type` | Text | `application/pdf`, `image/jpeg` oder `image/png`, bei einem Kontoauszug `application/xml`, `application/zip` oder `text/csv` |
| `created_at` | Zeitpunkt | Hochgeladen |
| `document_date` | Datum? | Datum auf dem Beleg, `null` ohne |
| `entries` | Liste von [DocumentEntryOut](#documententryout) | Buchungen, zu denen er gehört; leer, solange er im Eingang wartet |
| `file_error_at` | Zeitpunkt? | wann eine Prüfung die Datei vermisst oder verändert fand, `null`, wenn alles stimmt |
| `filename` | Text | Dateiname |
| `from_other_module` | Boolean | die Datei liegt in einem anderen Modul und wurde nicht kopiert |
| `id` | UUID | Id |
| `issuer` | Text? | Aussteller, höchstens 200 Zeichen |
| `kind` | [AccountingDocumentKind](#accountingdocumentkind) | Art |
| `sha256` | Text | Prüfsumme der Datei |
| `size_bytes` | Zahl | Größe in Bytes |
| `updated_at` | Zeitpunkt | Zuletzt geändert |

### UploadedDocumentOut

Antwort von `POST …/accounting/documents`: der neue Beleg wie in [AccountingDocumentOut](#accountingdocumentout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text? | Betrag auf dem Beleg, `null` ohne |
| `bank_import_id` | UUID? | eingelesener Kontoauszug, dessen Datei er ist, sonst `null` |
| `content_type` | Text | `application/pdf`, `image/jpeg` oder `image/png`, bei einem Kontoauszug `application/xml`, `application/zip` oder `text/csv` |
| `created_at` | Zeitpunkt | Hochgeladen |
| `document_date` | Datum? | Datum auf dem Beleg, `null` ohne |
| `duplicate_of_id` | UUID? | ein anderer Beleg mit genau derselben Datei, vermutlich doppelt hochgeladen; sonst `null` |
| `entries` | Liste von [DocumentEntryOut](#documententryout) | Buchungen, zu denen er gehört; leer, solange er im Eingang wartet |
| `file_error_at` | Zeitpunkt? | wann eine Prüfung die Datei vermisst oder verändert fand, `null`, wenn alles stimmt |
| `filename` | Text | Dateiname |
| `from_other_module` | Boolean | die Datei liegt in einem anderen Modul und wurde nicht kopiert |
| `id` | UUID | Id |
| `issuer` | Text? | Aussteller, höchstens 200 Zeichen |
| `kind` | [AccountingDocumentKind](#accountingdocumentkind) | Art |
| `sha256` | Text | Prüfsumme der Datei |
| `size_bytes` | Zahl | Größe in Bytes |
| `updated_at` | Zeitpunkt | Zuletzt geändert |

### AccountingDocumentsOut

Eine Seite der Belege. Antwort von `GET …/accounting/documents`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [AccountingDocumentOut](#accountingdocumentout) | Belege, der neueste zuerst |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### AccountingDocumentPatch

Body von `PATCH …/accounting/documents/{accounting_document_id}`. Ausgelassene Felder bleiben, `null` leert `document_date` und `amount`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text? | Betrag in Euro, größer als 0, zwei Nachkommastellen |
| `document_date` | Datum? | Datum auf dem Beleg |
| `issuer` | Text? | Aussteller, höchstens 200 Zeichen |
| `kind` | [AccountingDocumentKind](#accountingdocumentkind) | Art |

### BankEntryOut

Eine Buchung in Kurzform neben einem Umsatz.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Wirkung auf das Geldkonto des Umsatzes, negativ, wenn Geld abging |
| `booked_on` | Datum | Tag der Zahlung |
| `counterparty` | Text? | Zahlungspartner |
| `id` | UUID | Id |
| `number` | Text? | Belegnummer, `null` bei einem Entwurf |
| `status` | [EntryStatus](#entrystatus) | Stand |
| `text` | Text? | Buchungstext |

### BankProposalOut

Ein Vorschlag eines anderen Moduls in Kurzform.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Betrag in Euro, positiv |
| `counterparty` | Text? | Zahlungspartner |
| `direction` | [EntryDirection](#entrydirection) | Einnahme oder Ausgabe |
| `id` | UUID | Id, mit der neuen Buchung als `proposal_id` schicken |
| `occurred_on` | Datum? | Tag des Vorgangs, `null` ohne |
| `source_kind` | Text | Art des Objekts, aus dem er kommt, `<modul>.<objekt>` |
| `text` | Text? | Text |

### BankSuggestionOut

Was zu einem Umsatz gehören könnte: eine Buchung oder ein Vorschlag, nie beides.

| Feld | Typ | Bedeutung |
|---|---|---|
| `entry` | [BankEntryOut](#bankentryout)? | Buchung, sonst `null` |
| `level` | [SuggestionLevel](#suggestionlevel) | wie sicher |
| `proposal` | [BankProposalOut](#bankproposalout)? | Vorschlag, sonst `null` |
| `score` | Zahl | 0 bis 99 |

### BankTransactionBriefOut

Ein Umsatz in Kurzform.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | negativ, wenn Geld abging |
| `booked_on` | Datum | Buchungstag |
| `counterparty` | Text? | Name der Gegenseite laut Bank |
| `id` | UUID | Id |
| `purpose` | Text? | Verwendungszweck |

### BankTransactionOut

Ein Umsatz eines Geldkontos, wie ihn die Bank gemeldet hat; er ändert sich nie.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | negativ, wenn Geld abging |
| `booked_on` | Datum | Buchungstag |
| `booking_text` | Text? | Art des Umsatzes in den Worten der Bank |
| `counterparty` | Text? | Name der Gegenseite laut Bank |
| `entries` | Liste von [BankEntryOut](#bankentryout) | Buchungen, denen er zugeordnet ist |
| `fee` | Dezimalzahl als Text? | Gebühr, die im Betrag steckt, negativ, wenn sie einbehalten wurde (PayPal); sonst `null` |
| `iban_hint` | Text? | Land und letzte vier Ziffern der IBAN der Gegenseite, `null` ohne |
| `id` | UUID | Id |
| `import_id` | UUID | Kontoauszug, mit dem er zuerst kam |
| `money_account_id` | UUID | Geldkonto |
| `money_account_name` | Text | Name des Geldkontos |
| `purpose` | Text? | Verwendungszweck |
| `reference` | Text? | Referenz der Bank, `null` ohne |
| `status` | [BankTransactionStatus](#banktransactionstatus) | Stand |
| `suggestions` | Liste von [BankSuggestionOut](#banksuggestionout) | höchstens fünf, der beste zuerst; leer, sobald er zugeordnet ist |
| `value_date` | Datum? | Wertstellung, `null` ohne |

### BankTransactionsOut

Eine Seite der Umsätze. Antwort von `GET …/accounting/bank-transactions`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |
| `items` | Liste von [BankTransactionOut](#banktransactionout) | Umsätze, der neueste zuerst |

### ProposalSourceOut

Das Objekt, aus dem ein Vorschlag kommt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `exists` | Boolean | `false`, wenn es gelöscht ist |
| `group_id` | UUID? | Gruppe des Vereins, die das Geld ausgegeben hat, `null`, wenn sie gelöscht ist |
| `group_name` | Text | ihr Name |
| `id` | UUID | Id des Objekts |
| `kind` | Text | `noten.score_set`, `inventar.item`, `inventar.maintenance`, `organisation.cash_register` oder `buchhaltung.expense`; weitere können dazukommen |
| `path` | Text? | seine Seite auf diesem Server; `null`, wenn es weg ist oder man sie nicht öffnen darf |
| `topic` | [ProposalTopic](#proposaltopic)? | Anlass, `null` bei einer unbekannten Art |

### ProposalLineOut

Eine Zeile, mit der die Buchung beginnt. Außer dem Betrag darf alles fehlen. Eine Kasse (#698) bringt je Art von Einnahmen eine mit eigenem Steuerschlüssel mit, dazu jede Ausgabe mit negativem Betrag.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Betrag in Euro |
| `cost_center_code` | Text? | Kürzel der Kostenstelle, `null` ohne |
| `cost_center_id` | UUID? | Kostenstelle, in der Regel die der Gruppe |
| `cost_center_name` | Text? | ihr Name |
| `ledger_account_id` | UUID? | Sachkonto zum Anlass, siehe `…/setup/proposal-accounts` |
| `ledger_account_name` | Text | sein Name |
| `ledger_account_number` | Text | seine Nummer |
| `sphere` | [Sphere](#sphere)? | `null` für den üblichen Bereich des Kontos |
| `tax_key` | [TaxKey](#taxkey)? | `null` für den üblichen Steuerschlüssel des Kontos |
| `text` | Text? | Text der Zeile |

### ProposalEntryOut

Eine Buchung in Kurzform neben einem Vorschlag.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Betrag in Euro |
| `booked_on` | Datum | Tag der Zahlung |
| `counterparty` | Text? | Zahlungspartner |
| `id` | UUID | Id |
| `number` | Text? | Belegnummer, `null` bei einem Entwurf |
| `status` | [EntryStatus](#entrystatus) | Stand |
| `text` | Text? | Buchungstext |

### ProposalPaymentOut

Ein offener Umsatz der Bank über den Betrag eines Vorschlags.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | negativ, wenn Geld abging |
| `bank_transaction_id` | UUID | Id, mit der neuen Buchung in `bank_transaction_ids` schicken |
| `booked_on` | Datum | Buchungstag |
| `counterparty` | Text? | Name der Gegenseite laut Bank |
| `level` | [SuggestionLevel](#suggestionlevel) | wie gut er passt |
| `money_account_id` | UUID | Geldkonto |
| `money_account_name` | Text | sein Name |
| `purpose` | Text? | Verwendungszweck |
| `score` | Zahl | dasselbe als Zahl von 0 bis 99 |

### ProposalOut

Ein Kauf, eine Reparatur oder eine Kassenabrechnung, die gebucht werden soll. Antwort der Routen `…/accounting/proposals/{accounting_proposal_id}`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Betrag in Euro, positiv |
| `counterparty` | Text? | Händler oder Werkstatt |
| `created_at` | Zeitpunkt | Angelegt |
| `decided_at` | Zeitpunkt? | wann zuletzt entschieden wurde |
| `decided_by_name` | Text? | wer entschieden hat; `null` davor und nach dem Löschen des Benutzers |
| `direction` | [EntryDirection](#entrydirection) | Einnahme oder Ausgabe |
| `document` | [EntryDocumentOut](#entrydocumentout)? | Beleg des Kaufs, `null` ohne |
| `entry` | [ProposalEntryOut](#proposalentryout)? | Buchung daraus; bei einem offenen Vorschlag die stornierte, in der er war |
| `external_reference` | Text? | Rechnungsnummer |
| `id` | UUID | Id, mit der neuen Buchung als `proposal_id` schicken |
| `lines` | Liste von [ProposalLineOut](#proposallineout) | Aufteilung, mit der die Buchung beginnt |
| `may_be_asset` | Boolean | `true` bei einem Rechnungsbetrag über 800 €: Der Kauf muss vielleicht abgeschrieben werden (Grenze netto, der Steueranteil ist nicht bekannt). Nur ein Hinweis |
| `money_account_id` | UUID? | Geldkonto, wenn es feststeht (bei einer Kasse, #698), sonst `null` |
| `occurred_on` | Datum? | Tag des Kaufs, nicht der Zahlung; bei einer Kasse der Tag des Endstands |
| `payments` | Liste von [ProposalPaymentOut](#proposalpaymentout) | höchstens fünf, der beste zuerst; leer, wenn er nicht offen ist |
| `reason` | Text? | Grund der Ablehnung, sonst `null` |
| `source` | [ProposalSourceOut](#proposalsourceout) | woher er kommt |
| `status` | [ProposalStatus](#proposalstatus) | Stand |
| `text` | Text? | Text für die Buchung |
| `updated_at` | Zeitpunkt | Zuletzt geändert |
| `version` | Zahl | zählt jede Änderung, bei der Entscheidung mitschicken |

### ProposalsOut

Eine Seite der Vorschläge. Antwort von `GET …/accounting/proposals`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [ProposalOut](#proposalout) | geänderte zuerst, dann die neuesten Käufe |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### ProposalRejectIn

Body von `POST …/accounting/proposals/{accounting_proposal_id}/reject`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `reason` | Text | Pflicht: Grund, höchstens 200 Zeichen |
| `version` | Zahl? | `version`, die der Client gesehen hat; hat sich der Vorschlag seitdem geändert, kommt `409`; ohne Angabe wird nicht geprüft |

### ProposalConfirmIn

Body von `POST …/accounting/proposals/{accounting_proposal_id}/confirm`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `attach_document` | Boolean | `true` hängt den heutigen Beleg des Kaufs an die Buchung, Standard `false` |
| `version` | Zahl? | `version`, die der Client gesehen hat; hat sich der Vorschlag seitdem geändert, kommt `409`; ohne Angabe wird nicht geprüft |

### ProposalLinkIn

Body von `POST …/accounting/proposals/{accounting_proposal_id}/link`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `entry_id` | UUID | Pflicht: vorhandene Buchung oder Entwurf des Vereins |
| `version` | Zahl? | `version`, die der Client gesehen hat; hat sich der Vorschlag seitdem geändert, kommt `409`; ohne Angabe wird nicht geprüft |

### CatchUpIn

Body von `POST …/accounting/proposals/catch-up`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `ends_on` | Datum | Pflicht: letzter Tag |
| `starts_on` | Datum | Pflicht: erster Tag |
| `dry_run` | Boolean | `true` zeigt nur, was entstehen würde, und speichert nichts, Standard `false` (#707) |

### CaughtUpOut

Ein Vorschlag, den das Nachholen angelegt, geändert oder zurückgenommen hat.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Betrag |
| `counterparty` | Text? | Händler oder `null` |
| `direction` | [EntryDirection](#entrydirection) | `in` oder `out` |
| `occurred_on` | Datum? | Tag des Kaufs |
| `status` | [ProposalStatus](#proposalstatus) | Stand, `changed` bei einem schon gebuchten Vorschlag, dessen Buchung sich jemand ansehen muss |
| `text` | Text? | was gekauft wurde |

### CatchUpOut

Antwort von `POST …/accounting/proposals/catch-up`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `created` | Zahl | neue Vorschläge |
| `skipped` | Zahl | Käufe, deren Tag in keinem offenen Geschäftsjahr liegt |
| `left` | Zahl | Käufe über die 500 eines Aufrufs hinaus, denselben Body noch einmal schicken |
| `failed` | Zahl | Käufe, bei denen Vorschlagen oder Abgleichen scheiterte, später noch einmal versuchen |
| `proposals` | Liste von [CaughtUpOut](#caughtupout) | die neuen Vorschläge, der älteste zuerst |
| `updated` | Liste von [CaughtUpOut](#caughtupout) | vorhandene Vorschläge, die sich mit ihrem Kauf geändert haben, mit den neuen Werten. Ein gebuchter, dessen Kauf es nicht mehr gibt, steht hier als `changed` |
| `removed` | Liste von [CaughtUpOut](#caughtupout) | zurückgenommene Vorschläge, weil es den Kauf nicht mehr gibt oder er nichts mehr kostet |

### SourceStatusOut

Was aus einem Kauf geworden ist.

| Feld | Typ | Bedeutung |
|---|---|---|
| `booked_on` | Datum? | Tag der Zahlung, nur bei `booked` |
| `entry_id` | UUID? | Buchung, nur mit `buchhaltung.lesen` |
| `missing` | [Missing](#missing)? | was für einen Vorschlag fehlt, `null`, wenn nichts fehlt |
| `number` | Text | Belegnummer, nur mit `buchhaltung.lesen`, sonst leer |
| `path` | Text | Seite der Buchung oder des Vorschlags auf diesem Server, nur mit `buchhaltung.lesen` |
| `proposal_id` | UUID? | Vorschlag, nur mit `buchhaltung.lesen` |
| `reason` | Text? | Grund der Ablehnung, nur mit `buchhaltung.lesen` |
| `source_id` | UUID | Id aus der Anfrage |
| `status` | [SourceStatus](#sourcestatus) | Stand |

### ExpenseStatus

Wo eine Auslage steht (#699).

| Wert | Bedeutung |
|---|---|
| `submitted` | eingereicht, der Kassier entscheidet |
| `question` | der Kassier hat eine Rückfrage, das Mitglied antwortet |
| `second_approval` | freigegeben, wegen der Höhe entscheidet noch eine zweite Person |
| `approved` | freigegeben, das Geld fehlt noch |
| `handed_over` | steht in einer Zahlungsdatei |
| `reimbursed` | erstattet, die Buchung ist da |
| `rejected` | abgelehnt |
| `donated` | freigegeben, das Mitglied hat auf das Geld verzichtet |

### DonationKind

Was gespendet wurde (#700).

| Wert | Bedeutung |
|---|---|
| `money` | Geld |
| `in_kind` | eine Sache |
| `expense_waiver` | Verzicht auf die Erstattung einer Auslage |

### DonationOrigin

Woher eine gespendete Sache kommt.

| Wert | Bedeutung |
|---|---|
| `business` | aus einem Betrieb entnommen |
| `private` | aus dem Privatvermögen |
| `unknown` | der Spender hat nichts dazu gesagt |

### DonationState

Was mit einer Spende noch zu tun ist.

| Wert | Bedeutung |
|---|---|
| `unbooked` | Geld ohne gebuchten Eingang |
| `open` | kann bestätigt werden |
| `confirmed` | hat eine gültige Bestätigung |
| `reversed` | bestätigt, aber die Buchung ist storniert oder fehlt |

### DonationReceiptKind

Das amtliche Muster einer Zuwendungsbestätigung.

| Wert | Bedeutung |
|---|---|
| `money` | Geldzuwendung oder Verzicht auf Erstattung |
| `in_kind` | Sachzuwendung |
| `collective` | Sammelbestätigung über mehrere Geldzuwendungen |

### NoticeKind

Der Bescheid des Finanzamts, mit dem ein Verein Spenden bestätigen darf.

| Wert | Bedeutung |
|---|---|
| `exemption` | Freistellungsbescheid |
| `assessment` | Anlage zum Körperschaftsteuerbescheid |
| `statutes` | Feststellung nach § 60a AO |

### ReceiptMail

Wo die E-Mail mit einer Zuwendungsbestätigung steht.

| Wert | Bedeutung |
|---|---|
| `none` | nicht verschickt |
| `queued` | geht in der nächsten Minute hinaus |
| `sent` | verschickt |
| `failed` | nach mehreren Versuchen nicht zugestellt |

### ExpenseTab

Welche Auslagen eine Liste zeigt.

| Wert | Bedeutung |
|---|---|
| `open` | `submitted`, `question` und `second_approval` |
| `pay` | `approved` und `handed_over` |
| `done` | `reimbursed`, `rejected` und `donated` |
| `all` | alle |

### MyExpenseOut

Eine eigene Auslage. Antwort der Routen `…/accounting/my-expenses`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `account_holder` | Text? | Kontoinhaber, `null` für wen die Bankverbindung nichts angeht |
| `amount` | Dezimalzahl als Text | Betrag |
| `answer` | Text? | Antwort des Mitglieds auf `question`, `null`, solange sie fehlt |
| `approved_at` | Zeitpunkt? | wann der Kassier sie freigegeben hat |
| `can_change` | Boolean | ob sie sich noch ändern lässt |
| `can_delete` | Boolean | ob sie sich noch löschen lässt |
| `client_id` | UUID? | Id, die die App beim Einreichen vergeben hat, `null` für eine Auslage aus dem Web |
| `content_type` | Text | `application/pdf`, `image/jpeg` oder `image/png` |
| `cost_center_id` | UUID? | Gruppe oder Projekt, wofür sie war |
| `cost_center_name` | Text? | ihr Name, `null` ohne oder wenn das Mitglied das vom Kassier gewählte Projekt nicht sehen darf |
| `created_at` | Zeitpunkt | Eingereicht |
| `donate` | Boolean | das Mitglied verzichtet auf das Geld und spendet es |
| `done_at` | Zeitpunkt? | wann sie erstattet, abgelehnt oder gespendet wurde |
| `filename` | Text | Dateiname des Belegs |
| `has_iban` | Boolean | ob sie in eine Zahlungsdatei kann |
| `iban` | Text? | ganze IBAN, nur für das Mitglied und mit `buchhaltung.buchen`, nie für einen KI-Assistenten; sonst `null`, auch wenn sie gelöscht ist: bei Ablehnung oder Spende sofort, sonst 90 Tage nach der Erstattung |
| `iban_hint` | Text? | IBAN verkürzt, etwa `DE•• •••• 3000`, `null` ohne |
| `id` | UUID | Id |
| `number` | Text | Nummer, etwa `AL-00017`, auch im Verwendungszweck |
| `paid_on` | Datum? | Tag der Überweisung, sobald sie `reimbursed` ist |
| `purpose` | Text? | wofür das Geld ausgegeben wurde |
| `question` | Text? | letzte Rückfrage des Kassiers |
| `reason` | Text? | Grund der Ablehnung |
| `size_bytes` | Zahl | Größe des Belegs in Byte |
| `spent_on` | Datum | Tag auf dem Beleg |
| `status` | [ExpenseStatus](#expensestatus) | Stand |
| `updated_at` | Zeitpunkt | Zuletzt geändert |
| `version` | Zahl | Änderungsnummer, geht mit einer Änderung zurück, ein anderer Stand ist ein `409` |

### MyExpensesOut

Eine Seite der eigenen Auslagen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [MyExpenseOut](#myexpenseout) | die Auslagen, die neueste zuerst |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### MyExpenseDraftOut

Ein eigener Entwurf einer Auslage (#707). Antwort der Routen `…/accounting/my-expenses/drafts`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text? | Betrag, `null`, solange er fehlt |
| `content_type` | Text? | Typ des Belegs, `null` ohne |
| `cost_center_id` | UUID? | Gruppe oder Projekt, wofür sie war |
| `cost_center_name` | Text? | ihr Name, `null` ohne |
| `created_at` | Zeitpunkt | Angelegt |
| `deleted_on` | Datum | Tag, an dem Tutti den Entwurf löscht, wenn ihn niemand mehr ändert |
| `donate` | Boolean | das Mitglied verzichtet auf das Geld und spendet es |
| `filename` | Text? | Dateiname des Belegs, `null` ohne |
| `id` | UUID | Id, nach dem Einreichen die `client_id` der Auslage |
| `missing` | Liste von Text | was zum Einreichen noch fehlt: `receipt`, `amount`, `spent_on`, `purpose`; leer heißt bereit |
| `purpose` | Text? | wofür das Geld ausgegeben wurde, `null`, solange es fehlt |
| `size_bytes` | Zahl | Größe des Belegs in Byte, 0 ohne |
| `spent_on` | Datum? | Tag auf dem Beleg |
| `updated_at` | Zeitpunkt | Zuletzt geändert |
| `version` | Zahl | Änderungsnummer, geht mit einer Änderung zurück, ein anderer Stand ist ein `409` |

### MyExpenseDraftsOut

Antwort von `GET …/accounting/my-expenses/drafts`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `drafts` | Liste von [MyExpenseDraftOut](#myexpensedraftout) | die Entwürfe, der zuletzt geänderte zuerst |

### ExpenseDraftIn

Body von `POST …/accounting/my-expenses/drafts`. Alles darf fehlen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text? | Betrag, größer als 0 |
| `cost_center_id` | UUID? | Gruppe oder Projekt aus `GET …/my-expenses/cost-centers` |
| `donate` | Boolean | Verzicht auf das Geld, Standard `false` |
| `purpose` | Text? | Zweck, höchstens 200 Zeichen |
| `spent_on` | Datum? | Tag auf dem Beleg, höchstens heute |

### ExpenseDraftPatch

Body von `PATCH …/accounting/my-expenses/drafts/{accounting_expense_draft_id}`. Ausgelassene Felder bleiben unverändert, `null` leert Betrag, Tag und Kostenstelle.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text? | Betrag, größer als 0 |
| `cost_center_id` | UUID? | Gruppe oder Projekt |
| `donate` | Boolean | Verzicht auf das Geld |
| `purpose` | Text? | Zweck, höchstens 200 Zeichen, leer entfernt ihn |
| `spent_on` | Datum? | Tag auf dem Beleg, höchstens heute |
| `version` | Zahl | Stand, den der Client gesehen hat |

### ExpenseDraftSubmitIn

Body von `POST …/accounting/my-expenses/drafts/{accounting_expense_draft_id}/submit`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `account_holder` | Text? | Kontoinhaber, höchstens 70 Zeichen, leer für den Namen des Mitglieds |
| `iban` | Text? | IBAN, leer für die gemerkte |
| `remember` | Boolean | Bankverbindung für das nächste Mal merken, Standard `false` |
| `version` | Zahl? | Stand, den der Client gesehen hat |

### ExpenseCenterOut

Eine Gruppe oder ein Projekt, wofür eine Auslage sein kann.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Kostenstelle |
| `kind` | [CostCenterKind](#costcenterkind) | Art |
| `name` | Text | Name |

### ExpenseCentersOut

Antwort von `GET …/accounting/my-expenses/cost-centers`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `cost_centers` | Liste von [ExpenseCenterOut](#expensecenterout) | was das Mitglied wählen kann |

### PayoutDetailsOut

Die gemerkte Bankverbindung. Antwort von `GET …/accounting/my-expenses/payout-details`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `account_holder` | Text? | Kontoinhaber, `null` ohne |
| `iban_hint` | Text? | IBAN verkürzt, `null` ohne |
| `updated_at` | Zeitpunkt? | wann sie gemerkt wurde, `null` ohne |

### MyExpensePatch

Body von `PATCH …/accounting/my-expenses/{accounting_expense_claim_id}`. Ausgelassene Felder bleiben unverändert.

| Feld | Typ | Bedeutung |
|---|---|---|
| `account_holder` | Text? | Kontoinhaber, höchstens 70 Zeichen |
| `amount` | Dezimalzahl als Text | Betrag, größer als 0 |
| `answer` | Text? | Antwort auf die Rückfrage, höchstens 500 Zeichen, Pflicht bei `question` |
| `cost_center_id` | UUID? | Gruppe oder Projekt, `null` entfernt es |
| `donate` | Boolean | Verzicht auf das Geld |
| `iban` | Text | neue IBAN; ohne das Feld bleibt die gespeicherte |
| `purpose` | Text | Zweck, 1 bis 200 Zeichen |
| `remember` | Boolean | Bankverbindung für das nächste Mal merken, Standard `false` |
| `spent_on` | Datum | Tag auf dem Beleg, höchstens heute |
| `version` | Zahl | Stand, den der Client gesehen hat; hat sich die Auslage seitdem geändert, kommt `409` |

### ExpenseOut

Eine Auslage für den Kassier. Antwort der Routen `…/accounting/expenses`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `account_holder` | Text? | Kontoinhaber, `null` für wen die Bankverbindung nichts angeht |
| `amount` | Dezimalzahl als Text | Betrag |
| `answer` | Text? | Antwort des Mitglieds auf `question`, `null`, solange sie fehlt |
| `approved_at` | Zeitpunkt? | wann der Kassier sie freigegeben hat |
| `approved_by_name` | Text | wer sie freigegeben hat |
| `content_type` | Text | `application/pdf`, `image/jpeg` oder `image/png` |
| `cost_center_id` | UUID? | Gruppe oder Projekt, wofür sie war |
| `cost_center_name` | Text? | ihr Name, `null` ohne |
| `created_at` | Zeitpunkt | Eingereicht |
| `created_by_name` | Text | wer sie eingetragen hat: das Mitglied oder der Kassier |
| `donate` | Boolean | das Mitglied verzichtet auf das Geld und spendet es |
| `done_at` | Zeitpunkt? | wann sie erstattet, abgelehnt oder gespendet wurde |
| `entry_id` | UUID? | ihre Buchung, sobald sie `reimbursed` ist |
| `filename` | Text | Dateiname des Belegs |
| `has_iban` | Boolean | ob sie in eine Zahlungsdatei kann |
| `iban` | Text? | ganze IBAN, nur für das Mitglied und mit `buchhaltung.buchen`, nie für einen KI-Assistenten; sonst `null`, auch wenn sie gelöscht ist: bei Ablehnung oder Spende sofort, sonst 90 Tage nach der Erstattung |
| `iban_hint` | Text? | IBAN verkürzt, etwa `DE•• •••• 3000`, `null` ohne und für wen nur `buchhaltung.freigeben` hat |
| `id` | UUID | Id |
| `ledger_account_id` | UUID? | Sachkonto, auf das sie gebucht wird, ab der Freigabe |
| `ledger_account_name` | Text | sein Name |
| `ledger_account_number` | Text | seine Nummer |
| `member_name` | Text | Name des Mitglieds, bleibt auch ohne Benutzer |
| `number` | Text | Nummer, etwa `AL-00017`, auch im Verwendungszweck |
| `old_receipt` | Boolean | der Beleg war beim Einreichen älter als drei Monate, nur ein Hinweis |
| `paid_on` | Datum? | Tag der Überweisung, sobald sie `reimbursed` ist |
| `payment_id` | UUID? | Zahlungsdatei, in der sie steht oder stand |
| `proposal_id` | UUID? | ihr offener Vorschlag, um sie zusammen mit einem Umsatz zu buchen |
| `purpose` | Text? | wofür das Geld ausgegeben wurde |
| `question` | Text? | letzte Rückfrage des Kassiers |
| `reason` | Text? | Grund der Ablehnung |
| `second_approved_at` | Zeitpunkt? | wann die zweite Freigabe kam |
| `second_approved_by_name` | Text | von wem |
| `size_bytes` | Zahl | Größe des Belegs in Byte |
| `spent_on` | Datum | Tag auf dem Beleg |
| `status` | [ExpenseStatus](#expensestatus) | Stand |
| `updated_at` | Zeitpunkt | Zuletzt geändert |
| `user_id` | UUID? | das Mitglied, `null`, wenn der Benutzer gelöscht ist |
| `version` | Zahl | Änderungsnummer, geht mit einer Änderung zurück, ein anderer Stand ist ein `409` |

### ExpensesOut

Eine Seite der Auslagen des Vereins.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Summe aller Treffer, nicht nur dieser Seite |
| `items` | Liste von [ExpenseOut](#expenseout) | die Auslagen |
| `open` | Zahl | wie viele im Verein auf eine Entscheidung oder Antwort warten |
| `to_pay` | Zahl | wie viele freigegeben sind und noch kein Geld haben |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### ExpenseMemberOut

Ein Mitglied, für das sich eine Auslage eintragen lässt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Benutzers |
| `name` | Text | Name |

### ExpenseMembersOut

Antwort von `GET …/accounting/expenses/members`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `members` | Liste von [ExpenseMemberOut](#expensememberout) | die Mitglieder nach Namen |

### ExpensePatch

Body von `PATCH …/accounting/expenses/{accounting_expense_claim_id}`. Ausgelassene Felder bleiben unverändert.

| Feld | Typ | Bedeutung |
|---|---|---|
| `account_holder` | Text? | Kontoinhaber, höchstens 70 Zeichen |
| `amount` | Dezimalzahl als Text | Betrag, größer als 0 |
| `cost_center_id` | UUID? | Gruppe oder Projekt, `null` entfernt es |
| `donate` | Boolean | Verzicht auf das Geld |
| `iban` | Text | neue IBAN; ohne das Feld bleibt die gespeicherte |
| `purpose` | Text | Zweck, 1 bis 200 Zeichen |
| `spent_on` | Datum | Tag auf dem Beleg, höchstens heute |
| `version` | Zahl | Stand, den der Client gesehen hat; hat sich die Auslage seitdem geändert, kommt `409` |

### ExpenseVersionIn

Body der Entscheidungen ohne weitere Angaben: zweite Freigabe, Freigabe zurücknehmen, aus der Zahlungsdatei nehmen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `version` | Zahl | Stand, den der Client gesehen hat; hat sich die Auslage seitdem geändert, kommt `409` |

### ExpenseQuestionIn

Body von `POST …/expenses/{accounting_expense_claim_id}/ask`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `question` | Text | die Frage, 1 bis 500 Zeichen |
| `version` | Zahl | Stand, den der Client gesehen hat; hat sich die Auslage seitdem geändert, kommt `409` |

### ExpenseApproveIn

Body von `POST …/expenses/{accounting_expense_claim_id}/approve`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `cost_center_id` | UUID? | Kostenstelle; ausgelassen bleibt die des Mitglieds, `null` entfernt sie |
| `ledger_account_id` | UUID | Sachkonto einer Ausgabe oder Anlage |
| `version` | Zahl | Stand, den der Client gesehen hat; hat sich die Auslage seitdem geändert, kommt `409` |

### ExpenseRejectIn

Body von `POST …/expenses/{accounting_expense_claim_id}/reject`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `reason` | Text | Grund, 1 bis 500 Zeichen, das Mitglied liest ihn |
| `version` | Zahl | Stand, den der Client gesehen hat; hat sich die Auslage seitdem geändert, kommt `409` |

### ExpensePayIn

Body von `POST …/expenses/{accounting_expense_claim_id}/pay`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `money_account_id` | UUID | Geldkonto, von dem es kam |
| `paid_on` | Datum | Tag der Zahlung, höchstens heute |
| `version` | Zahl | Stand, den der Client gesehen hat; hat sich die Auslage seitdem geändert, kommt `409` |

### ExpensePaymentIn

Body von `POST …/accounting/expense-payments`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `execute_on` | Datum | Tag der Ausführung, heute bis in 15 Tagen |
| `expense_ids` | Liste von UUID | 1 bis 200 Auslagen in `approved` mit IBAN |
| `money_account_id` | UUID | Bankkonto mit IBAN |

### ExpensePaymentBookIn

Body von `POST …/expense-payments/{accounting_expense_payment_id}/book`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `paid_on` | Datum | Tag der Abbuchung, höchstens heute |

### ExpensePaymentOut

Eine Zahlungsdatei. Antwort der Routen `…/accounting/expense-payments`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Summe der Auslagen, die noch unterwegs sind |
| `count` | Zahl | wie viele das sind |
| `created_at` | Zeitpunkt | Erstellt oder zuletzt eine Auslage herausgenommen, steht so in der Datei |
| `execute_on` | Datum | Tag der Ausführung |
| `id` | UUID | Id |
| `money_account_id` | UUID | Bankkonto |
| `money_account_name` | Text | sein Name |
| `reference` | Text? | Kennung der Datei, die Bank zeigt sie bei der Abbuchung. Neu, sobald eine Auslage herausgenommen wird |
| `settled` | Zahl | wie viele daraus schon erstattet sind |

### ExpensePaymentsOut

Die Zahlungsdateien, deren Auslagen noch unterwegs sind.

| Feld | Typ | Bedeutung |
|---|---|---|
| `payments` | Liste von [ExpensePaymentOut](#expensepaymentout) | die Dateien, die älteste zuerst |

### DonorOut

Wer dem Verein etwas gegeben hat. Antwort der Routen `…/accounting/donors`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `name` | Text | Person oder Firma |
| `street` | Text? | Straße und Hausnummer |
| `postal_code` | Text? | Postleitzahl |
| `city` | Text? | Ort |
| `country` | Text? | Land, nur außerhalb Deutschlands |
| `email` | Text? | E-Mail-Adresse |
| `person_id` | UUID? | Person der Mitgliederkartei; Name und Anschrift kommen dann von dort |
| `address_complete` | Boolean | `false`: Ohne vollständige Anschrift gibt es noch keine Bestätigung |
| `donations` | Zahl | Zahl der Spenden |
| `total` | Dezimalzahl als Text | Summe der Spenden |
| `last_on` | Datum? | Tag der letzten Spende |
| `version` | Zahl | ändert sich mit jeder Änderung |

### DonorsOut

Eine Seite der Spender nach Name.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [DonorOut](#donorout) | die Spender |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### DonorIn

Body von `POST …/accounting/donors`. Nötig ist `name` oder `person_id`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text? | Person oder Firma, höchstens 250 Zeichen |
| `street` | Text? | Straße und Hausnummer, höchstens 200 Zeichen |
| `postal_code` | Text? | Postleitzahl, höchstens 32 Zeichen |
| `city` | Text? | Ort, höchstens 120 Zeichen |
| `country` | Text? | Land, nur außerhalb Deutschlands, höchstens 120 Zeichen |
| `email` | Text? | E-Mail-Adresse, höchstens 254 Zeichen |
| `person_id` | UUID? | Person der Kartei statt Name und Anschrift |

### DonorPatch

Body von `PATCH …/accounting/donors/{accounting_donor_id}`. Ausgelassene Felder bleiben unverändert. Name und Anschrift wirken nicht, solange eine Person verknüpft ist.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Person oder Firma, höchstens 250 Zeichen |
| `street` | Text? | Straße und Hausnummer, höchstens 200 Zeichen |
| `postal_code` | Text? | Postleitzahl, höchstens 32 Zeichen |
| `city` | Text? | Ort, höchstens 120 Zeichen |
| `country` | Text? | Land, nur außerhalb Deutschlands, höchstens 120 Zeichen |
| `email` | Text? | E-Mail-Adresse, höchstens 254 Zeichen |
| `person_id` | UUID? | `null` löst die Verknüpfung, Name und Anschrift bleiben |
| `version` | Zahl | Stand, den der Client gesehen hat; hat sich der Spender seitdem geändert, kommt `409` |

### DonorPersonOut

Eine Person der Kartei, die noch kein Spender ist.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Person |
| `first_name` | Text? | Vorname |
| `last_name` | Text? | Nachname |

### DonorPeopleOut

Antwort von `GET …/accounting/donors/people`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `people` | Liste von [DonorPersonOut](#donorpersonout) | nach Nachname, leer ohne Leserecht auf die Kartei |

### DonationOut

Eine Spende. Antwort der Routen `…/accounting/donations`. Die Felder von `description` bis `document_id` sind nur bei einer Sache gefüllt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `donor_id` | UUID | Spender |
| `donor_name` | Text | sein Name |
| `kind` | [DonationKind](#donationkind) | was gespendet wurde |
| `amount` | Dezimalzahl als Text | Betrag oder Wert der Sache |
| `donated_on` | Datum | Tag der Spende |
| `purpose` | Text? | Notiz, steht nicht auf der Bestätigung |
| `state` | [DonationState](#donationstate) | was noch zu tun ist |
| `blocked` | Text | warum sie jetzt nicht bestätigt werden kann, in der Sprache der Anfrage, sonst leer |
| `simplified` | Boolean | bis zur Grenze des § 50 Abs. 4 EStDV reicht dem Spender sein Kontoauszug |
| `entry_id` | UUID? | Buchung mit dem Geld |
| `expense_id` | UUID? | Auslage, auf deren Erstattung verzichtet wurde |
| `description` | Text? | genaue Bezeichnung der Sache |
| `age` | Text? | Alter der Sache |
| `condition` | Text? | Zustand der Sache |
| `purchase_price` | Dezimalzahl als Text? | früherer Kaufpreis |
| `origin` | [DonationOrigin](#donationorigin)? | Herkunft |
| `valuation` | Text? | wie der Wert ermittelt wurde |
| `document_id` | UUID? | Beleg zum Wert |
| `receipt_id` | UUID? | gültige Zuwendungsbestätigung |
| `receipt_number` | Text? | deren Nummer (`ZB-2026-0001`), `null` ohne |
| `version` | Zahl | ändert sich mit jeder Änderung |

### DonationsOut

Eine Seite der Spenden, die neueste zuerst.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [DonationOut](#donationout) | die Spenden |
| `amount` | Dezimalzahl als Text | Summe aller Treffer, nicht nur dieser Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### DonationIn

Body von `POST …/accounting/donations`. Eine Sache braucht `description`, `condition`, `origin` und, außer aus einem Betrieb, `valuation`. Was zu einer Art nicht gehört, wird ignoriert.

| Feld | Typ | Bedeutung |
|---|---|---|
| `donor_id` | UUID | Spender |
| `kind` | [DonationKind](#donationkind) | was gespendet wurde |
| `amount` | Dezimalzahl als Text | Betrag oder Wert, größer als 0 |
| `donated_on` | Datum | Tag der Spende, höchstens heute |
| `purpose` | Text? | Notiz, höchstens 200 Zeichen |
| `entry_id` | UUID? | Buchung mit dem Geld, nur für `money` |
| `description` | Text? | genaue Bezeichnung der Sache, höchstens 300 Zeichen |
| `age` | Text? | Alter der Sache, höchstens 100 Zeichen |
| `condition` | Text? | Zustand der Sache, höchstens 100 Zeichen |
| `purchase_price` | Dezimalzahl als Text? | früherer Kaufpreis |
| `origin` | [DonationOrigin](#donationorigin)? | Herkunft |
| `valuation` | Text? | Wertermittlung, höchstens 300 Zeichen |
| `document_id` | UUID? | Beleg zum Wert, vorher über `POST …/accounting/documents` hochgeladen |

### DonationPatch

Body von `PATCH …/accounting/donations/{accounting_donation_id}`. Ausgelassene Felder bleiben unverändert.

| Feld | Typ | Bedeutung |
|---|---|---|
| `donor_id` | UUID | Spender |
| `kind` | [DonationKind](#donationkind) | was gespendet wurde |
| `amount` | Dezimalzahl als Text | Betrag oder Wert, größer als 0 |
| `donated_on` | Datum | Tag der Spende, höchstens heute |
| `purpose` | Text? | Notiz, höchstens 200 Zeichen |
| `entry_id` | UUID? | Buchung, `null` löst sie |
| `description` | Text? | genaue Bezeichnung der Sache, höchstens 300 Zeichen |
| `age` | Text? | Alter der Sache, höchstens 100 Zeichen |
| `condition` | Text? | Zustand der Sache, höchstens 100 Zeichen |
| `purchase_price` | Dezimalzahl als Text? | früherer Kaufpreis, `null` leert ihn |
| `origin` | [DonationOrigin](#donationorigin)? | Herkunft |
| `valuation` | Text? | Wertermittlung, höchstens 300 Zeichen |
| `document_id` | UUID? | Beleg, `null` löst ihn |
| `version` | Zahl | Stand, den der Client gesehen hat; hat sich die Spende seitdem geändert, kommt `409` |

### DonationEntryIn

Body von `PUT …/donations/{accounting_donation_id}/entry`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `entry_id` | UUID? | Buchung mit dem Geld, `null` für keine |
| `version` | Zahl? | Stand, den der Client gesehen hat; hat sich die Spende seitdem geändert, kommt `409` |

### DonationEntryOut

Eine Buchung, zu der eine Spende gehören kann.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `number` | Text? | Nummer, `null` beim Entwurf |
| `booked_on` | Datum | Tag |
| `amount` | Dezimalzahl als Text | Betrag |
| `counterparty` | Text? | Gegenüber |
| `text` | Text? | Text |

### DonationEntriesOut

Antwort von `GET …/accounting/donations/entries`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `entries` | Liste von [DonationEntryOut](#donationentryout) | höchstens 200, die neueste zuerst |

### DonatedTransactionIn

Body von `POST …/bank-transactions/{bank_transaction_id}/donation`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `donor_id` | UUID | Spender |
| `purpose` | Text? | Notiz, höchstens 200 Zeichen |
| `ledger_account_id` | UUID? | Ertragskonto, ohne Angabe das übliche für Spenden |
| `cost_center_id` | UUID? | Kostenstelle |

### DonationReceiptOut

Eine ausgestellte Zuwendungsbestätigung. Was auf ihr steht, ändert sich nie mehr.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `number` | Text | Nummer, etwa `ZB-2026-0001` |
| `year` | Zahl | Jahr der Spenden |
| `kind` | [DonationReceiptKind](#donationreceiptkind) | verwendetes Muster |
| `donor_id` | UUID | Spender |
| `donor_name` | Text | Name am Tag der Ausstellung |
| `donor_street` | Text | Straße an diesem Tag |
| `donor_postal_code` | Text | Postleitzahl an diesem Tag |
| `donor_city` | Text | Ort an diesem Tag |
| `donor_country` | Text? | Land, `null` für Deutschland |
| `amount` | Dezimalzahl als Text | bestätigter Betrag |
| `starts_on` | Datum | erster Tag des Zeitraums |
| `ends_on` | Datum | letzter Tag des Zeitraums |
| `issued_on` | Datum | Tag der Ausstellung |
| `issued_by_name` | Text? | wer sie ausgestellt hat |
| `machine_made` | Boolean | gilt ohne eigenhändige Unterschrift |
| `donation_ids` | Liste von UUID | bestätigte Spenden |
| `replaces_id` | UUID? | stornierte Bestätigung, die sie ersetzt |
| `cancelled_at` | Zeitpunkt? | storniert |
| `cancel_reason` | Text? | Grund der Stornierung |
| `mail_state` | [ReceiptMail](#receiptmail) | Stand der E-Mail |
| `mail_to` | Text? | Adresse der E-Mail |
| `mailed_at` | Zeitpunkt? | verschickt |
| `size_bytes` | Zahl | Größe der PDF in Byte |
| `sha256` | Text | Prüfsumme der PDF |

### DonationReceiptsOut

Eine Seite der Bestätigungen, die höchste Nummer zuerst, auch die stornierten.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [DonationReceiptOut](#donationreceiptout) | die Bestätigungen |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### DonationReceiptsIn

Body von `POST …/accounting/donation-receipts`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `year` | Zahl | Kalenderjahr der Spenden |
| `donor_id` | UUID? | nur für diesen Spender |

### DonationReceiptSkippedOut

Eine Spende ohne Bestätigung.

| Feld | Typ | Bedeutung |
|---|---|---|
| `donation_id` | UUID? | die Spende, `null` wenn der Grund für alle Spenden des Spenders gilt |
| `donor_id` | UUID | Spender |
| `donor_name` | Text | sein Name |
| `reason` | Text | Grund, in der Sprache der Anfrage |

### DonationReceiptsIssuedOut

Antwort von `POST …/accounting/donation-receipts`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `receipts` | Liste von [DonationReceiptOut](#donationreceiptout) | die neuen Bestätigungen |
| `skipped` | Liste von [DonationReceiptSkippedOut](#donationreceiptskippedout) | was keine bekam |
| `remaining` | Zahl | so viele Spender fehlen noch, weil eine Anfrage höchstens 100 bearbeitet; dann erneut senden |

### DonationReceiptCancelIn

Body von `POST …/donation-receipts/{accounting_donation_receipt_id}/cancel`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `reason` | Text | Grund, 1 bis 300 Zeichen |

### DonationReceiptMailIn

Body von `POST …/donation-receipts/{accounting_donation_receipt_id}/mail`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `email` | Text? | Adresse, leer für die des Spenders |

### DonationReceiptsMailIn

Body von `POST …/accounting/donation-receipts/mail`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `year` | Zahl | Jahr der Spenden |

### DonationReceiptsMailedOut

Antwort von `POST …/accounting/donation-receipts/mail`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `queued` | Zahl | so viele gehen in der nächsten Minute hinaus |
| `without_address` | Zahl | Bestätigungen von Spendern ohne E-Mail-Adresse |

### DonationSettingsOut

Was auf den Zuwendungsbestätigungen über den Verein steht. Antwort der Routen `…/accounting/setup/donations`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `club_name` | Text? | Name des Vereins laut Satzung |
| `street` | Text? | Straße und Hausnummer |
| `postal_code` | Text? | Postleitzahl |
| `city` | Text? | Ort |
| `notice_kind` | [NoticeKind](#noticekind)? | Bescheid des Finanzamts |
| `notice_date` | Datum? | sein Datum |
| `notice_period` | Text? | letzter Veranlagungszeitraum |
| `notice_valid_until` | Datum? | letzter Tag, an dem damit bestätigt werden darf |
| `purposes` | Text? | geförderte Zwecke, so wie sie auf „Förderung“ folgen („von Kunst und Kultur“) |
| `fees_deductible` | Boolean | Mitgliedsbeiträge sind ebenfalls abziehbar |
| `machine_reported_on` | Datum? | Tag, an dem das maschinelle Verfahren dem Finanzamt angezeigt wurde |
| `signer` | Text? | Name und Amt der Person, die unterschreibt |
| `has_signature` | Boolean | ein Bild der Unterschrift ist gespeichert |
| `machine_ready` | Boolean | neue Bestätigungen über Geldspenden gelten ohne eigenhändige Unterschrift |
| `problems` | Liste von Text | warum jetzt keine Bestätigung möglich ist, in der Sprache der Anfrage |

### DonationSettingsPatch

Body von `PATCH …/accounting/setup/donations`. Ausgelassene Felder bleiben unverändert.

| Feld | Typ | Bedeutung |
|---|---|---|
| `club_name` | Text? | Name des Vereins laut Satzung, höchstens 200 Zeichen |
| `street` | Text? | Straße und Hausnummer, höchstens 200 Zeichen |
| `postal_code` | Text? | Postleitzahl, höchstens 32 Zeichen |
| `city` | Text? | Ort, höchstens 120 Zeichen |
| `notice_kind` | [NoticeKind](#noticekind)? | Bescheid, `null` leert ihn |
| `notice_date` | Datum? | sein Datum, höchstens heute, `null` leert es |
| `notice_period` | Text? | letzter Veranlagungszeitraum, höchstens 40 Zeichen |
| `purposes` | Text? | geförderte Zwecke, so wie sie auf „Förderung“ folgen („von Kunst und Kultur“), höchstens 400 Zeichen |
| `fees_deductible` | Boolean | Mitgliedsbeiträge abziehbar |
| `machine_reported_on` | Datum? | Anzeige beim Finanzamt, höchstens heute, `null` leert sie |
| `signer` | Text? | Name und Amt der Person, die unterschreibt, höchstens 120 Zeichen |

### AccountingImportResult

Antwort von `POST /g/{slug}/accounting/import/analyze` und `…/apply` (#1377).

| Feld | Typ | Bedeutung |
|---|---|---|
| `choices` | [`BooksChoiceOut`](#bookschoiceout)[] | Konten und Kostenstellen der Mappe und wofür sie stehen |
| `years` | [`BooksYearOut`](#booksyearout)[] | was in welches Geschäftsjahr kommt |
| `differences` | [`BooksDifferenceOut`](#booksdifferenceout)[] | Bestände, die nicht zu den Buchungen passen |
| `problems` | [`BooksProblemOut`](#booksproblemout)[] | was den Import verhindert |
| `notices` | Text[] | Hinweise zur ganzen Prüfung, für Menschen |
| `archive` | Boolean | ob neue Sachkonten und Kostenstellen danach archiviert werden |
| `ready` | Boolean | ob `apply` mit diesen Entscheidungen schreiben würde |
| `digest` | Text | steht für alles, was `apply` schreiben würde, für `options.checked` |
| `outcome` | [`BooksOutcomeOut`](#booksoutcomeout)? | was geschrieben wurde, `null` bei `analyze` |

### BooksChoiceOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | Text | `money` (Geldkonto), `ledger` (Sachkonto) oder `center` (Kostenstelle) |
| `source` | Text | Nummer des Kontos in der Mappe, bei einer Kostenstelle ihr Name in Kleinbuchstaben |
| `label` | Text | Name in der Mappe |
| `target` | Text | `new` (wird angelegt), `skip` (bleibt weg), eine Id aus `options` oder leer (noch offen) |
| `number` | Text | Nummer, die ein neues Sachkonto bekommt, auch das eines neuen Geldkontos, sonst leer |
| `rows` | Zahl | Zeilen, die es nennen |
| `options` | [`BooksOptionOut`](#booksoptionout)[] | was zur Auswahl steht |

### BooksOptionOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | Text | Id des Geldkontos, Sachkontos oder der Kostenstelle |
| `name` | Text | Name, bei einem Sachkonto mit Nummer |

### BooksYearOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `label` | Text | Kalenderjahr oder -jahre (`2023`, `2023/24`) |
| `new` | Boolean | das Geschäftsjahr wird angelegt |
| `entries` | Zahl | Buchungen |
| `income` | Betrag | Einnahmen brutto, wie im Kassenbericht ohne Umbuchungen und durchlaufendes Geld |
| `expenses` | Betrag | Ausgaben, ebenso |
| `transfers` | Zahl | wie viele der Buchungen Umbuchungen sind |

### BooksDifferenceOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `year` | Text | Geschäftsjahr |
| `account` | Text | Nummer und Name des Geldkontos in der Mappe |
| `balance` | Text | `opening` (Anfangsbestand) oder `closing` (Endbestand) |
| `expected` | Betrag | was die Mappe sagt |
| `computed` | Betrag | was die Buchungen ergeben |

### BooksProblemOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `source` | Text | Blatt und Zeile, Konto oder Geschäftsjahr |
| `reason` | Text | was daran nicht geht, für Menschen |

### BooksOutcomeOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `entries` | Zahl | geschriebene Buchungen |
| `fiscal_years` | Zahl | neue Geschäftsjahre |
| `money_accounts` | Zahl | neue Geldkonten |
| `ledger_accounts` | Zahl | neue Sachkonten, ohne die der Geldkonten |
| `cost_centers` | Zahl | neue Kostenstellen |

### AccountingStatusOut

Antwort von `GET /g/{slug}/accounting-status`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `keeps_books` | Boolean | `false`, wenn der Verein die Buchhaltung nicht nutzt |
| `sources` | Liste von [SourceStatusOut](#sourcestatusout) | in der Reihenfolge der Anfrage |

### BankRuleOut

Eine Bankregel. Antwort der Routen `…/accounting/setup/bank-rules`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `cost_center_id` | UUID? | Kostenstelle, `null` ohne |
| `cost_center_name` | Text? | deren Name, `null` ohne |
| `counterparty` | Text? | Name zur IBAN, nur zur Anzeige |
| `created_at` | Zeitpunkt | Angelegt |
| `direction` | [EntryDirection](#entrydirection) | `in` oder `out` |
| `iban_hint` | Text? | Land und letzte vier Ziffern der gesuchten IBAN, `null` ohne |
| `id` | UUID | Id |
| `ledger_account_id` | UUID | Sachkonto |
| `ledger_account_name` | Text | Name des Sachkontos |
| `ledger_account_number` | Text | Nummer des Sachkontos |
| `search_text` | Text? | Text in Name, Verwendungszweck oder Art, `null` ohne |
| `updated_at` | Zeitpunkt | Zuletzt geändert |

### BankTransactionDetailOut

Ein Umsatz mit allem, was beim Zuordnen hilft. Antwort von `GET …/accounting/bank-transactions/{bank_transaction_id}` und `…/match`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | negativ, wenn Geld abging |
| `assigned_with` | Liste von [BankTransactionBriefOut](#banktransactionbriefout) | die anderen Umsätze derselben Zuordnung |
| `booked_on` | Datum | Buchungstag |
| `booking_text` | Text? | Art des Umsatzes in den Worten der Bank |
| `counterparty` | Text? | Name der Gegenseite laut Bank |
| `entries` | Liste von [BankEntryOut](#bankentryout) | Buchungen, denen er zugeordnet ist |
| `fee` | Dezimalzahl als Text? | Gebühr, die im Betrag steckt, negativ, wenn sie einbehalten wurde (PayPal); sonst `null` |
| `iban_hint` | Text? | Land und letzte vier Ziffern der IBAN der Gegenseite, `null` ohne |
| `id` | UUID | Id |
| `import_id` | UUID | Kontoauszug, mit dem er zuerst kam |
| `money_account_id` | UUID | Geldkonto |
| `money_account_name` | Text | Name des Geldkontos |
| `purpose` | Text? | Verwendungszweck |
| `reference` | Text? | Referenz der Bank, `null` ohne |
| `rule` | [BankRuleOut](#bankruleout)? | passende Bankregel für Sachkonto und Kostenstelle einer neuen Buchung, `null` ohne und sobald er zugeordnet ist |
| `status` | [BankTransactionStatus](#banktransactionstatus) | Stand |
| `suggestions` | Liste von [BankSuggestionOut](#banksuggestionout) | höchstens fünf, der beste zuerst; leer, sobald er zugeordnet ist |
| `value_date` | Datum? | Wertstellung, `null` ohne |

### BankCandidatesOut

Was sich einem Umsatz von Hand zuordnen lässt. Antwort von `GET …/candidates`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `entries` | Liste von [BankEntryOut](#bankentryout) | Buchungen auf dem Geldkonto ohne Umsatz, der nächste Tag zuerst |
| `transactions` | Liste von [BankTransactionBriefOut](#banktransactionbriefout) | weitere offene Umsätze des Geldkontos |

### BankMatchIn

Body von `POST …/match`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `entry_ids` | Liste von UUID | Buchungen, 1 bis 200; beide Seiten müssen denselben Betrag ergeben |
| `transaction_ids` | Liste von UUID | weitere Umsätze, die dieselben Buchungen bezahlen, etwa Raten, höchstens 200 |

### BankImportOut

Ein eingelesener Kontoauszug. Antwort der Routen `…/accounting/bank-imports`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `assigned_count` | Zahl | zugeordnete Umsätze daraus; ab einem lässt er sich nicht löschen |
| `balance_gap` | Dezimalzahl als Text? | was die Umsätze zwischen Anfangs- und Endsaldo nicht erklären; alles außer 0 heißt, dass die Datei nicht vollständig ist, `null` ohne Salden |
| `closing_balance` | Dezimalzahl als Text? | Endsaldo, `null`, wenn die Datei keinen nennt |
| `created_at` | Zeitpunkt | Eingelesen |
| `document_id` | UUID | die Datei als Beleg |
| `duplicate_count` | Zahl | wie viele davon schon da waren |
| `ends_on` | Datum | letzter Tag |
| `expense_count` | Zahl | Auslagen, die seine Abbuchungen erstattet haben, jede mit einem Entwurf (#699) |
| `file_format` | [BankFileFormat](#bankfileformat) | Format |
| `filename` | Text | Dateiname |
| `id` | UUID | Id |
| `ignored_count` | Zahl | ausgelassene Zeilen: vorgemerkt, in anderer Währung oder ohne Geld |
| `money_account_id` | UUID | Geldkonto |
| `money_account_name` | Text | Name des Geldkontos |
| `open_count` | Zahl | neue Umsätze daraus, die noch offen sind |
| `opening_balance` | Dezimalzahl als Text? | Anfangssaldo, `null`, wenn die Datei keinen nennt |
| `starts_on` | Datum | erster Tag |
| `transaction_count` | Zahl | Umsätze in der Datei |

### BankImportsOut

Eine Seite der Kontoauszüge. Antwort von `GET …/accounting/bank-imports`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [BankImportOut](#bankimportout) | Kontoauszüge, der neueste zuerst |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### BankMoneyOut

Wie ein Geldkonto zu seinen Kontoauszügen steht. Antwort von `GET …/accounting/bank`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `assigned_rest` | Dezimalzahl als Text | was zugeordnete Umsätze bis zum Tag des Saldos mehr haben als ihre Buchungen: Diese sind noch Entwürfe oder an einem späteren Tag gebucht |
| `balance` | Dezimalzahl als Text? | Saldo des neuesten Kontoauszugs, der einen nennt, sonst `null` |
| `balance_on` | Datum? | Tag dieses Saldos |
| `booked_balance` | Dezimalzahl als Text? | Bestand in den Büchern an diesem Tag |
| `difference` | Dezimalzahl als Text? | was die Bank mehr hat als die Bücher |
| `last_import_on` | Datum? | letzter Tag des neuesten Kontoauszugs, `null` ohne |
| `money_account_id` | UUID | Geldkonto |
| `name` | Text | Name des Geldkontos |
| `open_count` | Zahl | Umsätze ohne Buchung |
| `open_sum` | Dezimalzahl als Text | Summe davon |
| `open_until` | Dezimalzahl als Text | Summe der offenen Umsätze bis zum Tag des Saldos |
| `unexplained` | Dezimalzahl als Text? | Rest der Differenz, etwa ein falscher Anfangsbestand oder ein fehlender Kontoauszug |
| `unmatched_count` | Zahl | gebuchte Buchungen bis zu diesem Tag ohne Umsatz |
| `unmatched_sum` | Dezimalzahl als Text | Summe davon |

### SkipRow

Eine Bedingung für Zeilen einer CSV-Datei, die ausgelassen werden.

| Feld | Typ | Bedeutung |
|---|---|---|
| `column` | Text | Name der Spalte, 1 bis 100 Zeichen |
| `text` | Text | was ihre Zelle enthält, 1 bis 100 Zeichen |

### CsvMappingIn

Body von `PUT …/csv-mapping`: welche Spalte was bedeutet. Jeder Wert ist der Name einer Spalte, höchstens 100 Zeichen, leer ohne.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Text? | Betrag mit Vorzeichen; sonst die nächsten beiden |
| `amount_in` | Text? | Eingang |
| `amount_out` | Text? | Ausgang, mit oder ohne Minus |
| `balance` | Text? | Saldo nach dem Umsatz |
| `booked_on` | Text | Pflicht: Buchungstag |
| `booking_text` | Text? | Art des Umsatzes |
| `counterparty` | Text? | Name der Gegenseite |
| `currency` | Text? | Währung; Zeilen in einer anderen als Euro werden ausgelassen |
| `fee` | Text? | Gebühr, die im Betrag steckt |
| `iban` | Text? | IBAN der Gegenseite |
| `own_iban` | Text? | eigene IBAN, lehnt die Datei eines anderen Kontos ab |
| `purpose` | Liste von Text | bis zu drei Spalten mit dem Verwendungszweck |
| `reference` | Text? | Referenz, je Umsatz eindeutig; an ihr wird er wiedererkannt |
| `skip` | Liste von [SkipRow](#skiprow) | höchstens fünf Bedingungen für Zeilen, die ausgelassen werden |
| `value_date` | Text? | Wertstellung |

### CsvMappingOut

Die Spalten, die sich ein Geldkonto gemerkt hat. Antwort von `GET` und `PUT …/csv-mapping`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Text? | Betrag mit Vorzeichen; sonst die nächsten beiden |
| `amount_in` | Text? | Eingang |
| `amount_out` | Text? | Ausgang, mit oder ohne Minus |
| `balance` | Text? | Saldo nach dem Umsatz |
| `booked_on` | Text | Pflicht: Buchungstag |
| `booking_text` | Text? | Art des Umsatzes |
| `counterparty` | Text? | Name der Gegenseite |
| `currency` | Text? | Währung; Zeilen in einer anderen als Euro werden ausgelassen |
| `fee` | Text? | Gebühr, die im Betrag steckt |
| `iban` | Text? | IBAN der Gegenseite |
| `own_iban` | Text? | eigene IBAN, lehnt die Datei eines anderen Kontos ab |
| `purpose` | Liste von Text | bis zu drei Spalten mit dem Verwendungszweck |
| `reference` | Text? | Referenz, je Umsatz eindeutig; an ihr wird er wiedererkannt |
| `skip` | Liste von [SkipRow](#skiprow) | höchstens fünf Bedingungen für Zeilen, die ausgelassen werden |
| `value_date` | Text? | Wertstellung |

### BankRuleIn

Body von `POST …/accounting/setup/bank-rules`. Pflicht sind `ledger_account_id`, `direction` oder `transaction_id` und eine IBAN oder ein Text.

| Feld | Typ | Bedeutung |
|---|---|---|
| `cost_center_id` | UUID? | Kostenstelle, `null` ohne |
| `counterparty` | Text? | Name zur IBAN, nur zur Anzeige, höchstens 200 Zeichen |
| `direction` | [EntryDirection](#entrydirection)? | `in` oder `out`, Pflicht ohne `transaction_id` |
| `iban` | Text? | IBAN der Gegenseite, wird verschlüsselt gespeichert; nicht zusammen mit `transaction_id` |
| `ledger_account_id` | UUID | Sachkonto |
| `search_text` | Text? | Text in Name, Verwendungszweck oder Art, höchstens 100 Zeichen |
| `transaction_id` | UUID? | Umsatz, von dem Richtung und Name kommen, und ohne `search_text` auch die IBAN |

### BankRulePatch

Body von `PATCH …/accounting/setup/bank-rules/{bank_rule_id}`. Ausgelassene Felder bleiben. `null` leert `cost_center_id`, `iban`, `counterparty` und `search_text`, bei `direction` und `ledger_account_id` ist es `422`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `cost_center_id` | UUID? | Kostenstelle, `null` ohne |
| `counterparty` | Text? | Name zur IBAN, höchstens 200 Zeichen |
| `direction` | [EntryDirection](#entrydirection) | `in` oder `out` |
| `iban` | Text? | neue IBAN; `null` entfernt die gespeicherte |
| `ledger_account_id` | UUID | Sachkonto |
| `search_text` | Text? | höchstens 100 Zeichen |

### OpenMonthOut

Ein Monat, der noch nicht festgeschrieben ist, oder der Rest davon.

| Feld | Typ | Bedeutung |
|---|---|---|
| `drafts` | Zahl | Entwürfe; sie müssen vor dem Festschreiben gebucht oder gelöscht werden |
| `ends_on` | Datum | letzter Tag |
| `entries` | Zahl | gebuchte Buchungen |
| `starts_on` | Datum | erster offener Tag |

### LockYearOut

Ein Geschäftsjahr und was damit geht.

| Feld | Typ | Bedeutung |
|---|---|---|
| `closable` | Boolean | offen, bis zum letzten Tag festgeschrieben, und das Jahr davor ist abgeschlossen |
| `closed_at` | Zeitpunkt? | wann es abgeschlossen wurde |
| `deletable` | Boolean | das älteste Jahr, abgeschlossen, und die Aufbewahrungsfrist ist abgelaufen |
| `fiscal_year_id` | UUID | Id des Geschäftsjahrs |
| `name` | Text | Name |
| `retain_until` | Datum | letzter Tag, an dem seine Daten aufbewahrt werden müssen |
| `status` | [FiscalYearStatus](#fiscalyearstatus) | Stand |

### IntegrityOut

Was die letzte Prüfung der festgeschriebenen Bücher ergab. Antwort von `POST …/accounting/integrity`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `changed_entries` | Liste von Text | Belegnummern veränderter oder fehlender Buchungen, höchstens 20 |
| `changed_entries_total` | Zahl | wie viele es sind |
| `checked_at` | Zeitpunkt? | wann geprüft wurde (jede Nacht), `null` vor der ersten Prüfung |
| `damaged_documents` | Zahl | Belege, deren Datei fehlt oder verändert ist, siehe `file_error_at` am Beleg |
| `first_bad_log_row` | Zahl? | `seq` der ersten Zeile des Protokolls, die nicht passt |
| `ok` | Boolean | Protokoll, festgeschriebene Buchungen und Belege sind unverändert |

### LockingOut

Wie weit die Bücher festgeschrieben sind und was offen ist. Antwort von `GET …/accounting/locking` und `POST …/setup/fiscal-years/{fiscal_year_id}/close`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `fiscal_years` | Liste von [LockYearOut](#lockyearout) | Geschäftsjahre, das neueste zuerst |
| `integrity` | [IntegrityOut](#integrityout) | letzte Prüfung |
| `locked_until` | Datum? | letzter festgeschriebener Tag; bis dahin lässt sich nichts anlegen, ändern oder löschen |
| `open_months` | Liste von [OpenMonthOut](#openmonthout) | offene Monate bis zum laufenden, der älteste zuerst |
| `overdue_since` | Datum? | erster Tag des ältesten offenen Monats mit Buchungen, der seit über 60 Tagen vorbei ist |
| `suggested_until` | Datum? | Ende des letzten fertigen Monats, vor dem kein Entwurf liegt |

### LockIn

Body von `POST …/accounting/locking`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `until` | Datum | Pflicht: letzter Tag, der festgeschrieben wird, in der Regel ein Monatsende |

### LockedOut

Antwort von `POST …/accounting/locking`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `locked_entries` | Zahl | so viele Buchungen wurden festgeschrieben |
| `locking` | [LockingOut](#lockingout) | der neue Stand |

### IntegrityIn

Body von `POST …/accounting/integrity`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `fiscal_year_id` | UUID? | vergleicht auch die Dateien der Belege dieses Geschäftsjahrs; `null` für keine |

### ExpiredYearIn

Body von `POST …/setup/fiscal-years/{fiscal_year_id}/delete-expired`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `confirm_name` | Text | Pflicht: Name des Geschäftsjahrs als Bestätigung, höchstens 50 Zeichen |

### AuditRowOut

Eine Zeile des Protokolls der Bücher.

| Feld | Typ | Bedeutung |
|---|---|---|
| `action` | Text | `booked` (gebucht), `updated` (geändert), `reversed` (storniert), `locked` (Buchung festgeschrieben), `period_locked` (Zeitraum festgeschrieben), `year_closed` (Geschäftsjahr abgeschlossen), `year_deleted` (nach Ablauf der Frist gelöscht), `retention_lifted` und `retention_restored` (Löschsperre aufgehoben, wieder gesetzt), `second_approval_changed` (Betrag für die zweite Freigabe geändert), `vat_status_changed` (Umsatzsteuerstatus geändert), `donation_setup_changed` (Angaben für Zuwendungsbestätigungen geändert), `donation_signature_stored` und `donation_signature_removed` (Unterschrift hinterlegt, gelöscht), `receipt_issued` und `receipt_cancelled` (Zuwendungsbestätigung ausgestellt, storniert), `audit_started`, `audit_closed` und `audit_deleted` (Kassenprüfung angelegt, abgeschlossen, gelöscht), `bank_matched` und `bank_released` (Kontoumsatz zugeordnet, gelöst), `books_renamed` (Rechtsträger umbenannt), `imported` (Bücher aus einem Kontoexport übernommen), `books_imported` (Buchungen eines anderen Programms übernommen) |
| `actor_name` | Text? | wer es war, `null` für Tutti selbst |
| `data` | Objekt | Einzelheiten je `action`, siehe unter der Tabelle |
| `hash` | Text | SHA-256 über die Zeile und die Prüfsumme der Zeile davor |
| `label` | Text | woran man das Objekt erkennt, etwa die Belegnummer |
| `object_id` | UUID? | Id des Objekts, `null` bei einem Zeitraum |
| `object_kind` | Text | `buchhaltung.entry`, `buchhaltung.document`, `buchhaltung.fiscal_year`, `buchhaltung.donation_receipt`, `buchhaltung.audit` (Kassenprüfung) oder `buchhaltung.books` |
| `occurred_at` | Zeitpunkt | wann |
| `seq` | Zahl | Nummer der Zeile, ohne Lücken |

Die Schlüssel von `data` je `action`. **Schlüssel und Aktionen können dazukommen, ein Client ignoriert, was er nicht kennt.**

- `booked`: `number`. `updated`: `changes` (`{Feld: [alt, neu]}`, Buchung oder Beleg). `reversed`: `number` der Stornobuchung und `reason`. `locked`: `digest` (Prüfsumme der Buchung) und `fiscal_year_id`.
- `period_locked`: `starts_on`, `ends_on`, `entries` (Zahl der Buchungen). `year_closed`: `last_number` und `balances` (Endbestand je Name des Geldkontos). `year_deleted`: `entries`, `documents` (Zahlen) und, wenn ältere Zeilen des Protokolls mitgingen, `anchor` (Prüfsumme der letzten davon).
- `second_approval_changed`: `old`, `new` (Betrag oder `null`). `vat_status_changed`: `valid_from`, `old`, `new`. `donation_setup_changed`: `changes`.
- `receipt_issued`: `kind`, `amount`, `donations` (Zahl), `sha256` und bei einem Ersatz `replaces` (Nummer der alten). `receipt_cancelled`: `reason`.
- `audit_started`, `audit_closed` und `audit_deleted`: `starts_on`, `ends_on`, dazu `auditors` (Namen), `advice` und `sha256` oder `marks` (Zahl der Prüfvermerke).
- `bank_matched`: `amount`. `imported`: `exported_at`, `origin_account_id`, `entries`.
- `bank_released`, `retention_lifted`, `retention_restored`, `donation_signature_stored` und `donation_signature_removed`: leer.

### AccountingAuditsOut

Die Kassenprüfungen des Vereins (#704). Antwort von `GET …/accounting/audits`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `audits` | Liste von [AccountingAuditOut](#accountingauditout) | Kassenprüfungen, der neueste Zeitraum zuerst |
| `candidates` | Liste von [AccountingAuditorOut](#accountingauditorout) | wer prüfen kann: hat `buchhaltung.pruefen` und nicht `buchhaltung.buchen` in dieser Gruppe; leer ohne `buchhaltung.pruefen` |
| `questions` | Liste von [AccountingAuditQuestionOut](#accountingauditquestionout) | offene Rückfragen laufender Prüfungen |

### AccountingAuditOut

Eine Kassenprüfung.

| Feld | Typ | Bedeutung |
|---|---|---|
| `advice` | [AuditAdvice](#auditadvice)? | Empfehlung, `null`, solange sie läuft |
| `auditors` | Liste von [AccountingAuditorOut](#accountingauditorout) | eine oder zwei Personen |
| `closed_at` | Zeitpunkt? | wann sie abgeschlossen wurde, ab dann ändert sich nichts mehr |
| `created_at` | Zeitpunkt | angelegt |
| `ends_on` | Datum | letzter Tag |
| `findings` | Text? | Feststellungen der Kassenprüfer |
| `fiscal_year_id` | UUID | Geschäftsjahr |
| `id` | UUID | Id |
| `label` | Text | Name des Geschäftsjahrs, bei einem Teil davon die Tage |
| `report_sha256` | Text? | Prüfsumme des Prüfberichts, `null`, solange sie läuft |
| `starts_on` | Datum | erster Tag |

### AccountingAuditorOut

Eine Person, die prüft oder prüfen kann.

| Feld | Typ | Bedeutung |
|---|---|---|
| `display_name` | Text | Name |
| `user_id` | UUID? | Benutzer, `null`, wenn er gelöscht ist |

### AccountingAuditQuestionOut

Eine Rückfrage, die auf den Kassier wartet.

| Feld | Typ | Bedeutung |
|---|---|---|
| `asked_at` | Zeitpunkt | wann gefragt wurde |
| `asked_by_name` | Text | wer gefragt hat |
| `audit_id` | UUID | Kassenprüfung |
| `entry_id` | UUID | Buchung |
| `entry_number` | Text | Belegnummer |
| `text` | Text | Frage |
| `version` | Zahl | mit der Antwort senden |

### AccountingAuditDetailOut

Eine Kassenprüfung mit allem, was dazugehört. Antwort von `GET …/accounting/audits/{accounting_audit_id}`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `advice` | [AuditAdvice](#auditadvice)? | Empfehlung, `null`, solange sie läuft |
| `auditors` | Liste von [AccountingAuditorOut](#accountingauditorout) | eine oder zwei Personen |
| `check` | [AccountingAuditCheckOut](#accountingauditcheckout)? | was in den Büchern auffällt; `null` nach dem Abschluss, die Zahlen von diesem Tag stehen im Prüfbericht |
| `closed_at` | Zeitpunkt? | wann sie abgeschlossen wurde, ab dann ändert sich nichts mehr |
| `created_at` | Zeitpunkt | angelegt |
| `ends_on` | Datum | letzter Tag |
| `findings` | Text? | Feststellungen der Kassenprüfer |
| `fiscal_year_id` | UUID | Geschäftsjahr |
| `id` | UUID | Id |
| `label` | Text | Name des Geschäftsjahrs, bei einem Teil davon die Tage |
| `progress` | [AccountingAuditProgressOut](#accountingauditprogressout) | wie weit die Kassenprüfer sind |
| `report_sha256` | Text? | Prüfsumme des Prüfberichts, `null`, solange sie läuft |
| `samples` | Liste von [AccountingAuditSampleOut](#accountingauditsampleout) | Stichproben, die älteste zuerst |
| `starts_on` | Datum | erster Tag |
| `talked_about` | Liste von [AccountingAuditEntryOut](#accountingauditentryout) | Buchungen mit einer Rückfrage oder Beanstandung, was immer daraus wurde |

### AccountingAuditProgressOut

Wie weit die Kassenprüfer sind.

| Feld | Typ | Bedeutung |
|---|---|---|
| `answered` | Zahl | warten auf die Kassenprüfer |
| `checked` | Zahl | angesehen und seitdem nicht geändert |
| `checked_amount` | Dezimalzahl als Text? | Umsatz dieser Buchungen, ohne Vorzeichen; `null` nach dem Abschluss, der Betrag steht im Bericht |
| `findings` | Zahl | beanstandet |
| `questions` | Zahl | warten auf den Kassier |
| `sampled` | Zahl | gezogene Buchungen |
| `to_check` | Zahl | gezogen und nicht angesehen oder seitdem geändert |
| `version` | Zahl | Zahl aller Vermerke der Prüfung, beim Abschließen mitsenden |

### AccountingAuditSampleOut

Eine Stichprobe.

| Feld | Typ | Bedeutung |
|---|---|---|
| `created_at` | Zeitpunkt | gezogen |
| `drawn` | Zahl | gezogene Buchungen |
| `id` | UUID | Id |
| `kind` | [AuditSampleKind](#auditsamplekind) | Art |
| `min_amount` | Dezimalzahl als Text? | bei `amount`: alle ab diesem Betrag |
| `population` | Zahl | gebuchte Buchungen des Zeitraums in diesem Moment |
| `seed` | Zahl? | Startwert bei `random`: Gezogen sind die Buchungen mit der kleinsten SHA-256-Prüfsumme über `<seed>:<laufende Nummer>` |
| `size` | Zahl? | gewünschte Anzahl bei `random` |

### AccountingAuditCheckOut

Was in den Büchern des Zeitraums auffällt, Stand jetzt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `cash_counts` | Liste von [AccountingAuditCountOut](#accountingauditcountout) | Zählprotokolle der Festkassen |
| `changed_after_booking` | Zahl | nach dem Buchen geändert, auch ein später angehängter Beleg |
| `drafts` | Zahl | Entwürfe mit einem Tag im Zeitraum |
| `entries` | Zahl | gebuchte Buchungen |
| `expenses` | Dezimalzahl als Text | Ausgaben, positiv |
| `income` | Dezimalzahl als Text | Einnahmen |
| `integrity` | [IntegrityOut](#integrityout) | letzte Prüfung von Protokoll und festgeschriebenen Buchungen |
| `last_number` | Text | höchste Belegnummer des Geschäftsjahrs |
| `locked` | Boolean | der ganze Zeitraum ist festgeschrieben |
| `locked_until` | Datum? | letzter festgeschriebener Tag |
| `missing_numbers` | Liste von Text | Nummern des Geschäftsjahrs ohne Buchung, höchstens 1000; es darf keine geben |
| `missing_numbers_total` | Zahl | wie viele es sind |
| `money_accounts` | Liste von [AccountingAuditMoneyOut](#accountingauditmoneyout) | Geldkonten am letzten Tag |
| `moved_numbers` | Liste von Text | gezogene oder vermerkte Buchungen, die seitdem aus dem Zeitraum verschoben wurden |
| `open_proposals` | Zahl | Käufe aus anderen Modulen, über die niemand entschieden hat |
| `reversals` | Zahl | Stornos |
| `without_document` | Zahl | Buchungen ohne Beleg |

### AccountingAuditMoneyOut

Ein Geldkonto am Ende des Zeitraums neben dem Kontoauszug.

| Feld | Typ | Bedeutung |
|---|---|---|
| `balance` | Dezimalzahl als Text | Bestand laut Büchern am letzten Tag |
| `difference` | Dezimalzahl als Text? | Kontoauszug minus Bücher am Tag des Auszugs |
| `kind` | [MoneyAccountKind](#moneyaccountkind) | Art |
| `money_account_id` | UUID | Geldkonto |
| `name` | Text | Name |
| `statement_balance` | Dezimalzahl als Text? | sein Saldo |
| `statement_on` | Datum? | Tag des neuesten Kontoauszugs mit Saldo bis dahin, `null` ohne |

### AccountingAuditCountOut

Das Zählprotokoll einer Festkasse.

| Feld | Typ | Bedeutung |
|---|---|---|
| `document_date` | Datum? | Tag |
| `document_id` | UUID | Beleg |
| `entry_numbers` | Liste von Text | Belegnummern der Buchungen dazu, leer, solange es nicht gebucht ist |
| `filename` | Text | Dateiname |

### AccountingAuditEntriesOut

Eine Seite der Buchungen des Zeitraums. Antwort von `GET …/audits/{accounting_audit_id}/entries`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [AccountingAuditEntryOut](#accountingauditentryout) | Buchungen nach Nummer |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |

### AccountingAuditEntryOut

Eine Buchung des Zeitraums. Alles zu ihr steht unter `/accounting/entries/{id}`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `amount` | Dezimalzahl als Text | Betrag, nur bei einem Storno negativ |
| `booked_on` | Datum | Buchungsdatum |
| `counterparty` | Text? | Zahlungspartner |
| `direction` | [EntryDirection](#entrydirection) | Richtung |
| `documents` | Zahl | Zahl der Belege |
| `entry_digest` | Text | Prüfsumme des Inhalts der Buchung, mit dem Vermerk mitsenden |
| `entry_id` | UUID | Buchung |
| `mark` | [AccountingAuditMarkOut](#accountingauditmarkout)? | was vermerkt wurde, `null` ohne Vermerk |
| `no_document_reason` | Text? | warum es keinen Beleg gibt |
| `number` | Text | Belegnummer |
| `reversal_of_id` | UUID? | Buchung, die sie storniert |
| `text` | Text? | Text |

### AccountingAuditMarkOut

Was in einer Kassenprüfung zu einer Buchung vermerkt wurde.

| Feld | Typ | Bedeutung |
|---|---|---|
| `changed_since` | Boolean | wurde geändert, nachdem ein Kassenprüfer sie angesehen hat; `false` nach dem Abschluss |
| `notes` | Liste von [AccountingAuditNoteOut](#accountingauditnoteout) | Vermerke, der älteste zuerst |
| `sampled` | Boolean | gehört zu einer Stichprobe |
| `state` | [AuditMarkState](#auditmarkstate) | Stand |
| `version` | Zahl | Zahl der Vermerke, mit dem nächsten senden |

### AccountingAuditNoteOut

Ein Vermerk der Kassenprüfer oder eine Antwort des Kassiers.

| Feld | Typ | Bedeutung |
|---|---|---|
| `at` | Zeitpunkt | wann |
| `by_name` | Text | wer |
| `kind` | [AuditMarkState](#auditmarkstate) | Stand, zu dem er führte; `open`, wenn der Vermerk zurückgenommen wurde |
| `text` | Text | Text, leer bei einem Haken ohne Bemerkung |

### AccountingAuditIn

Body von `POST …/accounting/audits`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `auditor_ids` | Liste von UUID | Pflicht: eine oder zwei Personen aus `candidates` |
| `ends_on` | Datum? | letzter Tag, höchstens heute; `null` für das Ende des Geschäftsjahrs, im laufenden für heute |
| `fiscal_year_id` | UUID | Pflicht: Geschäftsjahr |
| `starts_on` | Datum? | erster Tag, `null` für den Anfang des Geschäftsjahrs |

### AccountingAuditSampleIn

Body von `POST …/audits/{accounting_audit_id}/samples`, genau eine der beiden Angaben.

| Feld | Typ | Bedeutung |
|---|---|---|
| `min_amount` | Dezimalzahl als Text? | alle Buchungen ab diesem Betrag |
| `size` | Zahl? | Anzahl zufälliger Buchungen, 1 bis 500 |

### AccountingAuditMarkIn

Body von `POST …/entries/{accounting_entry_id}/mark`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `entry_digest` | Text? | `entry_digest` der Buchung, die der Kassenprüfer gesehen hat; `409`, wenn sie seitdem geändert wurde |
| `state` | [AuditMarkState](#auditmarkstate) | Pflicht: `question`, `checked`, `finding` oder `open` zum Zurücknehmen |
| `text` | Text? | Frage, Beanstandung oder Bemerkung, höchstens 1000 Zeichen; Pflicht bei `question` und `finding` |
| `version` | Zahl? | Zahl der Vermerke, die zuletzt gelesen wurde; `409`, wenn inzwischen einer dazukam |

### AccountingAuditAnswerIn

Body von `POST …/entries/{accounting_entry_id}/answer`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `text` | Text | Pflicht: Antwort, höchstens 1000 Zeichen |
| `version` | Zahl? | Zahl der Vermerke, die zuletzt gelesen wurde; `409`, wenn inzwischen einer dazukam |

### AccountingAuditCloseIn

Body von `POST …/audits/{accounting_audit_id}/close`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `advice` | [AuditAdvice](#auditadvice) | Pflicht: Empfehlung an die Mitgliederversammlung |
| `findings` | Text? | Feststellungen, höchstens 5000 Zeichen; Pflicht bei `no_discharge` |
| `version` | Zahl? | `progress.version`, die zuletzt gelesen wurde; `409`, wenn inzwischen ein Vermerk dazukam |

### AuditAdvice

Was die Kassenprüfer der Mitgliederversammlung empfehlen.

| Wert | Bedeutung |
|---|---|
| `discharge` | die Entlastung |
| `no_discharge` | keine Entlastung |

### AuditMarkState

Wo eine Buchung in einer Kassenprüfung steht.

| Wert | Bedeutung |
|---|---|
| `open` | gezogen, noch nicht angesehen |
| `checked` | geprüft und in Ordnung |
| `question` | Rückfrage, wartet auf den Kassier |
| `answered` | beantwortet, wartet auf die Kassenprüfer |
| `finding` | beanstandet |

### AuditSampleKind

Wie eine Stichprobe gewählt wurde.

| Wert | Bedeutung |
|---|---|
| `random` | zufällig |
| `amount` | alle ab einem Betrag |

### AuditShow

Welche Buchungen des Zeitraums eine Liste zeigt.

| Wert | Bedeutung |
|---|---|
| `all` | alle |
| `sample` | die gezogenen |
| `to_check` | noch zu prüfen |
| `questions` | mit Rückfrage, offen oder beantwortet |
| `findings` | beanstandet |
| `without_document` | ohne Beleg |
| `reversals` | Stornos |
| `changed` | nach dem Buchen geändert |

### AuditLogOut

Eine Seite des Protokolls. Antwort von `GET …/accounting/audit-log`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [AuditRowOut](#auditrowout) | Zeilen, die neueste zuerst |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | die angefragte Seite |
| `per_page` | Zahl | Einträge je Seite |
