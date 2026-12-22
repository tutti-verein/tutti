# Datenmodelle

Alle Anfrage- und Antwortmodelle der API und alle Aufzählungen. Die Endpunkte, die sie verwenden, stehen in [endpunkte.md](endpunkte.md), die Konventionen (IDs, Zeiten, `null`) in der [README](README.md).

Lesehilfe: **Pflicht** gilt für Anfragen (das Feld muss im Body stehen). In Antworten sind alle Felder immer vorhanden, ein fehlender Wert ist `null`. `Typ?` bedeutet „oder `null`“.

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

## Profil

### ServerInfo

Antwort von `GET /server`, ohne Anmeldung.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Name der Installation (`INSTANCE_NAME`, Standard `Tutti`) für die Serverliste der App |
| `api_versions` | Liste von Text | Unterstützte API-Versionen, heute `["v1"]`. Fehlt die Version der App, bittet sie um ein Update des Servers oder der App |
| `issuer` | Text | Aussteller der Access-Tokens, so wie er in `iss` steht (`OIDC_API_ISSUER`, leer = `OIDC_ISSUER`) |
| `discovery_url` | Text | Discovery-Dokument des Anbieters (`<issuer>/.well-known/openid-configuration`) mit Autorisierungs-, Token- und Logout-Endpunkt |
| `client_id` | Text | Client-ID der App beim Anbieter (`OIDC_API_CLIENT_ID`, ohne Wert gleich `audience`) |
| `audience` | Text | Wert, den die Access-Tokens in `aud` tragen müssen (`OIDC_API_AUDIENCE`) |
| `scopes` | Liste von Text | Scopes für die Anmeldung, genau so anzufordern, nie fest in der App. Der Betreiber stellt sie ein (`OIDC_API_SCOPES`, leer = `OIDC_SCOPES`, sonst Voreinstellung des Anbieters). Bei PocketID, Authelia und generischem Anbieter `openid`, `profile`, `email`, `groups`, bei Authentik `openid`, `profile`, `email`, bei Entra `openid`, `profile`, `email` und der Scope der eigenen API (z. B. `api://<client-id>/access_as_user`) |
| `deployment_mode` | Text | Immer `selfhost`: Tutti läuft nur auf eigenem Server. Bleibt, damit bestehende Apps weiterlaufen |
| `features` | Liste von Text | Eingeschaltete Funktionen. Bekannt: `changes` (Offline-Abgleich über `GET /g/{slug}/changes`), `inventory_changes` (Offline-Abgleich des Inventars über `GET /g/{slug}/inventory/changes`, wo die Gruppe das Modul eingeschaltet hat), `organisation_changes` (Offline-Abgleich der Planung über `GET /g/{slug}/organisation/changes`, wo die Gruppe das Modul eingeschaltet hat, #451), `committee_changes` (Offline-Abgleich des Ausschusses über `GET /g/{slug}/committee/sync`, wo die Gruppe das Modul eingeschaltet hat, #601), `quotas` (Kontingente gelten, `409` mit `quota_exceeded` ist möglich), `short_links` (Kurzlinks in QR-Codes, `GET /links/{code}`), `group_slug_redirects` (alte Kurznamen einer Gruppe leiten auf den aktuellen weiter: `/g/{alt}/…` und `/api/v1/g/{alt}/…` antworten für Berechtigte mit 302 bei GET/HEAD, sonst 307 und `Location` mit dem neuen Kurznamen, für alle anderen mit 404 wie bei einem unbekannten; die App folgt der Weiterleitung und speichert den neuen Kurznamen, #830), `calendar_feed` (Kalender-Abo per geheimem Link über `/me/calendar`, nur solange der Betreiber es eingeschaltet hat, #604), `demo` (Demo-Installation: Die App zeigt die Demo-Benutzer aus `GET /demo/users` statt der Anmeldung beim Anbieter, siehe [Anmeldung in der Demo](ablaeufe.md#anmeldung-in-der-demo)). Unbekannte Werte ignoriert die App. Der frühere Schlüssel `app_membership` entfällt: Mitglieder nimmt der Vorstand im Web auf, die API hat dafür keinen Endpunkt. Eine App zeigt keinen Weg zum Beitreten und setzt keinen Schlüssel dafür voraus |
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
| `avatar_url` | Text? | Pfad des Profilbilds (mit Token abrufen), `null` heißt: Initialen zeigen |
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
| `avatar_url` | Text | Pfad des neuen Bildes (`/api/v1/me/avatar?v=<Prüfsumme>`), mit Token abzurufen |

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
| `usage` | Liste von [UsageOut](#usageout) | alle Zähler des Kontos mit Grenze und Füllstand |

### AccountGroupOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `slug` | Text | Kurzname der Gruppe |
| `name` | Text | |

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
| `sort_order` | Zahl | Platz in der Liste, aufsteigend |
| `synonyms` | Liste von [InstrumentSynonymOut](#instrumentsynonymout) | die Synonyme, die für den Aufrufer gelten, alphabetisch |

### InstrumentListOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `instruments` | Liste von [InstrumentOut](#instrumentout) | die Liste in Partiturreihenfolge |
| `can_add` | Bool | ob der Aufrufer die Liste selbst ändern darf: `false` für eine Gruppe in einer Installation mit mehreren Konten |

### InstrumentCreateIn

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text, **Pflicht** | Name ohne Stimmung, ohne Beachtung der Groß- und Kleinschreibung eindeutig |
| `section` | [InstrumentSection](#instrumentsection) | Register, Standard `sonstiges` |
| `after` | Text | Platz: leer für hinter das letzte Instrument des Registers, `start` für ganz oben, sonst die Id des Instruments, dem es folgt |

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
| `name` | Text? | neuer Name ohne Stimmung |
| `section` | [InstrumentSection](#instrumentsection)? | neues Register |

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
| `commit` | Text | kurzer Hash, im öffentlichen Image leer |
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
| `sender` | Text | Absenderadresse, leer solange der Versand aus ist |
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
| `slug` | Text | Kurzname für die Adresse, ohne Angabe aus dem Namen abgeleitet |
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
| `pieces` | Liste von [CatalogPieceOut](#catalogpieceout) | höchstens 200 Stücke nach Titel |
| `total` | Zahl | Zahl aller Referenzstücke, nicht nur der Treffer |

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
| `state` | [ExportState](#exportstate) | Fortschritt |
| `created_at` | Zeitpunkt | |
| `finished_at` | Zeitpunkt? | wann er fertig oder fehlgeschlagen ist |
| `expires_at` | Zeitpunkt? | bis wann das ZIP bereitliegt |
| `size_bytes` | Zahl? | Größe des ZIP |
| `error` | Text? | warum ein Export fehlgeschlagen ist, in der Sprache der Anfrage |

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
| `from_oidc` | Bool | Immer `false`: Mitgliedschaften liegen in der App, der Anbieter vergibt keine. Nur noch für Clients von v1 vorhanden, optional (Voreinstellung `false`), nicht auswerten |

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
| `role_ids` | Liste von UUID | die Rollen des neuen Mitglieds, nur für einen Aufrufer mit `gruppe.rollen` (sonst `403`). Ohne Angabe startet es als `Mitglied` |

### OpenLoansOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `total` | Zahl | Zahl der offenen Ausleihen über alle Arten |
| `phrase` | Text | die Zahlen je Art als Satzteil, leer ohne offene Ausleihen |

### LeaveOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `open_loans` | [OpenLoansOut](#openloansout) | was das Mitglied noch zurückgeben muss, der Austritt gilt trotzdem |

### RoleLogEntry

| Feld | Typ | Bedeutung |
|---|---|---|
| `at` | Zeitpunkt | |
| `actor` | Text | Name des Benutzers, der geändert hat, zum Zeitpunkt der Änderung |
| `action` | Text | `role.create`, `role.update`, `role.delete`, `member.add` (Aufnahme im Web oder durch die Mitgliederverwaltung), `member.roles`, `member.remove`, `member.role_added` und `member.role_removed` (Rolle aus einer Funktion der Mitgliederverwaltung vergeben bzw. entzogen, #714; die Einzelheit nennt Rolle und Funktion), `register.link` (Anmeldung mit einer Person der Mitgliederverwaltung verknüpft) oder `register.unlink` |
| `subject` | Text | Name der Rolle oder des Mitglieds |
| `detail` | Text? | was sich geändert hat, auf Deutsch |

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
| `order` | Zahl | Position unter den Bereichen, kleiner zuerst (die Liste ist schon sortiert); maßgeblich ist die Reihenfolge der Liste, `order` steigt in Listenreihenfolge (#735: Position in der Reihenfolge der Seitenleiste, kein fester Wert des Bereichs) |
| `tiles` | Liste von [OverviewTileOut](#overviewtileout) | Kacheln in der Reihenfolge des Mitglieds (#672), nie leer; ausgeblendete nur mit `include_hidden=true`, dann mit `hidden` markiert |

### OverviewTileOut

Eine Kachel der Übersicht (#668).

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | stabile Kennung, z. B. `scores`, `setlists`, `inventory` |
| `title` | Text | Titel in der Sprache der Anfrage |
| `description` | Text | ein kurzer Satz in der Sprache der Anfrage, kann leer sein |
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
| `status` | Text | `open` oder `in_progress` |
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

Eigene Anordnung der Übersicht einer Gruppe (#672), Body von `PUT /g/{slug}/overview/preferences`. Die Reihenfolge der Bereiche ist nicht Teil davon, sie folgt der Seitenleiste (#735); ein gesendetes Feld `areas` wird ignoriert.

| Feld | Typ | Bedeutung |
|---|---|---|
| `tiles` | Objekt: Bereichsschlüssel zu Liste von Text | Schlüssel der Kacheln je Bereich in der gewünschten Reihenfolge; nicht genannte folgen hinter ihrem Standard-Vorgänger (höchstens 100 je Bereich) |
| `hidden` | Liste von Text | Schlüssel der auszublendenden Kacheln; leer blendet alles ein (höchstens 500) |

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
| `key` | Text | Schlüssel der Art. Derzeit (Modul Organisation): `organisation.tasks` („Meine Aufgaben mit Frist“, Recht `organisation.eigene`, Standard bei neuen Links), `organisation.shifts` („Meine Schichten und Dienste“, `organisation.eigene`), `organisation.events` („Veranstaltungstage der Projekte“, `organisation.lesen`). Weitere Module können Arten ergänzen, die App ignoriert unbekannte Schlüssel nicht, sondern zeigt `label` |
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
| `kinds` | Liste von Text, optional | Schlüssel der Arten. Weggelassen: ein neuer Link nimmt nur `organisation.tasks`, ein bestehender behält seine Auswahl |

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
| `unit` | Text | `€` für einen Betrag, leer für eine Zahl |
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
| `unit` | Text | `€` für Beträge, leer für Zahlen |
| `path` | Text oder `null` | Seite, zu der der Titel führt |
| `note` | Text | kurzer Hinweis, was nicht zählt, kann leer sein |
| `alert_index` | Zahl oder `null` | Nummer der Kategorie, die die Seite als überfällig hervorhebt |

### OverviewSeriesOut

Eine Reihe eines Diagramms.

| Feld | Typ | Bedeutung |
|---|---|---|
| `label` | Text | Name der Reihe |
| `values` | Liste von Zahl oder Dezimaltext | ein Wert je Kategorie: Anzahlen als Zahl, Euro als Dezimaltext |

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
| `detail` | Text | kurzer Zusatz (Empfänger, Grund), kann leer sein |
| `on` | Datum oder `null` | Tag der Frist oder des Termins |
| `on_label` | Text | Wort vor dem Tag (`fällig seit`), leer ohne Tag |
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
| `tags` | Liste von Text | Schlagworte, alphabetisch, ohne Doppelte |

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
| `per_page` | Zahl | Einträge je Seite, die tatsächlich gelten |

### ScoreSetDetail

Ein Notensatz mit Stimmen und Kommentaren. Hat alle Felder von [ScoreSetSummary](#scoresetsummary) und zusätzlich:

| Feld | Typ | Bedeutung |
|---|---|---|
| `files` | Liste von [ScoreFileOut](#scorefileout) | Stimmen in der Reihenfolge einer Partitur |
| `lineup` | Liste von [LineupLineOut](#lineuplineout) | Besetzung in der Reihenfolge einer Partitur, leer ohne Besetzung. Mit Besetzung wird `status` aus den Stimmen berechnet |
| `comments` | Liste von [CommentOut](#commentout) | Kommentare, älteste zuerst |
| `purchase` | [PurchaseOut](#purchaseout)? | Kaufdaten, nur mit `noten.schreiben`, sonst `null`. Neues optionales Feld |
| `short_code` | Text? | Code des Kurzlinks (10 Zeichen, Großbuchstaben), Adresse über `short_link_url` aus `GET /server`. `null`, solange es ihn nicht gibt: `GET /scores/{id}` legt ihn an, außer in einem nur lesbaren Konto. Neues optionales Feld |

### PurchaseOut

Kaufdaten eines Notensatzes, nur für Rollen mit `noten.schreiben`. Antwort von `PUT …/receipt`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `purchase_date` | Datum? | Kaufdatum |
| `purchase_shop` | Text? | Shop oder Verlag, bei dem gekauft wurde |
| `invoice_number` | Text? | Rechnungsnummer |
| `purchase_cost` | Zahl? | Preis in Euro mit zwei Nachkommastellen |
| `receipt_filename` | Text? | Name des Belegs, `null` ohne Beleg |
| `receipt_content_type` | Text? | Medientyp des Belegs |
| `receipt_size_bytes` | Zahl? | Größe des Belegs in Bytes |

### ScoreFileOut

Eine Stimme (PDF-Datei).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Datei |
| `role` | Text | `score` (Partitur), `part` (Stimme) oder `other` (Sonstiges) |
| `instrument_id` | UUID? | Instrument, `null` bei Sonstigem |
| `tuning` | Text? | Stimmung der Stimme, zum Beispiel `B` oder `Es`, `null` ohne Stimmung (neu, #282) |
| `part` | Text? | Stimmbezeichnung, zum Beispiel `2`, `Solo` oder `1+2`, `null` ohne Bezeichnung (neu, #282) |
| `part_number` | Zahl? | aus `part` abgeleitet: die Nummer, wenn `part` eine Zahl ist, sonst `null` (bei `Solo`, `1+2`, ohne Bezeichnung und bei der Partitur). Bleibt für ältere Clients erhalten |
| `label` | Text | Anzeigename: Instrument mit Stimmung und Stimmbezeichnung, zum Beispiel `Klarinette in B 2`, oder `Sonstiges` |
| `filename` | Text | Name, den der Download bekommt: `<Archivnr>_<Titel>_<Stimme>.pdf` |
| `page_count` | Zahl | Seitenzahl |
| `size_bytes` | Zahl | Größe der gespeicherten Datei in Bytes (`sha256` hat nur `SyncFile`) |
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
| `part_count` | Zahl | Zahl der Stimmen: `max(1, len(parts))`, 1 bis 99. Für ältere Clients erhalten |
| `missing_parts` | Liste von Text | Bezeichnungen der Stimmen, die noch fehlen, leer wenn alles da ist (neu, #282) |
| `missing` | Liste von Zahlen | die Zahlen unter `missing_parts` (`[1]` bei einer Zeile mit einer Stimme). Bezeichnungen wie `Solo` erscheinen hier nicht, ältere Clients sehen sie nur in `missing_parts` |

### LineupInputBody

Anfrage von `PUT /g/{slug}/scores/{score_set_id}/lineup`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `lines` | Liste von [LineupLineInput](#lineuplineinput) | ja | die vollständige Besetzung, leer entfernt sie |

### LineupLineInput

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `instrument_id` | UUID | ja | Instrument, höchstens einmal je Stimmung |
| `tuning` | Text? | nein | Stimmung der Zeile, höchstens 20 Zeichen (neu, #282) |
| `parts` | Liste von Text? | nein | Stimmbezeichnungen, höchstens 99 mit je höchstens 20 Zeichen. Leer oder fehlend bedeutet eine Stimme (neu, #282) |
| `part_count` | Zahl | nein | Anzahl der Stimmen, 1 bis 99, Standard 1 (bei der Partitur immer 1). Nur für ältere Clients: Ist `parts` gesetzt, hat `parts` Vorrang, sonst heißen die Stimmen `1` bis `part_count` |

### CommentOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Kommentars |
| `author_id` | UUID? | Autor, `null`, wenn der Benutzer nicht mehr existiert |
| `author_name` | Text? | Anzeigename des Autors |
| `body` | Text | Text des Kommentars |
| `created_at` | Zeitpunkt | wann geschrieben |

### ScoreSetInput

Anfrage von `POST` und `PUT /g/{slug}/scores…`. Beim Anlegen mit `piece_id` werden die Stückfelder ignoriert, beim `PUT` wird `piece_id` ignoriert. Ein `PUT` ersetzt alle Felder, was fehlt, wird leer.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `piece_id` | UUID? | nein | vorhandenes Stück verwenden (nur beim Anlegen): ein Stück des eigenen Kontos oder des Referenzkatalogs, ein Stück eines anderen Kontos gibt `404` |
| `title` | Text | ja, außer mit `piece_id` | Titel des Stücks |
| `composer` | Text? | nein | Komponist |
| `arranger` | Text? | nein | Arrangeur |
| `publisher` | Text? | nein | Verlag |
| `genre` | Text? | nein | Genre |
| `gema_work_number` | Text? | nein | GEMA-Werknummer |
| `duration_seconds` | Zahl? | nein | Dauer in Sekunden, 0 oder mehr |
| `difficulty` | Text? | nein | Schwierigkeit |
| `tempo_bpm` | Zahl? | nein | Tempo in Schlägen pro Minute, 1 bis 400, sonst `422`. Neues optionales Feld, siehe unten |
| `time_signature` | Text? | nein | Taktart, z. B. `6/8`. Neues optionales Feld, siehe unten |
| `musical_key` | Text? | nein | klingende Tonart, nur als Code (`Eb`, `F#m`, `Bb`, `B` = H-Dur), ein unbekannter Code gibt `422`. Neues optionales Feld, siehe unten |
| `tags` | Liste von Text | nein | Schlagworte, Standard `[]`, leere Einträge entfallen |
| `archive_number` | Text? | nein | Archivnummer, in der Gruppe eindeutig |
| `storage_location` | Text? | nein | Lagerort |
| `publisher_url` | Text? | nein | Adresse der Verlagsseite, nur `http` oder `https` mit Host, höchstens 2000 Zeichen, sonst `422`. Leerer Text oder `null` löscht sie. Neues optionales Feld, siehe unten |
| `recording_url` | Text? | nein | Adresse einer Aufnahme, Regeln wie bei `publisher_url`. Neues optionales Feld, siehe unten |
| `status` | [ScoreSetStatus](#scoresetstatus) | nein | Standard `complete` |
| `purchase` | [PurchaseInput](#purchaseinput)? | nein | Kaufdaten. Weggelassen oder `null` bleiben die gespeicherten unverändert (Ausnahme vom Ersetzen aller Felder). Neues optionales Feld |

Ausnahme vom Ersetzen beim `PUT`: `tempo_bpm`, `time_signature`, `musical_key`, `publisher_url` und `recording_url` werden nur übernommen, wenn sie im Request vorkommen. Fehlen sie, bleibt der gespeicherte Wert, so löschen ältere Clients nichts. `null` löscht den Wert.

### PurchaseInput

Ersetzt alle vier Felder, der Beleg bleibt.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `purchase_date` | Datum? | nein | Kaufdatum |
| `purchase_shop` | Text? | nein | Shop aus der Shop-Liste der Gruppe (`GET /g/{slug}/shops`), höchstens 200 Zeichen. Ein anderer Wert gibt `422`, außer das Objekt hatte ihn schon (#490) |
| `invoice_number` | Text? | nein | Rechnungsnummer, höchstens 200 Zeichen |
| `purchase_cost` | Zahl? | nein | Preis in Euro, 0 bis 99999999,99, höchstens zwei Nachkommastellen |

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
| `data` | Objekt | Einzelheiten: bei `updated` `{"changes": {Feld: [alt, neu]}}`, bei `files_*` `{"files": [...]}`, bei Ausleihen Empfänger und Daten (Empfänger, Kontakt und Zustand nur mit dem Ausleihrecht; `condition` ist ein Wert von [Condition](#condition), bei Ereignissen vor #492 der damals eingetragene Text). Bei Ausgaben eines Gegenstands durch eine andere Gruppe fehlen `recipient_name`, `recipient_kind`, `recipient_contact` und `note`, dafür steht `lending_group` (Name der ausgebenden Gruppe). `confirmed` hat die Daten der Ausleihe plus `terms` (Bezeichnung des Bereichs der Leihbedingungen oder `null`), ohne Ausleihrecht nur Daten und `terms`. Bei Gegenständen: `created` und `deleted` mit Bezeichnung, Inventarnummer, Kategorie, Menge, Einheit und Standort, `updated` mit `changes` (Schlüssel `name`, `number`, `manufacturer`, `model`, `serial_number`, `quantity`, `unit`, `condition` als deutscher Name, `location`, `last_checked_on`, `replacement_value`, `note`, `purchase_date`, `purchase_shop`, `invoice_number`, `purchase_cost`, `receipt_filename`, `category` als Name und `details.<Schlüssel>` für Felder der Gegenstandsart), `retired` mit `{on, reason}`, `restored` mit `{on}`, `moved` mit `{from, to}` (Gruppennamen), `counted` (Inventur) mit `scope` (Bereich und Ort auf Deutsch, z. B. „Instrumente · Probenraum“ oder „Gesamtes Inventar“), `result` (auf Deutsch: „gefunden“, „fehlt“, „gefunden, nicht auf der Liste“ oder „3 von 5 Stück“), `condition` (deutscher Name) und, falls vorhanden, `note`. Einträge ab #581 haben zusätzlich die Rohwerte `area` (Schlüssel der Gegenstandsart oder `null`), `location` (Text oder `null`), `counted`, `expected` (Zahlen), `unit` (Text) und `single` (Wahrheitswert); diese Felder kommen hinzu, keines fällt weg |
| `note` | Text? | Notiz, bei `correction` der Text |

### EventPageOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [EventOut](#eventout) | Einträge, neueste zuerst, 25 je Seite |
| `total` | Zahl | Zahl aller Einträge (mit Filter) |
| `page` | Zahl | Seite |
| `pages` | Zahl | Zahl der Seiten |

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
| `recipient_register_person_id` | UUID? | Person des Mitgliederregisters bei `register`, sonst `null`. Neues Feld (#721) |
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
| `total` | Zahl | Zahl aller Treffer |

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
| `total` | Zahl | Zahl aller Treffer |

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
| `text` | Text | schlichter Text, leer ohne Bedingungen. Leerzeilen trennen Absätze, eine Zeile mit `# ` am Anfang ist eine Überschrift |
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
| `recipient` | Text | ohne `register_person_id` | Name, höchstens 200 Zeichen, Standard leer. Passt er genau auf ein Mitglied, wird es `member`; passt er genau auf eine Person des Mitgliederregisters (bei eingeschaltetem Modul), wird es `register`, sonst `text`. Fehlen `recipient` und `register_person_id`, antwortet der Server mit `422` „Bitte angeben, wer es bekommt.“ |
| `register_person_id` | UUID? | nein | Person des Mitgliederregisters der Gruppe (`recipient_kind` = `register`). Braucht das Modul Mitgliederverwaltung, sonst und bei einer Person eines anderen Vereins `422`. Ersetzt `recipient`. Neues optionales Feld (#721) |
| `contact` | Text? | nein | Kontakt, höchstens 200 Zeichen, nur für Freitext-Empfänger |
| `issued_on` | Datum? | nein | Standard heute |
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
| `issued_on` | Datum? | nein | Standard heute |
| `due_on` | Datum? | nein | geplante Rückgabe, nicht vor der Ausgabe, leer für ohne Termin |
| `note` | Text? | nein | Notiz für jede Ausleihe, höchstens 2000 Zeichen |
| `with_parts` | Wahrheitswert | nein | Standard `false`. `true` gibt die Teile von Sätzen mit ihrem Hauptobjekt aus. Ein Teil, das auch in `items` steht, geht einmal aus, mit eigenem Zustand |
| `override_reservation` | Wahrheitswert | nein | Standard `false`. `true` gibt auch aus, wenn ein Projekt das Objekt für den Zeitraum vorgemerkt hat (#453). Nur für Nutzer mit `organisation.schreiben` oder `inventar.schreiben` (in der Gruppe, die vorgemerkt hat), sonst bleibt das Objekt in `skipped`. Neues optionales Feld |
Fehlen `recipient` und `membership_id`, antwortet der Server mit `422`.

### LoanManyLineInput

Ein Objekt in `LoanManyInput.items`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `object_id` | UUID | ja | das Objekt |
| `condition` | [Condition](#condition)? | nein | Zustand bei der Ausgabe für dieses Objekt: Wert oder deutsche Bedeutung (`Gut`), anderes `422` |
| `quantity` | Zahl | nein | Einheiten eines Bestands, mindestens 1, Standard 1, höchstens die freien Einheiten; Einzelstücke nehmen nur 1. Neues optionales Feld |

### LoanManyOut

Antwort von `POST /g/{slug}/loans/batch`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `loans` | Liste von [LoanOut](#loanout) | Ausleihen der gesendeten Objekte, die ausgegeben wurden, in der Reihenfolge von `items`. Ein mitgesendetes Teil steht gleich nach seinem Hauptobjekt |
| `parts` | Liste von [LoanOut](#loanout) | Ausleihen von Teilen, die nicht gesendet wurden und mit ihrem Hauptobjekt ausgegeben wurden; leer ohne `with_parts` |
| `skipped` | Liste von [LoanSkippedOut](#loanskippedout) | Objekte, die nicht ausgegeben wurden (gesendete und Teile), je mit Grund |

Bei `422`, weil kein Objekt ausgegeben werden konnte, ist `detail` kein Text, sondern `{"message": Text, "skipped": [LoanSkippedOut]}`.

### LoanSkippedOut

Ein Objekt, das nicht ausgegeben wurde.

| Feld | Typ | Bedeutung |
|---|---|---|
| `object_id` | UUID | das Objekt |
| `label` | Text | Name des Objekts, „Unbekanntes Objekt“ bei einer ID, die die Gruppe nicht sieht (unbekannt oder fremd) |
| `reason` | Text | Grund in der Sprache der Anfrage, zum Beispiel schon ausgegeben, ausgesondert oder „Nicht gefunden.“ |
| `reserved` | Wahrheitswert | `true`, wenn ein Projekt das Objekt für den Zeitraum vorgemerkt hat und der Nutzer es mit `override_reservation` trotzdem ausgeben dürfte; `reason` nennt Projekt und Zeitraum. Neues Feld, Standard `false` |
### IssueInput

Anfrage von `POST /g/{slug}/inventory/items/{item_id}/loans`. Der Gegenstand steht im Pfad, die Art `inventar.item` ist fest.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `recipient` | Text | ohne `register_person_id` | Name, höchstens 200 Zeichen, Standard leer. Passt er genau auf ein Mitglied, wird es `member`; passt er genau auf eine Person des Mitgliederregisters (bei eingeschaltetem Modul), wird es `register`, sonst `text`. Fehlen `recipient` und `register_person_id`, antwortet der Server mit `422` „Bitte angeben, wer es bekommt.“ |
| `register_person_id` | UUID? | nein | Person des Mitgliederregisters der Gruppe (`recipient_kind` = `register`). Braucht das Modul Mitgliederverwaltung, sonst und bei einer Person eines anderen Vereins `422`. Ersetzt `recipient`. Neues optionales Feld (#721) |
| `contact` | Text? | nein | Kontakt, höchstens 200 Zeichen, nur für Freitext-Empfänger |
| `issued_on` | Datum? | nein | Standard heute |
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
| `returned_on` | Datum? | nein | Standard heute, nicht vor der Ausgabe |
| `condition` | [Condition](#condition)? | nein | Zustand bei der Rückgabe: Wert oder deutsche Bedeutung (`Gut`), anderes `422` |
| `note` | Text? | nein | Notiz, höchstens 2000 Zeichen |
| `quantity` | Zahl? | nein | nur für Bestände: Einheiten, die zurückkommen, mindestens 1, höchstens die ausgegebenen der Ausleihe. Leer heißt alle. Bei weniger bleibt der Rest als offene Ausleihe unter der alten Id, die Antwort ist die neue, geschlossene Ausleihe. Neues optionales Feld |

### HandoverReturnInput

Anfrage von `POST /g/{slug}/loans/{loan_id}/handover` (#925).

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `returned_on` | Datum? | nein | Standard heute, nicht vor der Ausgabe, gilt für alle Zeilen |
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
| `issued_on` | Datum? | nein | nur bei `issue`, Standard heute |
| `due_on` | Datum? | nein | nur bei `issue`, geplante Rückgabe, nicht vor der Ausgabe |
| `condition` | [Condition](#condition)? | nein | nur bei `issue`, Zustand bei der Ausgabe für alle Gegenstände: Wert oder deutsche Bedeutung (`Gut`), anderes `422` |
| `note` | Text? | nein | nur bei `issue`, Notiz für alle Ausleihen, höchstens 2000 Zeichen |
| `returned_on` | Datum? | nein | nur bei `return`, Standard heute |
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

Antwort von `POST /g/{slug}/inventory/loans/batch`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `loans` | Liste von [LoanOut](#loanout) | Ausleihen der gesendeten Gegenstände, in der Reihenfolge von `items` (ohne Dubletten). Ein gesendetes Teil, dessen Hauptgegenstand mit `with_parts` ebenfalls gesendet wurde, steht bei der Ausgabe in `parts` |
| `parts` | Liste von [LoanOut](#loanout) | Ausleihen der Teile, die mit ausgegeben oder zurückgenommen wurden; leer ohne `with_parts` |
| `skipped` | Liste von Text | nur bei der Ausgabe: je nicht ausgegebenem Teil ein Text (Sprache der Anfrage) aus Bezeichnung und Grund; leer sonst |

Bei `422` ist `detail` kein Text, sondern `{"message": Text, "problems": [{"item_id": UUID, "label": Text, "error": Text}]}`: `label` ist Inventarnummer und Name (leer bei einem unbekannten Gegenstand), `error` der Grund in der Sprache der Anfrage.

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
| `recordings` | Liste von [RecordingOut](#recordingout) | Aufnahmen zur Setlist, in der gespeicherten Reihenfolge, leer wenn keine, bei einer Mappe immer leer (Aufnahmen gibt es nur für Auftritte). Auch im Sync (`GET /changes`). Neues Feld |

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

Anfrage von `POST` und `PUT /g/{slug}/setlists…`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text | ja | Name, mindestens ein Zeichen |
| `kind` | [SetlistKind](#setlistkind) | ja | `event` oder `repertoire` für eine Mappe. Nach dem Anlegen nicht mehr änderbar |
| `type_id` | UUID? | nein | Typ des Auftritts, einer der Typen der Gruppe. Weggelassen: beim Anlegen der erste Typ, beim Ändern bleibt der Typ. Bei einer Mappe ignoriert. Ein Typ einer anderen Gruppe oder ein unbekannter ergibt `422`, ein anderer Typ bei einer gespielten Setlist `409`. Neues optionales Feld |
| `event_date` | Datum? | nein | Tag der Veranstaltung, bei einer Mappe ignoriert |
| `location` | Text? | nein | Ort, bei einer Mappe ignoriert |
| `sort_mode` | [SetlistSortMode](#setlistsortmode)? | nein | Reihenfolge der Stücke einer Mappe. Weggelassen: behalten (bei neuen `manual`). Andere Setlists sind immer `manual`. Neues optionales Feld |
| `entries` | Liste von [EntryInput](#entryinput)? | nein | alle Einträge in Reihenfolge. Weggelassen oder `null`: Einträge unverändert (beim Anlegen: leer). `[]`: alle entfernen. Bei einer gespielten Setlist muss es fehlen |
| `template_id` | UUID? | nein | Nur beim Anlegen: Vorlage, deren Einträge die neue Setlist bekommt (#854). Eine Setlist-Vorlage für `event`, eine Mappen-Vorlage für `repertoire`, sonst `422`; nicht zusammen mit `entries`. Beim Ändern ignoriert. Neues optionales Feld |
| `recordings` | Liste von [RecordingInput](#recordinginput)? | nein | alle Aufnahmen, höchstens 10. Weggelassen oder `null`: unverändert (beim Anlegen: keine). `[]`: alle löschen. Ersetzt die ganze Liste. Auch bei gespielten Setlists erlaubt. Nur für Auftritte: nicht leer bei einer Mappe (`kind` = `repertoire`) ergibt `422`. Zum alleinigen Ändern gibt es `PUT …/recordings`. Neues optionales Feld |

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

### ChangesOut

Antwort von `GET /g/{slug}/changes`.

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

### SyncFile

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Datei |
| `role` | Text | `score`, `part` oder `other` |
| `instrument_id` | UUID? | Instrument der Stimme |
| `tuning` | Text? | Stimmung der Stimme (neu, #282) |
| `part` | Text? | Stimmbezeichnung, zum Beispiel `2`, `Solo`, `1+2` (neu, #282) |
| `part_number` | Zahl? | aus `part` abgeleitete Stimmnummer, `null` bei Bezeichnungen ohne Zahl. Für ältere Clients erhalten |
| `label` | Text | Instrument mit Stimmung und Bezeichnung, zum Beispiel `Klarinette in B 2` |
| `filename` | Text | Name zum Speichern |
| `page_count` | Zahl | Seiten |
| `size_bytes` | Zahl | Größe der gespeicherten Datei in Bytes. Der Download ohne `metadata` hat genau diese Größe, mit `metadata=true` kann die Kopie abweichen |
| `sha256` | Text | SHA-256 der gespeicherten Datei (hex). Gleiche Prüfsumme heißt gleiche Datei: Die App speichert nach Inhalt und lädt nur, was sie noch nicht hat. Der Download ohne `metadata` hat genau diese Prüfsumme und lässt sich damit prüfen, die Kopie mit `metadata=true` nicht |
| `own` | Bool | Stimme eines Instruments des Mitglieds |
| `download_path` | Text | Pfad des PDFs, mit demselben Token abrufen. Unterstützt `Range` |

### DeletedOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | Text | `score_set` oder `setlist` |
| `id` | UUID | Id des gelöschten Objekts |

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
| `download_path` | Text | Pfad zum Laden des PDFs (`/api/v1/g/{slug}/scores/{id}/files/{file_id}`), mit demselben Token |

---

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
| `tutti` | Text | Wert in Tutti, wie angezeigt, leer ohne Wert |
| `forscore` | Text | Wert aus forScore, wie angezeigt |
| `action` | Text | `fill` (Feld war leer, wird gefüllt), `keep` (Tutti-Wert bleibt) oder `take` (forScore-Wert ersetzt den Tutti-Wert) |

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

### Review

Antwort von `GET /g/{slug}/imports/{job_id}/review`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `job` | [ImportJobOut](#importjobout) | der Auftrag |
| `suggested_title` | Text? | vorgeschlagener Titel |
| `suggested_composer` | Text? | vorgeschlagener Komponist |
| `suggested_arranger` | Text? | vorgeschlagener Arrangeur |
| `suggestion_confidence` | Zahl? | Sicherheit der Vorschläge, 0 bis 1 (0,9 mit Komponist oder Arrangeur, 0,7 nur Titel, 0,6 nur Komponist oder Arrangeur), `null` ohne Vorschlag |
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
| `part_number` | Zahl? | aus `part` abgeleitete Stimmnummer, `null` bei Bezeichnungen ohne Zahl. Für ältere Clients erhalten |
| `pages` | Liste von Zahl | Seiten des PDFs (ab 1), die zur Stimme gehören |
| `confidence` | Zahl | Sicherheit 0 bis 1, der niedrigste Wert ihrer Seiten |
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
| `title` | Text | bei neuem Stück | Titel des neuen Stücks, sonst ignoriert. Standard leer |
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
| `part_number` | Zahl? | nein | Stimmnummer 1 bis 99, nur für ältere Clients. Mit `part` hat `part` Vorrang |
| `pages` | Liste von Zahl | ja | Seiten des PDFs (ab 1) für diese Stimme, jede Seite höchstens in einer Stimme |
| `discard` | Wahrheitswert | nein | die Stimme weglassen, Standard `false` |
| `learn_synonym` | Text? | nein | Text (höchstens 60 Zeichen), der als Synonym des Instruments gemerkt wird |

### Confirmed

| Feld | Typ | Bedeutung |
|---|---|---|
| `score_set_id` | UUID | der Notensatz, der die Stimmen bekommen hat (neu oder vorhanden) |

---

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
| `label_width_mm` | Zahl | Breite eines Etiketts in Millimetern |
| `label_height_mm` | Zahl | Höhe eines Etiketts in Millimetern |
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
| `query` | Text | Suchbegriff wie `q` der Notenliste, bis 200 Zeichen |
| `composer` | Text | Nur dieser Komponist |
| `genre` | Text | Nur dieses Genre |
| `status` | `complete`, `incomplete`, `missing` | Nur Notensätze mit diesem Status |
| `loan` | `lent`, `overdue` | Nur ausgeliehene bzw. überfällige |
| `archive_from` | Text | Erste Archivnummer, einschließlich; gilt nur für die Filter, nicht für `score_set_ids` |
| `archive_to` | Text | Letzte Archivnummer, einschließlich; gilt nur für die Filter |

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

Body von `PATCH /g/{slug}/inventory/categories/{category_id}`. Alle Felder sind optional. Bei `name` und `number_prefix` lassen ein fehlendes Feld **und** `null` den Wert unverändert, sie lassen sich nicht leeren. Bei `check_interval_months`, `check_kinds` und `check_intervals` behält ein fehlendes Feld den Wert, `null` löscht ihn bzw. leert die Liste. Bestehende Inventarnummern ändern sich nicht, Gegenstände behalten Prüfart und Prüfintervall, auch wenn sie nicht mehr in der Liste stehen.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text? | nein | Neuer Name, höchstens 100 Zeichen, im Bereich eindeutig (sonst `409`) |
| `number_prefix` | Text? | nein | Neues Präfix, Regeln wie bei [CategoryInput](#categoryinput) |
| `check_interval_months` | Zahl? | nein | Standard-Prüfintervall in Monaten, 1 bis 120. Fehlt das Feld, bleibt es, `null` löscht es. Ohne `check_intervals` im Body kommt ein neuer Wert in die Liste, sonst muss er darin stehen (`422`). Fällt das bisherige Standardintervall mit einem neuen `check_intervals` aus der Liste und fehlt `check_interval_months`, wird es geleert |
| `check_kinds` | Liste von Text? | nein | Wie bei [CategoryInput](#categoryinput), ersetzt die Liste. Fehlt das Feld, bleibt sie, `null` leert sie |
| `check_intervals` | Liste von Zahl? | nein | Wie bei [CategoryInput](#categoryinput), ersetzt die Liste. Fehlt das Feld, bleibt sie, `null` leert sie |
| `size_options` | Liste von Text? | nein | Wie bei [CategoryInput](#categoryinput). Fehlt das Feld, bleibt es, `null` löscht die Liste. Gegenstände behalten ihre Größen |
| `free_fields` | Liste von Text? | nein | Wie bei [CategoryInput](#categoryinput). Ersetzt die gespeicherten Schlüssel. Fehlt das Feld, bleibt es, `null` leert die Liste (alle Listen geschlossen) |
| `value_options` | Objekt? | nein | Wie bei [CategoryInput](#categoryinput). Fehlt das Feld, bleibt es, `null` leert alle Listen außer der Größe (`size_options`) und den Einheiten. Gesendet ersetzt es die Listen, die Einheiten nur, wenn der Schlüssel `unit` dabei ist (#527) |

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
| `purchase_cost` | Zahl? | Preis in Euro mit zwei Nachkommastellen |
| `receipt_filename` | Text? | Name des Belegs, `null` ohne Beleg. Der Beleg ist das Dokument, das als Rechnung des Kaufs markiert ist (`AttachmentOut.purchase_receipt`) |
| `receipt_content_type` | Text? | Medientyp des Belegs |
| `receipt_size_bytes` | Zahl? | Größe des Belegs in Bytes |
| `receipt_attachment_id` | UUID? | Id des Belegs unter `attachments`, seine Datei unter `file_url`. `null` ohne Beleg. Neues optionales Feld |

### ItemPurchaseInput

Kaufdaten in `ItemInput` und `ItemPatch`. Ersetzt alle vier Felder, ein weggelassenes Feld wird geleert, der Beleg bleibt. Ein Kaufdatum in der Zukunft gibt `422`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `purchase_date` | Datum? | nein | Kaufdatum |
| `purchase_shop` | Text? | nein | Shop aus der Shop-Liste der Gruppe (`GET /g/{slug}/shops`), höchstens 200 Zeichen. Ein anderer Wert gibt `422`, außer das Objekt hatte ihn schon (#490) |
| `invoice_number` | Text? | nein | Rechnungsnummer, höchstens 200 Zeichen |
| `purchase_cost` | Zahl? | nein | Preis in Euro, 0 bis 99999999,99, höchstens zwei Nachkommastellen |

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
| `replacement_value` | Zahl? | Wiederbeschaffungswert in Euro mit zwei Nachkommastellen |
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
| `file_url` | Text | Pfad der Datei (`…/attachments/{id}/file`), antwortet auf `Range` |
| `preview_url` | Text? | Pfad der JPEG-Vorschau, `null` ohne Vorschau |
| `created_at` | Zeitpunkt | Hochgeladen |
| `updated_at` | Zeitpunkt | Zuletzt geändert |

### AttachmentPatch

Body von `PATCH …/inventory/items/{item_id}/attachments/{attachment_id}`. Fehlende Felder bleiben unverändert.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `title` | Text? | nein | Titel, höchstens 200 Zeichen, leer oder `null` entfernt ihn |
| `position` | Zahl? | nein | Reihenfolge, 0 bis 10000 |
| `is_cover` | Wahrheitswert? | nein | `true` macht das Foto zum Titelbild, das bisherige verliert es. Nur für Fotos |
| `purchase_receipt` | Wahrheitswert? | nein | `true` markiert das Dokument als Rechnung des Kaufs, `false` hebt auf. `true` nur für Dokumente |
| `maintenance_id` | UUID? | nein | Wartungseintrag desselben Gegenstands, `null` löst die Verknüpfung. Nur die primäre Gruppe darf sie setzen |

### InventoryChangesOut

Antwort von `GET /g/{slug}/inventory/changes`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `cursor` | Text | Undurchsichtiger Cursor für den nächsten Aufruf als `since`. Die App speichert ihn erst, wenn sie die Seite übernommen hat |
| `has_more` | Bool | Es folgt sofort eine weitere Seite |
| `full` | Bool | Die Antwort gehört zu einem vollständigen Abgleich (ohne `since` begonnen). Nach dessen letzter Seite (`has_more` falsch) löscht die App alle Gegenstände und Kategorien, die der Vollabgleich nicht genannt hat |
| `items` | Liste von [ItemOut](#itemout) | Neue oder geänderte Gegenstände, eigene und freigegebene, auch ausgesonderte, in der Form der Gegenstandsliste |
| `categories` | Liste von [CategoryOut](#categoryout) | Neue oder geänderte Kategorien, nur die eigenen der Gruppe |
| `deleted` | Liste von [InventoryDeletedOut](#inventorydeletedout) | Einträge, die für die Gruppe weg sind |

### InventoryDeletedOut

Ein Gegenstand oder eine Kategorie, den die Gruppe nicht mehr sieht: gelöscht, umgebucht oder nicht mehr freigegeben (eine Kategorie nur gelöscht).

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | Text | `item` oder `category` |
| `id` | UUID | Id des Gegenstands bzw. der Kategorie |

### ItemPage

Eine Seite der Gegenstandsliste, Antwort von `GET /g/{slug}/inventory/items`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `items` | Liste von [ItemOut](#itemout) | Gegenstände der Seite |
| `total` | Zahl | Zahl aller Treffer über alle Seiten |
| `page` | Zahl | Seite, ab 1 |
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
| `replacement_value` | Zahl? | nein | Euro, 0 bis 99999999,99, höchstens zwei Nachkommastellen |
| `details` | Objekt | nein | Zusatzfelder des Bereichs (Schlüssel aus `AreaOut.fields`, Wert Text oder `null`), Standard `{}`. Ein unbekannter Schlüssel gibt `422` |
| `instrument_id` | UUID? | nein | Instrument der Instrumentenliste, nur im Bereich `instrument` |
| `note` | Text? | nein | Bemerkung, höchstens 5000 Zeichen |
| `purchase` | [ItemPurchaseInput](#itempurchaseinput)? | nein | Kaufdaten |
| `parent_id` | UUID? | nein | Hauptgegenstand eines Satzes der Gruppe: der neue Gegenstand wird gleich als Teil in den Satz gelegt, mit den Regeln von `ItemPatch.parent_id`. Lehnt der Satz ab, gibt es `422` und es entsteht nichts (#631). Neues optionales Feld |

### PartsInput

Body von `POST /g/{slug}/inventory/items/{item_id}/parts` (neu, #631).

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `item_ids` | Liste von UUID | ja | Ids der Gegenstände, die Teile des Satzes werden, 1 bis 100, eine doppelte Id zählt einmal. Alles oder nichts: lehnt der Satz eine Id ab, antwortet `422` mit `detail` `{message, problems}` und nichts ändert sich. Je abgelehnter Id steht in `problems` ein Eintrag `{item_id, label, error}` (`label` ist die Inventarnummer, bei unbekannter oder fremder Id leer). Eine leere Liste oder mehr als 100 Ids gibt `422` als Schema-Fehler |

### ItemPatch

Body von `PATCH /g/{slug}/inventory/items/{item_id}`. Alle Felder sind optional. Ein fehlendes Feld bleibt unverändert, `null` leert das Feld. Ausnahmen: `name` und `quantity` lassen sich nicht leeren (`null` gibt `422`), eine leere oder `null`-Nummer behält die bisherige, `unit` mit `null` wird `Stück`. Ein `area` gibt es nicht, der Bereich ändert sich nie. Längen und Wertebereiche wie bei [ItemInput](#iteminput).

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `name` | Text? | nein | Bezeichnung, höchstens 200 Zeichen |
| `number` | Text? | nein | Inventarnummer, höchstens 32 Zeichen, vergeben gibt `409` |
| `category_id` | UUID? | nein | Neue Kategorie, `null` entfernt sie. Bei einem freigegebenen Gegenstand nur, wenn die Freigabe ihn weiter abdeckt, sonst `422` |
| `manufacturer` | Text? | nein | Hersteller, aus der Liste des Bereichs; ein anderer Wert gibt `422`, außer der Gegenstand hatte ihn schon (#490) |
| `model` | Text? | nein | Modell, aus der Liste des Herstellers; ein anderer Wert gibt `422`, außer der Gegenstand hatte Hersteller und Modell schon (#490) |
| `serial_number` | Text? | nein | Seriennummer |
| `quantity` | Zahl? | nein | Menge, 0 bis 1000000 (0 ist ein leerer Bestand, #483) |
| `unit` | Text? | nein | Einheit, Regeln wie bei [ItemInput](#iteminput); die bisherige Einheit des Gegenstands bleibt erlaubt (#527) |
| `condition` | [Condition](#condition)? | nein | Zustand |
| `location` | Text? | nein | Standort, aus der Liste der Gruppe; ein anderer Wert gibt `422`, außer der Gegenstand hatte ihn schon (#490) |
| `last_checked_on` | Datum? | nein | Letzte Prüfung, nicht in der Zukunft |
| `check_interval_months` | Zahl? | nein | Prüfintervall in Monaten, eines der `check_intervals` der Kategorie, `null` löscht es. Ein unverändert gesendeter Wert, der nicht mehr in der Liste steht, bleibt; ein anderer gibt `422` |
| `check_kind` | Text? | nein | Prüfart aus den `check_kinds` der Kategorie, `null` löscht sie. Ein unverändert gesendeter Wert außerhalb der Liste bleibt, ein anderer gibt `422` |
| `replacement_value` | Zahl? | nein | Wiederbeschaffungswert in Euro |
| `details` | Objekt? | nein | Ersetzt **alle** Zusatzfelder, nicht gesendete werden geleert, `null` leert alle |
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
| `cost` | Zahl? | Kosten in Euro mit zwei Nachkommastellen |
| `next_due_on` | Datum? | vereinbarter Termin der nächsten Prüfung, geht dem Intervall vor, solange der Eintrag der jüngste abgeschlossene ist |
| `note` | Text? | Bemerkung |
| `report` | [ReportKind](#reportkind)? | gesetzt, wenn ein Mitglied den Eintrag unter „Meine Ausrüstung“ gemeldet hat, sonst `null` |
| `reported_by` | Text? | Name des meldenden Mitglieds, `null` ohne Meldung, wenn das Mitglied die Gruppe verlassen hat oder einer anderen Gruppe angehört |
| `reported_by_group` | Text? | Name der Gruppe, die den Gegenstand ausgegeben hat, wenn das meldende Mitglied zu einer Partnergruppe gehört (Name dann nicht sichtbar), sonst `null` |
| `report_text` | Text? | Text der Meldung, wie das Mitglied ihn geschickt hat, unveränderlich; `null` ohne Meldung. Das Mitglied sieht nur diesen Text, nie `description` |
| `created_at` | Zeitpunkt | Angelegt |
| `updated_at` | Zeitpunkt | Zuletzt geändert |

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
| `cost` | Zahl? | nein | Euro, 0 bis 99999999,99, höchstens zwei Nachkommastellen |
| `next_due_on` | Datum? | nein | Vereinbarter Termin der nächsten Prüfung |
| `note` | Text? | nein | Höchstens 5000 Zeichen |
| `check_kind` | Text? | nein | Prüfart, höchstens 100 Zeichen, nur bei `inspection` (bei anderen Arten verworfen): eine der `check_kinds` der Kategorie des Gegenstands, sonst `422` |

### MaintenancePatch

Body von `PATCH /g/{slug}/inventory/maintenance/{maintenance_id}`. Alle Felder optional, Längen und Bereiche wie bei [MaintenanceInput](#maintenanceinput). Ein fehlendes Feld bleibt, `null` leert ein optionales Feld. `kind`, `status`, `description` und `reported_on` lassen sich nicht leeren (`422`). Geprüft wird der Stand nach der Änderung.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `kind` | [MaintenanceKind](#maintenancekind)? | nein | Art |
| `status` | [MaintenanceStatus](#maintenancestatus)? | nein | Stand |
| `description` | Text? | nein | Schaden oder Arbeit |
| `reported_on` | Datum? | nein | Tag der Meldung |
| `done_on` | Datum? | nein | Tag der Erledigung |
| `result` | Text? | nein | Ergebnis |
| `provider` | Text? | nein | Firma oder Person |
| `invoice_number` | Text? | nein | Rechnungsnummer |
| `cost` | Zahl? | nein | Kosten in Euro |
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
| `cost` | Text? | Euro mit Cent als Text, z. B. `120.50` |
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
| `confirmed_at` | Zeitpunkt oder `null` | wann das Mitglied Empfang und Leihbedingungen bestätigt hat, `null` vorher |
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
| `text` | Text | schlichter Text der Bedingungen, nie leer |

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

### CountDetailOut

Alle Felder von [CountOut](#countout) (`id`, `area`, `location`, `scope`, `note`, `started_at`, `started_by_id`, `finished_at`, `finished_by_id`, `summary`), dazu:

| Feld | Typ | Bedeutung |
|---|---|---|
| `entries` | Liste von [CountEntryOut](#countentryout) | Einträge, nach Inventarnummer |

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
| `expected_quantity` | Zahl | Soll-Menge, 0 für einen zunächst nicht gelisteten Gegenstand |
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
| `query` | Text | Suchbegriff der Gegenstandsliste, bis 200 Zeichen |
| `category_id` | UUID? | Nur diese Kategorie |
| `condition` | [Condition](#condition)? | Nur dieser Zustand |
| `location` | Text | Nur dieser Ort, bis 200 Zeichen |
| `size` | Text | Nur diese Größe, nur in Bereichen mit Größen, bis 100 Zeichen |
| `cut` | Text | Nur dieser Schnitt (#493), nur in Bereichen mit Schnitt (Bekleidung), bis 100 Zeichen |
| `name` | Text | Genauer Name, Groß- und Kleinschreibung zählen nicht, bis 200 Zeichen |
| `status` | `issued`, `available`, `repair`, `retired`, `all` | wie die Gegenstandsliste; leer gibt die Gegenstände in Benutzung |
| `number_from` | Text | Erste Inventarnummer, einschließlich; gilt nur für die Filter, bis 64 Zeichen |
| `number_to` | Text | Letzte Inventarnummer, einschließlich; gilt nur für die Filter, bis 64 Zeichen |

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
| `adopt_quantities` | Wahrheitswert | nein | ob die gezählten Mengen von Beständen die gespeicherten ersetzen, Standard `false` |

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
| `due_time` | Text? | Uhrzeit `HH:MM`, auf eine Viertelstunde |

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
| `note` | Text | Text der Notiz |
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
| `start_time` | Text? | Uhrzeit `HH:MM`, auf eine Viertelstunde |
| `due_on` | Datum? | fällig am |
| `due_time` | Text? | Uhrzeit `HH:MM`, auf eine Viertelstunde |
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
| `start_time`, `due_time` | Text? | nein | `HH:MM` auf einer Viertelstunde, braucht den zugehörigen Tag |
| `priority` | [TaskPriority](#taskpriority) | nein | Standard `normal` |
| `depends_on` | Liste von [DependencyIn](#dependencyin) | nein | worauf die Aufgabe wartet, nur Aufgaben und Meilensteine desselben Projekts, ohne Kreis; Standard leer |

### TaskPatch

Body von `PATCH /g/{slug}/organisation/tasks/{task_id}`. Alle Felder optional, nur gesendete ändern sich, `null` leert ein optionales Feld.

| Feld | Typ | Bedeutung |
|---|---|---|
| `title` | Text | neuer Titel, kein `null` |
| `description`, `starts_on`, `start_time`, `due_on`, `due_time` | wie in `TaskInput` | Uhrzeiten außerhalb der Viertelstunde antworten mit `422` |
| `package_id` | UUID? | anderes Paket des Projekts: die Aufgabe kommt ans Ende dieses Pakets; `null` nimmt sie aus dem Paket |
| `assignee_membership_id`, `assignee_name` | UUID?, Text? | ersetzen die Person gemeinsam |
| `priority` | [TaskPriority](#taskpriority) | kein `null` |
| `status` | [TaskStatus](#taskstatus) | kein `null`; `done` merkt sich Zeitpunkt und Person |
| `position` | Zahl | neuer Platz unter den Aufgaben ihres Pakets ab 0, kein `null` |
| `depends_on` | Liste von [DependencyIn](#dependencyin)? | ersetzt die ganze Liste, `[]` oder `null` leert sie |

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
| `due_time` | Text? | Uhrzeit `HH:MM`, auf eine Viertelstunde |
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
| `due_time` | Text? | nein | `HH:MM` auf einer Viertelstunde |
| `package_id` | UUID? | nein | Paket desselben Projekts |
| `depends_on` | Liste von [DependencyIn](#dependencyin) | nein | worauf er wartet, Standard leer |

### MilestonePatch

Body von `PATCH /g/{slug}/organisation/milestones/{milestone_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | neuer Name, kein `null` |
| `due_on` | Datum | neuer Tag, kein `null` |
| `due_time` | Text? | `null` entfernt die Uhrzeit |
| `package_id` | UUID? | anderes Paket des Projekts, `null` ohne |
| `reached_on` | Datum? | Tag, an dem er erreicht wurde, nicht in der Zukunft; `null` öffnet ihn wieder |
| `depends_on` | Liste von [DependencyIn](#dependencyin)? | ersetzt die ganze Liste, `[]` oder `null` leert sie |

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
| `start_time` | Text? | Uhrzeit des ersten Tages einer Aufgabe, `HH:MM` |
| `end_time` | Text? | Uhrzeit des Fälligkeitstags einer Aufgabe oder des Tags eines Meilensteins, `HH:MM` |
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
| `first_day` | Datum? | erster Tag der Achse: frühester Tag aus Zeilen, Veranstaltung und Planungszeitraum; `null`, wenn nichts einen Tag hat |
| `last_day` | Datum? | letzter Tag der Achse; bis heute, solange das Projekt nicht abgeschlossen oder abgesagt ist |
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
| `shifts` | Liste von [MyShiftOut](#myshiftout) | Schichten und Zuständigkeiten des Mitglieds in den Schichtplänen von Projekten, die nicht vorbei sind, ab heute nach Tag und Uhrzeit (neu, #541) |

### OrganisationChangesOut

Antwort von `GET /g/{slug}/organisation/changes` (#451).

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
| `documents` | Liste von [DocumentOut](#documentout) | Neue oder geänderte Dokumente und Fotos, die Dateien über `file_url` |
| `shift_days` | Liste von [SyncShiftDayOut](#syncshiftdayout) | Neue oder geänderte Tage des Schichtplans |
| `shift_areas` | Liste von [SyncShiftAreaOut](#syncshiftareaout) | Neue oder geänderte Bereiche des Schichtplans |
| `shifts` | Liste von [SyncShiftOut](#syncshiftout) | Neue oder geänderte Schichten |
| `shift_assignments` | Liste von [SyncShiftAssignmentOut](#syncshiftassignmentout) | Neue oder geänderte Plätze in Schichten, nur mit Namen; kommen auch wieder, wenn sich der angezeigte Name ändert |
| `shift_roles` | Liste von [SyncShiftRoleOut](#syncshiftroleout) | Neue oder geänderte Verantwortliche, Erste und Letzte, nur mit Namen; kommen auch wieder, wenn sich der angezeigte Name ändert |
| `feedback` | Liste von [SyncFeedbackOut](#syncfeedbackout) | Neue oder geänderte Feedback-Einträge (#620), nur die, die das Konto selbst notiert hat, nie die anderer Mitglieder |
| `deleted` | Liste von [OrganisationDeletedOut](#organisationdeletedout) | Gelöschte Objekte; ein gelöschtes Projekt nimmt alles mit, was darin lag, eine gelöschte Checkliste ihre Punkte; Zeilen des Schichtplans stehen immer einzeln da |

### OrganisationDeletedOut

Ein Objekt der Planung, das gelöscht wurde oder das die Gruppe nicht mehr hat.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | Text | `project`, `package`, `task`, `milestone`, `checklist`, `checklist_item`, `note`, `document`, `shift_day`, `shift_area`, `shift`, `shift_assignment`, `shift_role` oder `feedback` |
| `id` | UUID | Id des Objekts |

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
| `start_time` | Text? | Uhrzeit `HH:MM`, auf eine Viertelstunde |
| `due_on` | Datum? | fällig am |
| `due_time` | Text? | Uhrzeit `HH:MM`, auf eine Viertelstunde |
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
| `due_time` | Text? | Uhrzeit `HH:MM`, auf eine Viertelstunde |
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
| `starts_at` | Uhrzeit | Beginn |
| `ends_at` | Uhrzeit? | Ende; früher als der Beginn heißt am nächsten Tag, `null` bei `until_close` |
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
| `starts_at` | Uhrzeit? | eigener Beginn innerhalb der Schicht, `null` für die ganze |
| `ends_at` | Uhrzeit? | eigenes Ende innerhalb der Schicht, `null` für die ganze |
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
| `category`, `importance`, `status`, `phase` | wie in [FeedbackOut](#feedbackout) | |
| `package_id`, `task_id`, `shift_id` | UUID? | Verknüpfungen |
| `merged_into_id` | UUID? | Eintrag, in den dieser aufging |
| `author_name` | Text? | Wer ihn notiert hat |
| `noted_at` | Zeitpunkt | Wann notiert |
| `applied_template_id`, `applied_at`, `applied_change_summary` | wie in [FeedbackOut](#feedbackout) | Änderung der Vorlage aus dem Eintrag |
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
| `time_text` | Text | Zeit der Schicht (die eigene, falls gesetzt), bei einer Zuständigkeit leer |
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
| `starts_at` | Uhrzeit? | eigener Beginn innerhalb der Schicht, `null` für die ganze Schicht |
| `ends_at` | Uhrzeit? | eigenes Ende innerhalb der Schicht, `null` für die ganze Schicht |
| `tentative` | Wahrheitswert | als „vorläufig“ eingeteilt (die Oberfläche zeigt ein „?“) |

### ShiftOut

Eine Schicht eines Bereichs an einem Tag mit ihren Plätzen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `day_id` | UUID | Tag |
| `area_id` | UUID | Bereich |
| `starts_at` | Uhrzeit | Beginn |
| `ends_at` | Uhrzeit? | Ende; früher als der Beginn heißt am nächsten Tag, `null` bei `until_close` |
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
| `time_text` | Text | Zeit, die eigene falls gesetzt, bei einer Zuständigkeit leer |
| `shift_id` | UUID? | die Schicht, `null` bei einer Zuständigkeit |
| `shift_role_id` | UUID? | die Zuständigkeit, `null` bei einer Schicht |
| `tentative` | Wahrheitswert | als „vorläufig“ eingeteilt |
| `overlaps` | Wahrheitswert | überschneidet sich mit einer anderen Schicht derselben Person |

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
| `day` | Datum? | Tag |
| `kind` | [ShiftDayKind](#shiftdaykind)? | Art |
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
| `name` | Text? | Name |
| `position` | Zahl? | Stelle, 0 bis 999 |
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
| `image_id` | UUID? | Foto aus den Dokumenten des Projekts (PNG, JPEG oder WebP) |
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
| `texts` | Objekt Schlüssel zu Text? | ja | Text je Schlüssel aus `fields`, höchstens `max_length` Zeichen; weggelassene Schlüssel und `null` werden leer gespeichert, unbekannte Schlüssel ignoriert. Es gelten die Platzhalter wie beim Infozettel |

### ShiftCreateInput

Body von `POST …/projects/{project_id}/shift-plan/shifts`. Zeiten liegen auf Viertelstunden.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `day_id` | UUID | ja | Tag des Projekts |
| `area_id` | UUID | ja | Bereich des Projekts |
| `starts_at` | Uhrzeit | ja | Beginn |
| `ends_at` | Uhrzeit? | nein | Ende; früher als der Beginn heißt am nächsten Tag |
| `until_close` | Wahrheitswert | nein | Standard `false`: „bis Schluss“, dann ohne `ends_at` |
| `needed` | Zahl | nein | gebrauchte Plätze, Standard 1, mindestens 1 |
| `label` | Text? | nein | Name der Schicht |

### ShiftPatch

Body von `PATCH …/shifts/{shift_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `day_id` | UUID? | Tag |
| `area_id` | UUID? | Bereich |
| `starts_at` | Uhrzeit? | Beginn |
| `ends_at` | Uhrzeit? | Ende |
| `until_close` | Wahrheitswert? | „bis Schluss“; `true` ohne gesendetes `ends_at` leert das Ende |
| `needed` | Zahl? | gebrauchte Plätze, mindestens 1 |
| `label` | Text? | Name |
| `version` | Zahl? | gelesene Version; eine andere ergibt `409`, ohne Angabe entfällt die Prüfung |

### ShiftAssignmentInput

Body von `POST …/shifts/{shift_id}/assignments`. Entweder `person_id` oder `placeholder`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `person_id` | UUID? | nein | Person der Kartei |
| `placeholder` | Text? | nein | Gruppe, für die ein Platzhalter steht |
| `places` | Zahl | nein | Plätze eines Platzhalters, Standard 1, mindestens 1 |
| `starts_at` | Uhrzeit? | nein | eigener Beginn innerhalb der Schicht |
| `ends_at` | Uhrzeit? | nein | eigenes Ende innerhalb der Schicht |
| `tentative` | Wahrheitswert | nein | Standard `false`: „vorläufig“ |
| `version` | Zahl? | nein | gelesene Version der Schicht; eine andere ergibt `409` |

### ShiftAssignmentPatch

Body von `PATCH …/shift-assignments/{shift_assignment_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `placeholder` | Text? | Gruppe des Platzhalters |
| `places` | Zahl? | Plätze eines Platzhalters, mindestens 1 |
| `starts_at` | Uhrzeit? | eigener Beginn |
| `ends_at` | Uhrzeit? | eigenes Ende |
| `tentative` | Wahrheitswert? | „vorläufig“ |
| `version` | Zahl? | gelesene Version der Schicht; eine andere ergibt `409` |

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
| `drop_off_from` | Zeit? | Abgabe ab (`HH:MM`), für `{uhrzeit}` |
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
| `drop_off_from` | Zeit? | nein | Abgabe ab, auf einer Viertelstunde (`HH:MM`), sonst `422` |

### BringCategoryPatch

Body von `PATCH …/bring-categories/{bring_category_id}`, nur gesendete Felder ändern sich.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `day_id` | UUID? | nein | anderer Tag desselben Projekts |
| `name` | Text? | nein | 1 bis 200 Zeichen |
| `needed` | Zahl? | nein | 0 bis 999 |
| `position` | Zahl? | nein | 0 bis 999; fehlt sie oder ist `null`, bleibt der Platz, an einem neuen Tag kommt die Kategorie ans Ende |
| `slip_template_id` | UUID? | nein | andere Zettelvorlage, `null` entfernt sie |
| `drop_off_place` | Text? | nein | Abgabeort, höchstens 200 Zeichen, `null` leert ihn |
| `drop_off_from` | Zeit? | nein | Abgabe ab auf einer Viertelstunde, `null` leert sie |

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
| `name` | Text? | nein | Name ohne Person |
| `variety` | Text? | nein | Sorte |
| `quantity` | Zahl? | nein | 1 bis 99 |
| `hint` | Text? | nein | Hinweis |
| `tentative` | Bool? | nein | „unsicher“ |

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
| `name` | Text? | nein | höchstens 200 Zeichen, nicht `null` |
| `title` | Text? | nein | Überschrift, `null` leert sie |
| `body` | Text? | nein | Text, `null` leert ihn |
| `ingredients` | Liste von [SlipIngredient](#slipingredient)? | nein | ersetzt die Liste, höchstens 40 |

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
| `at_time` | Text? | Uhrzeit `HH:MM` auf einer Viertelstunde, `null` ohne |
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
| `at_time` | Text? | nein | `HH:MM` auf einer Viertelstunde |
| `assignee_membership_id` | UUID? | nein | zuständiges Mitglied der Gruppe |
| `assignee_name` | Text? | nein | Name ohne Konto, höchstens 200 Zeichen, falls kein Mitglied |

### ChecklistItemPatch

Body von `PATCH /g/{slug}/organisation/checklist-items/{checklist_item_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `title` | Text | neuer Titel, kein `null` |
| `at_time` | Text? | neue Uhrzeit, `null` entfernt sie |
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
| `noted_on` | Datum | neuer Tag, `null` lässt ihn unverändert |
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
| `file_url` | Text | Pfad zur Datei (`…/documents/{id}/file`), beantwortet `Range` |
| `preview_url` | Text? | Pfad zur JPEG-Vorschau, `null` ohne Vorschau |
| `created_at` | Zeitpunkt | hochgeladen |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### DocumentPatch

Body von `PATCH /g/{slug}/organisation/documents/{document_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `title` | Text? | neuer Titel, höchstens 200 Zeichen, leer oder `null` entfernt ihn |
| `task_id` | UUID? | Aufgabe desselben Projekts, `null` löst die Aufgabe |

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
| `photos` | Liste von [DocumentOut](#documentout) | Fotos des Eintrags (Dokumente des Projekts mit `feedback_id`); `file_url` und `preview_url` zeigen auf `…/feedback/{feedback_id}/photos/{photo_id}/…` |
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
| `category`, `importance` | wie in `FeedbackInput` | `null` entfernt den Wert |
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
| `before` | Text | Tage einer verschobenen Aufgabe vorher, sonst leer |
| `after` | Text | Tage der neuen oder verschobenen Aufgabe oder Uhrzeit des Punkts |
| `target` | Text | Checkliste oder Arbeitspaket, in das es kommt, leer ohne |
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
| `stale` | Bool | länger nicht angefragt als `retention_years` der Gruppe, also zur Löschung vorgeschlagen |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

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
| `last_name` | Text? | 1 bis 100 Zeichen |
| `first_name` | Text? | höchstens 100 Zeichen |
| `phone` | Text? | höchstens 50 Zeichen |
| `email` | Text? | höchstens 254 Zeichen |
| `circle` | Text? | höchstens 200 Zeichen |
| `affiliation` | Text? | höchstens 200 Zeichen |
| `note` | Text? | höchstens 40000 Zeichen |
| `archived` | Bool? | archiviert |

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
| `retention_years` | Zahl | Jahre ohne Anfrage bis zum Löschvorschlag |

### HelperSettingsPatch

Body von `PATCH /g/{slug}/organisation/helpers/settings`. Beide Felder optional.

| Feld | Typ | Bedeutung |
|---|---|---|
| `circles` | Liste von Text? | neue Kreise, höchstens 100, eine leere Liste stellt die Voreinstellung wieder her |
| `retention_years` | Zahl? | 1 bis 20 |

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
| `skipped` | Zahl | Zeilen, die ohne ungültige Telefonnummer oder E-Mail geschrieben wurden, 0 bei der Prüfung |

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
| `status` | [RequestStatus](#requeststatus)? | Antwort |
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
| `start_time` | Text? | Uhrzeit `HH:MM` |
| `due_on` | Datum? | Fälligkeit, Tag des Meilensteins oder letzter Tag |
| `due_time` | Text? | Uhrzeit `HH:MM` |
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
| `starts_on` | Datum? | erster Tag |
| `ends_on` | Datum? | letzter Tag |
| `quantity` | Zahl? | Einheiten, 1 bis 9999 |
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
| `enabled` | Boolean | immer `true`, eine Gruppe ohne das Modul antwortet mit `404` |

### CommitteeOrderInput

Body von `POST …/committee/rubrics/order`, `POST …/committee/seats/order` und `POST …/committee/offices/order`.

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

`rules` im Body von `POST` und `PATCH …/committee/templates`. Alle Felder optional; beim Anlegen nimmt Weggelassenes den Standard, beim Ändern bleibt es. `null` zählt als nicht gesendet.

| Feld | Typ | Bedeutung |
|---|---|---|
| `quorum_mode` | [QuorumMode](#quorummode) | Standard `share`; bei einer Vorlage der Art `general_assembly` nur `any` (Standard dieser Art, ein gesendetes `share` ist `422`) |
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
| `starts_at` | Text? | Beginn `HH:MM`, auf der Viertelstunde |
| `ends_at` | Text? | Ende `HH:MM`, auf der Viertelstunde |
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
| `starts_at` | Uhrzeit? | nein | `HH:MM`, auf der Viertelstunde |
| `ends_at` | Uhrzeit? | nein | `HH:MM`, auf der Viertelstunde, nicht vor `starts_at` |
| `is_default` | Bool | nein | Standard der Gruppe, Standard `false`; die erste Vorlage wird ohnehin Standard |
| `sections` | Liste von [CommitteeTemplateSectionIn](#committeetemplatesectionin) | nein | Rubriken in Reihenfolge, höchstens 50 |
| `rules` | [CommitteeRulesInput](#committeerulesinput) | nein | Regeln der Ordnung; Weggelassenes nimmt den Standard (Hälfte der Mitglieder, Online zählt, einfache Mehrheit, kein Stichentscheid, Leitung nicht aus Ämtern, Unterschriften `chair` und `minutes`) |
| `assembly` | [AssemblyRulesInput](#assemblyrulesinput)? | nein | Art und Regeln einer Mitgliederversammlung; Weggelassenes nimmt den Standard (Ausschusssitzung, keine Fristen, nicht außerordentlich) |

### CommitteeTemplatePatch

Body von `PATCH /g/{slug}/committee/templates/{committee_template_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | neuer Name, kein `null` |
| `title` | Text? | neuer Titel, `null` oder leer entfernt ihn |
| `location` | Text? | neuer Ort, `null` oder leer entfernt ihn |
| `starts_at` | Uhrzeit? | neuer Beginn, `null` entfernt ihn |
| `ends_at` | Uhrzeit? | neues Ende, `null` entfernt es |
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
| `active_from` | Datum? | erster Tag |
| `active_to` | Datum? | letzter Tag, leer solange der Platz besetzt ist |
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
| `active_from` | Datum? | nein | erster Tag |
| `active_to` | Datum? | nein | letzter Tag, nicht vor `active_from` |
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
| `active_from` | Datum? | neuer erster Tag, `null` entfernt ihn |
| `active_to` | Datum? | letzter Tag; ein Datum lässt jemanden ausscheiden, `null` setzt den Platz wieder auf besetzt |
| `office_id` | UUID? | neues Amt, `null` löst den Platz vom Amt |
| `elected_on` | Datum? | neuer Tag der Wahl, `null` entfernt ihn |
| `elected_until` | Datum? | neues Ende der Amtszeit, `null` entfernt es (beim Ändern wird nichts vorgeschlagen) |
| `kind` | [SeatKind](#seatkind)? | neue Art der Besetzung; `null` lässt sie unverändert |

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
| `held` | Zahl | wie viele Personen das Amt jetzt halten (Plätze, die nicht beendet sind) |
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
| `name` | Text? | neuer Name |
| `seats_min` | Zahl? | neue Mindestzahl |
| `seats_max` | Zahl? | neue Höchstzahl |
| `in_committee` | Bool? | neu |
| `appointment` | [OfficeAppointment](#officeappointment)? | neu |
| `term_years` | Zahl? | neue Amtsdauer |
| `is_chair` | Bool? | neu |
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

Art und Regeln einer Mitgliederversammlung im Body; Weggelassenes bleibt, wie es ist. `notice_days`, `notice_form` und `motion_days` lassen sich mit `null` leeren, ein `null` für `kind` oder `extraordinary` zählt als nicht gesendet.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `kind` | [MeetingKind](#meetingkind)? | nein | Standard `committee` |
| `notice_days` | Zahl? | nein | 0 bis 365 |
| `notice_form` | Text? | nein | höchstens 200 Zeichen |
| `motion_days` | Zahl? | nein | 0 bis 365 |
| `extraordinary` | Bool? | nein | Standard `false` |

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
| `office_name` | Text? | Name des Amts, höchstens 200 Zeichen |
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
| `starts_at` | Text? | Beginn `HH:MM:SS`; `null` ohne Zeit |
| `ends_at` | Text? | Ende `HH:MM:SS`; `null` ohne Zeit |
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

### ElectionsDueOut

Antwort von `GET …/committee/elections-due`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `cutoff` | Datum | der angewendete Stichtag |
| `source` | Text | woher er stammt: `given` (Parameter `cutoff`), `setting` (Einstellung `next_assembly_on`) oder `default` (heute plus ein Jahr) |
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
| `code` | Text | `many_offices` (Personen mit mehr als zwei Ämtern), `chair_staffing` (Vorsitzämter mit weniger als zwei Personen besetzt), `auditor_in_committee` (Amt außerhalb des Ausschusses und eines darin), `no_read` (Personen im Ausschuss ohne Rolle mit `ausschuss.lesen`; nur für Aufrufer mit `ausschuss.vorlagen`), `overstaffed` (Ämter mit mehr laufenden Plätzen als `seats_max`, immer aktiv; `people` nennt die Namen der Ämter) |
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
| `starts_on` | Datum? | erster Tag: `active_from` des Platzes, sonst der Wahltag |
| `ends_on` | Datum? | letzter Tag, leer solange der Platz besetzt ist |
| `elected_on` | Datum? | Tag der Wahl |
| `elected_until` | Datum? | Ende der Amtszeit |
| `current` | Bool | der Platz ist noch besetzt |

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
| `birthdays` | Liste von [BlockBirthdayOut](#blockbirthdayout) | Inhalt des Bausteins `birthdays`: vom Tag der Sitzung bis zur nächsten Sitzung (ohne sie sechs Wochen); leer ohne den Baustein |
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
| `starts_at` | Text? | Beginn `HH:MM` |
| `ends_at` | Text? | Ende `HH:MM` |
| `meeting_point` | Text? | Treffpunkt |
| `meeting_at` | Text? | Uhrzeit des Treffens `HH:MM` |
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
| `gift_amount` | Text? | Betrag in Euro, z. B. `30.00` |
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
| `starts_at` | Text? | Beginn `HH:MM` |
| `ends_at` | Text? | Ende `HH:MM` |
| `meeting_point` | Text? | wo sich die Gruppe vor der Abfahrt trifft |
| `meeting_at` | Text? | wann sich die Gruppe trifft oder abfährt, `HH:MM` |
| `origin` | Text | [`AppointmentOrigin`](#appointmentorigin) |
| `status` | Text | [`AppointmentStatus`](#appointmentstatus) |
| `reply_sent` | Bool | Antwort auf die Einladung gesendet; nur bei zugesagter oder abgesagter Einladung `true` möglich, ein Statuswechsel setzt es zurück |
| `terms` | Text? | Bedingungen: Gage, Rabatt, Gegenbesuch (Markdown) |
| `note` | Text? | Markdown |
| `project` | [CommitteeProjectOut](#committeeprojectout)? | Projekt der Organisation; `null` ohne Projekt und für Aufrufer ohne `organisation.lesen` |
| `hints` | Liste von [CommitteeAppointmentHintOut](#committeeappointmenthintout) | Überschneidungen mit den anderen Terminen derselben Antwort |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### CommitteeAppointmentInput

Body von `POST /g/{slug}/committee/appointments`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `title` | Text | ja | 1 bis 200 Zeichen |
| `starts_on` | Datum | ja | erster Tag |
| `ends_on` | Datum? | nein | letzter Tag, nicht vor `starts_on` |
| `starts_at` | Zeit? | nein | `HH:MM`, auf eine Viertelstunde |
| `ends_at` | Zeit? | nein | `HH:MM`, auf eine Viertelstunde |
| `host` | Text? | nein | höchstens 200 Zeichen |
| `location` | Text? | nein | höchstens 200 Zeichen |
| `meeting_point` | Text? | nein | höchstens 200 Zeichen |
| `meeting_at` | Zeit? | nein | `HH:MM`, auf eine Viertelstunde |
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
| `starts_at` | Zeit? | `HH:MM`, auf eine Viertelstunde |
| `ends_at` | Zeit? | `HH:MM`, auf eine Viertelstunde |
| `host` | Text? | höchstens 200 Zeichen |
| `location` | Text? | höchstens 200 Zeichen |
| `meeting_point` | Text? | höchstens 200 Zeichen |
| `meeting_at` | Zeit? | `HH:MM`, auf eine Viertelstunde |
| `status` | Text | [`AppointmentStatus`](#appointmentstatus); ein Wechsel setzt `reply_sent` zurück, außer es wird mitgesendet |
| `reply_sent` | Bool | nur bei zugesagter oder abgesagter Einladung |
| `terms` | Text? | Markdown, höchstens 50000 Zeichen |
| `note` | Text? | Markdown, höchstens 50000 Zeichen |
| `project_id` | UUID? | `null` entfernt das Projekt; ein Projekt setzen braucht `organisation.lesen` |

### CommitteeBirthdayOut

Ein Geburtstag (#596). Kein `version`, kein Verlauf. Er wird ein Jahr nach seinem Tag gelöscht.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `name` | Text | Name |
| `day` | Datum | Tag des Geburtstags |
| `age` | Zahl? | Alter, das erreicht wird |
| `member_kind` | Text? | `active` (aktiv), `supporting` (fördernd) oder `honorary` (Ehrenmitglied) |
| `gift_amount` | Text? | Betrag für das Geschenk in Euro als Text mit zwei Nachkommastellen, z. B. `30.00` |
| `serenade` | Text | [`Serenade`](#serenade) |
| `visitors` | Text? | wer hingeht |
| `done` | Bool | erledigt |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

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
| `gift_amount` | Dezimalzahl? | nein | Euro, nicht negativ |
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
| `gift_amount` | Dezimalzahl? | Euro, nicht negativ |
| `serenade` | Text | `wanted`, `unwanted` oder `unknown` |
| `visitors` | Text? | höchstens 50000 Zeichen |
| `done` | Bool | erledigt |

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
| `starts_at` | Text? | Beginn `HH:MM` |
| `ends_at` | Text? | Ende `HH:MM` |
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
| `rules` | [CommitteeRulesOut](#committeerulesout) | Regeln der Ordnung, beim Anlegen aus der Vorlage kopiert (#754) |
| `quorum` | [CommitteeQuorumOut](#committeequorumout)? | Beschlussfähigkeit, live aus Besetzung und Teilnahme; ein abgeschlossenes Protokoll zeigt den Stand beim Abschluss. `null` bei übernommenen Protokollen und vor #754 abgeschlossenen |
| `assembly` | [MeetingAssemblyOut](#meetingassemblyout)? | Art und Regeln einer Mitgliederversammlung mit den Fristen (spätester Tag der Einladung, Ende der Antragsfrist) und Warnungen (#755); `null` bei einer Ausschusssitzung |

### CommitteeMeetingInput

Body von `POST /g/{slug}/committee/meetings`. Was fehlt, kommt aus der Vorlage.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `day` | Datum | ja | Tag |
| `title` | Text? | nein | höchstens 200 Zeichen; Standard der Titel der Vorlage, ohne beides `422` |
| `template_id` | UUID? | nein | Vorlage der Gruppe; ohne Angabe die Standardvorlage, falls es eine gibt |
| `starts_at` | Uhrzeit? | nein | `HH:MM`, auf der Viertelstunde |
| `ends_at` | Uhrzeit? | nein | `HH:MM`, auf der Viertelstunde, nicht vor `starts_at` |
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
| `starts_at` | Uhrzeit? | Beginn, `null` entfernt ihn |
| `ends_at` | Uhrzeit? | Ende, `null` entfernt es |
| `location` | Text? | Ort, `null` entfernt ihn |
| `online_url` | Text? | Link (`http://` oder `https://`), `null` entfernt ihn |
| `chair_membership_id`, `chair_name` | UUID?, Text? | ersetzen die Leitung; das nicht gesendete Feld wird geleert |
| `minutes_by_membership_id`, `minutes_by_name` | UUID?, Text? | ersetzen das Protokoll wie die Leitung |
| `assembly` | [AssemblyRulesInput](#assemblyrulesinput) | nur die gesendeten Felder ändern sich; Fristen und Form lassen sich mit `null` leeren (#755) |
| `published_on` | Datum? | Tag der Einladung, `null` entfernt ihn |
| `voters_present` | Zahl? | Stimmberechtigte Anwesende, `null` entfernt die Angabe |
| `guests` | Zahl? | Gäste, `null` entfernt die Angabe |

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
| `outcome` | Text? | nein | Ausgang: `open`, `done` oder `deferred`; `deferred` legt den Punkt in den Themenspeicher. Ohne Angabe bleibt er |
| `confidential` | Bool | nein | kein `null`; `true` braucht `ausschuss.vertraulich` (`403`) |

### CommitteeMeetingOrderInput

Body von `POST …/committee/meetings/{meeting_id}/order`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `sections` | Liste von UUID | nein | Abschnitte in Reihenfolge, höchstens 200; nicht genannte behalten ihren Platz |
| `items` | Objekt | nein | Punkt-Ids je Abschnitts-Id, in Reihenfolge; ein Punkt unter einem anderen Abschnitt wandert dorthin, nicht genannte bleiben |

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
| `detail` | Text | Meldung, Deutsch |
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
| `starts_at` | Text? | Uhrzeit `HH:MM` |
| `ends_at` | Text? | Uhrzeit `HH:MM` |
| `location` | Text? | Ort |
| `online_url` | Text? | Online-Link |
| `chair` | Text? | Anzeigename der Leitung |
| `minutes_by` | Text? | Anzeigename der Protokollführung |
| `status` | Text | Status der Sitzung, siehe [MeetingStatus](#meetingstatus) |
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
| `preparation` | Text? | Markdown, bei alten abgeschlossenen Protokollen leer |
| `result` | Text? | Markdown, bei alten abgeschlossenen Protokollen leer |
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
| `item_id` | UUID? | zugehöriger Punkt, bei alten abgeschlossenen Protokollen leer |
| `item_number` | Zahl? | dessen Nummer im Protokoll |
| `number` | Text? | Beschlussnummer `JJJJ-NNN` (etwa `2026-007`), vergeben beim Abschluss der Sitzung, davor `null` |
| `text` | Text | Beschlusstext |
| `result` | Text | Ergebnis |
| `votes_yes` | Zahl? | Ja-Stimmen |
| `votes_no` | Zahl? | Nein-Stimmen |
| `votes_abstain` | Zahl? | Enthaltungen |
| `amount` | Text? | Betrag |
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
| `item_id` | UUID? | zugehöriger Punkt, bei alten abgeschlossenen Protokollen leer |
| `item_number` | Zahl? | dessen Nummer im Protokoll |
| `title` | Text | Titel |
| `note` | Text? | Notiz, bei alten abgeschlossenen Protokollen leer |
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
| `starts_at` | Text? | Uhrzeit Beginn |
| `ends_at` | Text? | Uhrzeit Ende |
| `meeting_point` | Text? | Treffpunkt |
| `meeting_at` | Text? | Uhrzeit Treffpunkt |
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
| `gift_amount` | Text? | Betrag für das Geschenk |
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
| `excerpt` | Text | die ersten Zeichen des Textes ohne Markdown-Zeichen, `""` ohne Text |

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
| `birthdays` | Liste von [MinutesBirthdayOut](#minutesbirthdayout) | Geburtstage |
| `links` | Liste von [MinutesLinkOut](#minuteslinkout) | Verknüpfungen der Punkte |
| `decision_links` | Liste von [MinutesDecisionLinkOut](#minutesdecisionlinkout) | Projekte, mit denen Beschlüsse verknüpft sind (#772); leer in früher abgeschlossenen Protokollen und im Sync |
| `deferred_topics` | Liste von [MinutesTopicOut](#minutestopicout) | Abschnitt „Zurückgestellt“: die Themen im Stand `deferred` beim Abschluss (bei offenem Protokoll live); ein seitdem gelöschtes Thema fehlt, ein seitdem vertrauliches fehlt ohne `ausschuss.vertraulich` (#795); leer bei vor #598 abgeschlossenen Protokollen |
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

### CommitteeSearchHitOut

Ein Treffer der Suche (#600).

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | Text | `item` (Punkt), `decision` (Beschluss), `task` (Aufgabe) oder `topic` (Thema) oder `bylaw` (Absatz einer geltenden Ordnung) |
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
| `query` | Text | der gesuchte Text, Leerzeichen zusammengefasst |
| `total` | Zahl | Zahl der Treffer, die der Aufrufer sehen darf, über alle Seiten |
| `limit` | Zahl | Treffer je Seite |
| `offset` | Zahl | übersprungene Treffer |
| `hits` | Liste von [CommitteeSearchHitOut](#committeesearchhitout) | die besten Treffer zuerst |

### CommitteeMyTaskPatch

Body von `PATCH /g/{slug}/committee/mine/tasks/{committee_task_id}`. Beide Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `status` | [CommitteeTaskStatus](#committeetaskstatus) | nur `open`, `in_progress` oder `done`; `dropped` und `null` sind `422`. Eine an ein Projekt übergebene Aufgabe bleibt `done` (`422` beim Öffnen) |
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
| `membership_id` | UUID? | Mitglied; leer bei einem Freitext-Namen |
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
| `snapshot_sha256` | Text? | Prüfsumme des gespeicherten Schnappschusses; leer, solange das Protokoll nicht geschlossen ist |
| `complete` | Bool | jede verlangte Unterschrift liegt vor |
| `required` | Liste von [CommitteeRequiredSignatureOut](#committeerequiredsignatureout) | die verlangten Zeilen |
| `signatures` | Liste von [CommitteeSignatureOut](#committeesignatureout) | gültige Unterschriften |
| `revoked` | Liste von [CommitteeSignatureOut](#committeesignatureout) | verfallene Unterschriften früherer Fassungen, die zuletzt verfallene zuerst; leer für einen Aufrufer ohne `ausschuss.lesen` |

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
| `amount` | Text? | Betrag in Euro mit zwei Nachkommastellen, etwa `349.90` |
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

### CommitteeDecisionInput

Body von `POST /g/{slug}/committee/items/{committee_item_id}/decisions`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `text` | Text | ja | 1 bis 50000 Zeichen, kurz gefasst |
| `result` | [DecisionResult](#decisionresult) | nein | Standard `accepted` |
| `votes_yes` | Zahl? | nein | ab 0 |
| `votes_no` | Zahl? | nein | ab 0 |
| `votes_abstain` | Zahl? | nein | ab 0 |
| `amount` | Zahl? | nein | Betrag in Euro, wenn es um Geld geht |
| `condition` | Text? | nein | Bedingung, höchstens 50000 Zeichen |
| `majority` | [Majority](#majority)? | nein | ohne Angabe die `default_majority` der Regeln der Sitzung |
| `casting_vote` | [CommitteeCastingVoteInput](#committeecastingvoteinput)? | nein | Stichentscheid der Leitung; ohne Angabe keiner |
| `replaces` | Liste von UUID | nein | frühere Beschlüsse, die dieser ersetzt oder aufhebt |
| `kind` | [DecisionKind](#decisionkind) | nein | Standard `general`; `bylaw_change` braucht `bylaw_version_id` und `ausschuss.vorlagen` (#755) |
| `discharge_body` | Text? | nein | entlastetes Organ, höchstens 200 Zeichen; nur bei `discharge` |
| `bylaw_version_id` | UUID? | nein | Entwurf der neuen Fassung; nur bei `bylaw_change` |
| `announced` | Bool | nein | in der Einladung genannt, Standard `false` |

### CommitteeDecisionPatch

Body von `PATCH /g/{slug}/committee/decisions/{decision_id}`. Alle Felder optional, nur gesendete ändern sich; `text`, `result` und `replaces` nehmen kein `null`, die übrigen leeren mit `null`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `text` | Text | 1 bis 50000 Zeichen |
| `result` | [DecisionResult](#decisionresult) | Ergebnis |
| `votes_yes` | Zahl? | Ja-Stimmen, ab 0 |
| `votes_no` | Zahl? | Nein-Stimmen, ab 0 |
| `votes_abstain` | Zahl? | Enthaltungen, ab 0 |
| `amount` | Zahl? | Betrag in Euro |
| `condition` | Text? | Bedingung, höchstens 50000 Zeichen |
| `majority` | [Majority](#majority) | Mehrheit, kein `null` |
| `casting_vote` | [CommitteeCastingVoteInput](#committeecastingvoteinput) | Stichentscheid, kein `null`; `used: false` leert das Ergebnis |
| `replaces` | Liste von UUID | ersetzt die Liste der früheren Beschlüsse; allein gesendet auch nach Abschluss der Sitzung möglich |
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
| `status` | [TopicStatus](#topicstatus) | nur `requested` (erledigtes Thema zurücknehmen) oder `done` (abschließen); `scheduled` und `deferred` ergeben sich aus der Tagesordnung, ein eingeplantes Thema (`scheduled`) lässt sich nicht von Hand ändern (`422`) |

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
| `wanted_for` | Text? | Tag oder Monat, für den das Thema gewünscht ist |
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
| `sha256` | Text | Prüfsumme der Datei, hexadezimal; leer bei einem Link |
| `file_url` | Text? | Pfad zur Datei (`…/documents/{id}/file`), beantwortet `Range`; `null` bei einem Link |
| `preview_url` | Text? | Pfad zur JPEG-Vorschau, `null` ohne Vorschau |
| `created_at` | Zeitpunkt | angelegt |
| `updated_at` | Zeitpunkt | zuletzt geändert |

### CommitteeRecipientOut

Eine Person, der Tagesordnung oder Protokoll geschickt werden können.

| Feld | Typ | Bedeutung |
|---|---|---|
| `membership_id` | UUID | Mitgliedschaft, wird in `member_ids` von [CommitteeSendInput](#committeesendinput) gesendet |
| `name` | Text | Name, wie die Besetzung ihn zeigt |

### CommitteeRecipientsOut

Antwort von `GET /g/{slug}/committee/meetings/{meeting_id}/recipients`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `what` | Text | `agenda` vor und während der Sitzung, sonst `minutes` |
| `recipients` | Liste von [CommitteeRecipientOut](#committeerecipientout) | Personen der aktuellen Besetzung mit E-Mail-Adresse, die das Protokoll lesen dürfen |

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
| `in_force` | gilt; je Ordnung höchstens eine |
| `superseded` | abgelöst durch eine neuere Fassung in Kraft |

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
| `sort` | Zahl | Platz in der Liste |
| `in_force_version_id` | UUID? | die Fassung mit Status `in_force`; `null`, solange es keine gibt |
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
| `in_force_from` | Datum? | erster Tag der Geltung; gesetzt, sobald die Fassung in Kraft ist |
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
| `kind` | [BylawKind](#bylawkind) | ja | Art; eine Gruppe hat eine `statute` (`422` für eine zweite) |
| `title` | Text | ja | Titel, höchstens 200 Zeichen |
| `sort` | Zahl | nein | Platz, 0 bis 100000; Standard ans Ende |

### CommitteeBylawPatch

Body von `PATCH …/committee/bylaws/{bylaw_id}`. Alle Felder optional, nur gesendete ändern sich; `kind` und `title` nehmen kein `null`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | [BylawKind](#bylawkind) | Art |
| `title` | Text | Titel, höchstens 200 Zeichen |
| `sort` | Zahl | Platz, 0 bis 100000 |

### CommitteeBylawParagraphIn

Ein Absatz im Body von `PATCH …/versions/{version_id}`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `number` | Text | nein | Nummer, höchstens 20 Zeichen; je Paragraph einmalig |
| `text` | Text | ja | eingeschränktes Markdown, nicht leer |

### CommitteeBylawSectionIn

Ein Paragraph im Body von `PATCH …/versions/{version_id}`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `number` | Text | ja | Nummer, höchstens 20 Zeichen; in der Fassung einmalig |
| `heading` | Text | nein | Überschrift, höchstens 300 Zeichen |
| `paragraphs` | Liste von [CommitteeBylawParagraphIn](#committeebylawparagraphin) | nein | Absätze, höchstens 200; Standard leer |

### CommitteeBylawVersionCreate

Body von `POST …/bylaws/{bylaw_id}/versions`.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `label` | Text | nein | Name der Fassung, höchstens 200 Zeichen |

### CommitteeBylawVersionPatch

Body von `PATCH …/versions/{version_id}`. Alle Felder optional, nur gesendete ändern sich.

| Feld | Typ | Bedeutung |
|---|---|---|
| `label` | Text? | Name; `null` leert ihn |
| `sections` | Liste von [CommitteeBylawSectionIn](#committeebylawsectionin) | die ganze Gliederung; sie ersetzt die vorhandene, höchstens 500 Paragraphen; kein `null` |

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
| `status` | [BylawStatus](#bylawstatus) | ja | nur `adopted` (für einen Entwurf) und `in_force` (für eine beschlossene Fassung), sonst `422` |
| `adopted_on` | Datum | bei `adopted` | Tag des Beschlusses |
| `adopted_by` | Text | nein | bei `adopted`: beschließendes Organ, höchstens 200 Zeichen |
| `decision_id` | UUID | nein | bei `adopted`: Beschluss der Gruppe, der sie beschlossen hat (`422` für einen unbekannten, fremden oder nicht sichtbaren, auch ohne `ausschuss.lesen`); wird nur Lesern mit `ausschuss.lesen` wieder angezeigt |
| `in_force_from` | Datum | bei `in_force` | erster Tag der Geltung; nach dem der bisherigen Fassung |

## Ausschuss: Offline-Abgleich

### CommitteeChangesOut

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
| `documents` | Liste von [CommitteeDocumentOut](#committeedocumentout) | Neue oder geänderte Dokumente, Fotos und Links als Angaben, die Dateien über `file_url` |
| `appointments` | Liste von [SyncAppointmentOut](#syncappointmentout) | Neue oder geänderte Termine und Einladungen |
| `bylaw_versions` | Liste von [SyncBylawVersionOut](#syncbylawversionout) | Neue oder geänderte Fassungen der Ordnungen im Stand `in_force` oder `superseded` mit ihrer Gliederung; eine Fassung, die diese Stände verlässt, kommt in `deleted` |
| `minutes` | Liste von [CommitteeMinutesOut](#committeeminutesout) | Die abgeschlossenen Protokolle (Stand `signing` oder `final`) der Sitzungen aus `meetings`, ohne vertrauliche Einträge, ohne `birthdays` und `links` (leer) und mit `deferred_topics` und `wanted_topics` nur der heute öffentlichen Themen. Eine Sitzung, die nicht mehr geschlossen ist, kommt ohne Protokoll; die App verwirft dann das gehaltene |
| `deleted` | Liste von [CommitteeDeletedOut](#committeedeletedout) | Gelöschte Objekte und solche, die vertraulich wurden; eine gelöschte Sitzung nimmt ihre Rubriken, Teilnahme, Punkte, Beschlüsse, Aufgaben, Dokumente und Protokolle mit, ein Punkt, der vertraulich wurde, kommt mit seinen Beschlüssen, Aufgaben und Dokumenten einzeln; eine gelöschte Ordnung kommt als je ein `bylaw_version` für jede ihrer geltenden oder früheren Fassungen |

### CommitteeDeletedOut

Ein Objekt des Ausschusses, das gelöscht wurde oder das die App nicht mehr halten darf.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | Text | `meeting`, `topic`, `item`, `decision`, `task`, `document`, `appointment` oder `bylaw_version` |
| `id` | UUID | Id des Objekts |

### SyncMeetingOut

Eine Sitzung mit Rubriken und Teilnahme; ihre Punkte kommen als eigene Einträge.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id |
| `title` | Text | Titel |
| `day` | Datum | Tag |
| `starts_at` | Text? | Beginn `HH:MM` |
| `ends_at` | Text? | Ende `HH:MM` |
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
| `amount` | Text? | Betrag in Euro, z. B. `349.90` |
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

Eine Fassung einer Ordnung im Stand `in_force` oder `superseded` mit ihrer Gliederung (#800). Alle Felder von [CommitteeBylawVersionDetailOut](#committeebylawversiondetailout) (`id`, `bylaw_id`, `status`, `label`, `adopted_on`, `adopted_by`, `in_force_from`, `decision_id`, `based_on_id`, `created_at`, `updated_at`, `sections`, mit derselben Bedeutung; `decision_id` nur, solange der Beschluss im Abgleich vorkommt) und dazu:

| Feld | Typ | Bedeutung |
|---|---|---|
| `bylaw_kind` | Text | [`BylawKind`](#bylawkind) der Ordnung: `statute`, `procedure`, `youth`, `fees` oder `other` |
| `bylaw_title` | Text | Titel der Ordnung, etwa `Satzung` |
| `bylaw_sort` | Zahl | Platz der Ordnung in der Liste |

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
| `starts_at` | Text? | Beginn `HH:MM` |
| `ends_at` | Text? | Ende `HH:MM` |
| `meeting_point` | Text? | Treffpunkt |
| `meeting_at` | Text? | Treffzeit `HH:MM` |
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
| `enabled` | Boolean | immer `true`, eine Gruppe ohne das Modul antwortet mit `404` |
| `scope` | Text | wem die Kartei gehört, immer `account`: alle Gruppen des Vereins mit dem Modul zeigen dieselbe |

### RegisterValueOut

Ein Eintrag einer Werteliste der Kartei (#710). Antwort von `GET`, `POST`, `PATCH …/register/values` und Zeile der Antwort von `PUT …/register/values/order`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Eintrags |
| `kind` | Text | Liste: `status`, `area`, `function`, `qualification` oder `relation` |
| `name` | Text | Name, in der Liste eindeutig (ohne Beachtung der Schreibweise) |
| `position` | Zahl | Platz in der Liste; der erste laufende Status ist der Hauptstatus |
| `group_id` | UUID? | Gruppe, für die ein Bereich steht, nur bei `area` |
| `role_id` | UUID? | Rolle, die der Inhaber einer Funktion hat, solange sie läuft, nur bei `function` |
| `archived` | Boolean | nicht mehr zur Auswahl angeboten, an alten Zeiträumen erhalten |
| `reverse_name` | Text | nur bei `relation`: der Name von der anderen Seite („Kind“ zu „Elternteil“), leer, wenn beide Seiten gleich heißen („Geschwister“) (#716). Neues Feld |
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
| `reverse_name` | Text? | nur für `relation`: Name von der anderen Seite, höchstens 120 Zeichen; ausgelassen oder leer heißt: beide Seiten gleich (#716) |
| `guardian` | Boolean | nur für `relation`, Standard `false`: Person A ist erziehungsberechtigt (#716) |

### RegisterValuePatch

Body von `PATCH …/register/values/{value_id}`; ausgelassene Felder bleiben, `null` bei `group_id` und `role_id` entfernt den Verweis.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | neuer Name, höchstens 120 Zeichen |
| `archived` | Boolean | `true` archiviert, `false` stellt wieder her |
| `group_id` | UUID? | Gruppe desselben Kontos, nur bei `area` |
| `role_id` | UUID? | Rolle einer Gruppe desselben Kontos, nur bei `function` |
| `reverse_name` | Text? | Name von der anderen Seite, nur bei `relation`, höchstens 120 Zeichen (#716) |
| `guardian` | Boolean? | erziehungsberechtigt, nur bei `relation` (#716) |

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
| `first_name` | Text | Vorname |
| `last_name` | Text | Nachname |
| `name` | Text | Vor- und Nachname, wie die Liste sie zeigt |
| `main_status` | [ValueRefOut](#valuerefout)? | der erste laufende Status in der Reihenfolge der Statusliste am Stichtag, `null` ohne laufenden Status |
| `areas` | Liste von [ValueRefOut](#valuerefout) | Bereiche, denen die Person am Stichtag angehört |
| `city` | Text | Ort |
| `age` | Zahl? | volle Jahre am Stichtag, `null` ohne Geburtsdatum |
| `birthday` | Text? | Tag und Monat des Geburtsdatums als `MM-TT`, nur für eine Person mit der Einwilligung `birthday` („Geburtstag in Listen“, #715), sonst `null` |
| `remark` | Text | kurze Bemerkung für Listen |
| `has_photo` | Boolean | ob für den Aufruf ein Bild der Person vorliegt (`GET …/people/{id}/photo`): das Foto der Kartei (mit der Einwilligung `photo_tutti`, für `mitglieder.bearbeiten` immer), sonst das Profilbild des verknüpften Kontos (#716). Neues optionales Feld |
| `minor` | Boolean | minderjährig am Stichtag, aus dem Geburtsdatum berechnet, nie gespeichert (#716). Neues Feld |
| `guardian_missing` | Boolean | minderjährig und ohne Beziehung einer Art mit `guardian` (#716). Neues Feld |

### PersonPageOut

Antwort von `GET /api/v1/g/{slug}/register/people`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `people` | Liste von [PersonRowOut](#personrowout) | Personen dieser Seite |
| `total` | Zahl | Zahl der Personen, die die Filter treffen |
| `page` | Zahl | Seite ab 1 (die letzte, wenn eine zu große verlangt wurde) |
| `per_page` | Zahl | Seitengröße |
| `on` | Datum | Stichtag der Filter, des Alters und der laufenden Werte |

### ContactIn

Eine Telefonnummer oder E-Mail-Adresse einer Person, in [PersonIn](#personin) und [PersonPatch](#personpatch).

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | [ContactKind](#contactkind) | Art des Kontakts |
| `scope` | [ContactScope](#contactscope) | privat oder geschäftlich, Standard `private` |
| `value` | Text | Nummer oder Adresse, höchstens 255 Zeichen; bei `email` eine gültige Adresse |
| `remark` | Text | Bemerkung, höchstens 255 Zeichen, Standard leer |
| `sharing` | [Sharing](#sharing) | bis zu welcher Ebene der Kontakt weitergegeben werden darf, Standard `intern` |

### RegisterContactOut

Ein gespeicherter Kontakt mit denselben Feldern wie [ContactIn](#contactin). Die Reihenfolge der Liste ist die Reihenfolge der Person.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | [ContactKind](#contactkind) | Art des Kontakts |
| `scope` | [ContactScope](#contactscope) | privat oder geschäftlich |
| `value` | Text | Nummer oder Adresse |
| `remark` | Text | Bemerkung |
| `sharing` | [Sharing](#sharing) | bis zu welcher Ebene der Kontakt weitergegeben werden darf |

### ActiveYearsOut

Die Zeit einer Person, die für Ehrungen zählt (#712). Teil von `RegisterPersonOut` und `PeriodResultOut`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `since` | Datum? | Beginn des ersten zählenden Statuszeitraums, `null`, wenn noch keiner zählt |
| `total_days` | Zahl | Tage aller Statuszeiträume mit `counts_for_honours` bis zum Tag `on`, Überschneidungen einmal gezählt, Lücken nicht; beide Endtage eines Zeitraums zählen |
| `total_years` | Zahl | `total_days` geteilt durch 365,25, auf eine Nachkommastelle gerundet |

### PeriodItemOut

Ein Zeitraum aus einem der vier Verläufe.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Zeitraums |
| `kind` | Text | `status`, `areas`, `functions` oder `instruments` |
| `value_id` | UUID? | Eintrag der Werteliste; `null` bei einem Instrument |
| `instrument_id` | UUID? | Instrument im Katalog; `null` bei den anderen Verläufen |
| `name` | Text | Name des Werts oder Instruments |
| `valid_from` | Datum? | Beginn; `null` nur bei einem Instrument („von Anfang an“) |
| `valid_to` | Datum? | Ende, `null`, solange der Zeitraum läuft |
| `remark` | Text | Bemerkung |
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
| `active_years` | [ActiveYearsOut](#activeyearsout) | Zeit für Ehrungen heute, nach der Änderung |

### PeriodIn

Body von `POST …/register/people/{person_id}/{period_kind}`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `value_id` | UUID? | Status, Bereich oder Funktion (Id aus `/register/values`) |
| `instrument_id` | UUID? | nur `instruments`: Id des Instruments im Katalog |
| `instrument_name` | Text? | nur `instruments`: Name im Katalog statt der Id |
| `valid_from` | Datum? | Beginn, ohne Angabe heute; bei einem Instrument bedeutet `null` „von Anfang an“ |
| `valid_to` | Datum? | Ende, `null` für einen Zeitraum, der weiterläuft |
| `remark` | Text | Bemerkung, höchstens 255 Zeichen |
| `counts_for_honours` | Boolean? | nur Status: ob die Zeit für Ehrungen zählt; ohne Angabe folgt es dem Status (aus für „Aushilfe“ und „Gast“) |
| `rank` | Zahl? | nur Instrument: 1 bis 99, ohne Angabe der nächste freie |

### PeriodPatch

Body von `PATCH …/register/people/{person_id}/{period_kind}/{period_id}`. Ausgelassene Felder bleiben, `valid_to: null` öffnet den Zeitraum wieder.

| Feld | Typ | Bedeutung |
|---|---|---|
| `value_id` | UUID? | neuer Wert, nicht archiviert |
| `instrument_id` | UUID? | nur `instruments`: neues Instrument |
| `instrument_name` | Text? | nur `instruments`: neues Instrument per Name |
| `valid_from` | Datum? | Beginn; nur bei Instrumenten darf er `null` sein |
| `valid_to` | Datum? | Ende, `null` öffnet den Zeitraum |
| `remark` | Text? | Bemerkung, höchstens 255 Zeichen |
| `counts_for_honours` | Boolean? | nur Status |
| `rank` | Zahl? | nur Instrument, 1 bis 99 |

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
| `remark` | Text | Bemerkung des neuen Zeitraums |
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
| `valid_from` | Datum | Beginn |
| `valid_to` | Datum? | Ende, `null`, solange der Zeitraum läuft |
| `remark` | Text | Bemerkung |
| `current` | Boolean | gilt am Stichtag `on` der Anfrage |
| `counts_for_honours` | Boolean? | nur bei Status: ob die Zeit für Ehrungen zählt, sonst `null` |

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
| `remark` | Text | Bemerkung |
| `current` | Boolean | gilt am Stichtag |

### RegisterPersonOut

Das Stammblatt einer Person. Antwort von `GET`, `POST` und `PATCH …/register/people`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id der Person |
| `member_number` | Text | Mitgliedsnummer, im Verein eindeutig |
| `salutation` | Text | Anrede |
| `first_name` | Text | Vorname |
| `last_name` | Text | Nachname |
| `birth_name` | Text | Geburtsname |
| `birth_date` | Datum? | Geburtsdatum |
| `birth_place` | Text | Geburtsort |
| `marital_status` | Text | Familienstand |
| `wedding_date` | Datum? | Hochzeitsdatum |
| `occupation` | Text | Beruf |
| `street` | Text | Straße und Hausnummer |
| `postal_code` | Text | Postleitzahl |
| `city` | Text | Ort |
| `district` | Text | Ortsteil |
| `country` | Text | Land |
| `remark` | Text | kurze Bemerkung für Listen |
| `memo` | Text? | lange Notiz; `null` für jeden ohne `mitglieder.bearbeiten` |
| `gema_free` | Boolean | von der GEMA-Meldung ausgenommen |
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
| `first_name` | Text | Vorname, höchstens 120 Zeichen; Vor- oder Nachname muss gefüllt sein |
| `last_name` | Text | Nachname, höchstens 120 Zeichen |
| `contact_kind` | Text | Art des Kontakts, Standard `phone` (Werte wie [ContactIn](#contactin)) |
| `contact_value` | Text | Nummer oder Adresse, höchstens 255 Zeichen; leer legt keinen Kontakt an |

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

### PersonIn

Body von `POST …/register/people`. Ein Vorname oder Nachname ist nötig, alle Texte sind sonst optional und leer, wenn sie fehlen.

| Feld | Typ | Bedeutung |
|---|---|---|
| `member_number` | Text? | Mitgliedsnummer, 1 bis 32 Zeichen; ohne Angabe die nächste freie |
| `salutation` | Text | Anrede, höchstens 64 Zeichen |
| `first_name` | Text | Vorname, höchstens 120 Zeichen |
| `last_name` | Text | Nachname, höchstens 120 Zeichen |
| `birth_name` | Text | Geburtsname, höchstens 120 Zeichen |
| `birth_date` | Datum? | Geburtsdatum, nicht in der Zukunft |
| `birth_place` | Text | Geburtsort, höchstens 120 Zeichen |
| `marital_status` | Text | Familienstand, höchstens 64 Zeichen |
| `wedding_date` | Datum? | Hochzeitsdatum |
| `occupation` | Text | Beruf, höchstens 120 Zeichen |
| `street` | Text | Straße, höchstens 200 Zeichen |
| `postal_code` | Text | Postleitzahl, höchstens 32 Zeichen |
| `city` | Text | Ort, höchstens 120 Zeichen |
| `district` | Text | Ortsteil, höchstens 120 Zeichen |
| `country` | Text | Land, höchstens 120 Zeichen |
| `remark` | Text | kurze Bemerkung, höchstens 255 Zeichen |
| `memo` | Text | lange Notiz, höchstens 20000 Zeichen |
| `gema_free` | Boolean | von der GEMA-Meldung ausgenommen, Standard `false` |
| `contacts` | Liste von [ContactIn](#contactin) | Kontakte, höchstens 50 |
| `initial_status_id` | UUID? | Status, mit dem die Person beginnt (Eintrag der Statusliste, nicht archiviert); ohne Angabe keiner |
| `initial_status_from` | Datum? | Beginn dieses Status, ohne Angabe heute |
| `confirm_duplicate` | Boolean | anlegen, obwohl es eine Person mit gleichem Namen und Geburtsdatum gibt (sonst `409` mit den Treffern), Standard `false` |

### PersonPatch

Body von `PATCH …/register/people/{person_id}`. Ausgelassene Felder bleiben, `null` leert einen Text oder ein Datum (nicht aber `member_number`).

| Feld | Typ | Bedeutung |
|---|---|---|
| `member_number` | Text? | neue Mitgliedsnummer, 1 bis 32 Zeichen, nicht leer |
| `salutation`, `first_name`, `last_name`, `birth_name`, `birth_date`, `birth_place`, `marital_status`, `wedding_date`, `occupation`, `street`, `postal_code`, `city`, `district`, `country`, `remark`, `memo`, `gema_free` | wie in [PersonIn](#personin) | die Felder mit denselben Grenzen; Vor- und Nachname dürfen danach nicht beide leer sein |
| `contacts` | Liste von [ContactIn](#contactin)? | ersetzt alle Kontakte der Person in dieser Reihenfolge, höchstens 50; `null` leert die Liste |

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
| `salutation` | Text | Anrede |
| `first_name` | Text | Vorname |
| `last_name` | Text | Nachname |
| `birth_name` | Text | Geburtsname |
| `birth_date` | Datum? | Geburtsdatum |
| `birth_place` | Text | Geburtsort |
| `marital_status` | Text | Familienstand |
| `wedding_date` | Datum? | Hochzeitsdatum |
| `occupation` | Text | Beruf |
| `street` | Text | Straße und Hausnummer |
| `postal_code` | Text | Postleitzahl |
| `city` | Text | Ort |
| `district` | Text | Ortsteil |
| `country` | Text | Land |
| `remark` | Text | kurze Bemerkung für Listen |
| `gema_free` | Boolean | von der GEMA-Meldung ausgenommen |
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
| `bank` | Liste von Text | Bankdaten, maskiert wie `DE…7158`; leer, bis es Bankdaten gibt (#719) |
| `created_at` | Zeitstempel | angelegt |
| `updated_at` | Zeitstempel | zuletzt geändert |

### OwnPatch

Body von `PATCH …/register/me` (#715): was ein Mitglied an seinem Eintrag selbst ändern darf. Jedes andere Feld, etwa ein Name, das Geburtsdatum, der Status oder die Notiz, wird mit `422` abgelehnt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `street` | Text? | Straße und Hausnummer, höchstens 200 Zeichen; `null` leert |
| `postal_code` | Text? | Postleitzahl, höchstens 32 Zeichen |
| `city` | Text? | Ort, höchstens 120 Zeichen |
| `district` | Text? | Ortsteil, höchstens 120 Zeichen |
| `country` | Text? | Land, höchstens 120 Zeichen |
| `consents` | [ConsentChanges](#consentchanges)? | Einwilligungen, die erteilt oder widerrufen werden; ausgelassene bleiben |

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
| `kind` | [ContactKind](#contactkind)? | Art des Kontakts |
| `scope` | [ContactScope](#contactscope)? | privat oder geschäftlich |
| `value` | Text? | Nummer oder Adresse, höchstens 255 Zeichen |
| `remark` | Text? | Bemerkung, höchstens 255 Zeichen |
| `sharing` | [Sharing](#sharing)? | bis zu welcher Ebene der Kontakt weitergegeben werden darf |

### ConsentOut

Eine Einwilligung einer Person (#715), Element von `consents` in [OwnRegisterOut](#ownregisterout) und [RegisterPersonOut](#registerpersonout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind` | [ConsentKind](#consentkind) | welche Einwilligung |
| `granted` | Boolean | ob sie jetzt erteilt ist; nie gesetzt heißt `false` |
| `changed_at` | Zeitstempel? | wann sie zuletzt erteilt oder widerrufen wurde, `null` solange sie nie gesetzt wurde |
| `changed_by_id` | UUID? | wer sie zuletzt gesetzt hat (die Person selbst oder der Mitgliederwart auf Papier) |
| `changed_by_name` | Text | Name dieses Benutzers, leer ohne einen |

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
| `changed_by_name` | Text | Name dieses Kontos, leer ohne eines |
| `done_at` | Zeitstempel? | wann der Hinweis erledigt wurde, `null` solange er offen ist |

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
| `bearbeiten` | nur Mitglieder mit `mitglieder.bearbeiten` oder `mitglieder.einrichten`; für alle anderen gibt es das Feld nicht, auch nicht über seine Id (`404`) |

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
| `years` | Zahl? | volle Jahre, die erreicht sein müssen, `null` ohne Regel |
| `function_value_id` | UUID? | Funktion einer Regel `function_years`, `null` für jede Funktion |
| `function_name` | Text | Name dieser Funktion, leer ohne |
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
| `years` | Zahl? | 1 bis 100, Pflicht mit einer Regel, ohne Regel nicht erlaubt (`422`) |
| `function_value_id` | UUID? | nur bei `function_years`: Id einer Funktion aus `…/register/values` |

### HonourPatch

Body von `PATCH …/register/honour-catalog/{honour_id}`; ausgelassene Felder bleiben.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | neuer Name |
| `issuer` | [HonourIssuer](#honourissuer) | neuer Herausgeber |
| `basis` | [HonourBasis](#honourbasis) | neue Grundlage; `none` entfernt Jahre und Funktion |
| `years` | Zahl | neue Jahre |
| `function_value_id` | UUID? | neue Funktion, `null` für jede Funktion |
| `archived` | Boolean | archivieren oder wieder anbieten |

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
| `occasion` | Text | wo sie überreicht wurde oder wird |
| `remark` | Text | Bemerkung |
| `has_certificate` | Boolean | ob eine Urkunde gespeichert ist |
| `certificate_name` | Text | Dateiname der Urkunde, leer ohne |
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
| `year` | Zahl | Jahr der Ehrung |
| `awarded_on` | Datum | Tag der Verleihung |
| `occasion` | Text | Anlass |
| `remark` | Text | Bemerkung |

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
| `years_exact` | Zahl | dieselbe Zeit mit einer Nachkommastelle: volle Jahre plus die Zehntel des laufenden, abgeschnitten |
| `since` | Datum? | erster Tag, den die Grundlage zählt |
| `joined` | Datum? | erster Tag eines Status als Mitglied (der Eintritt) |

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
| `occasion` | Text | Anlass |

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
| `function_years` | Funktionsjahre: die Zeiträume einer Funktion oder aller Funktionen |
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
| `obtained_on` | Datum | Tag des Erwerbs, beim Führungszeugnis der Tag der Einsicht |
| `valid_to` | Datum? | letzter Tag der Gültigkeit, `null` wenn sie nie abläuft |
| `state` | [QualificationState](#qualificationstate) | Stand heute |
| `days_left` | Zahl? | Tage bis `valid_to`, negativ wenn vorbei, `null` ohne Ende |
| `remark` | Text | Bemerkung |
| `has_proof` | Boolean | ob ein Nachweis gespeichert ist |
| `proof_name` | Text | Dateiname des Nachweises, leer ohne |
| `created_at` | Zeitpunkt | Zeitpunkt des Anlegens |

### QualificationRowOut

Ein Eintrag der Übersicht des Vereins (`GET …/register/qualifications`): alle Felder von [QualificationOut](#qualificationout) und dazu die Person.

| Feld | Typ | Bedeutung |
|---|---|---|
| `person_id` | UUID | Id der Person |
| `person_name` | Text | Name der Person |
| `member_number` | Text | Mitgliedsnummer |

### QualificationIn

Body von `POST …/register/people/{person_id}/qualifications`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `kind_value_id` | UUID | Id eines Eintrags der Werteliste `qualification` (`GET …/register/values?kind=qualification`) |
| `obtained_on` | Datum | Tag des Erwerbs, nicht in der Zukunft (`422`) |
| `valid_to` | Datum? | letzter Tag der Gültigkeit, nicht vor `obtained_on` (`422`) |
| `remark` | Text? | Bemerkung, höchstens 255 Zeichen |

### QualificationPatch

Body von `PATCH …/register/people/{person_id}/qualifications/{entry_id}`; ausgelassene Felder bleiben.

| Feld | Typ | Bedeutung |
|---|---|---|
| `obtained_on` | Datum | Tag des Erwerbs |
| `valid_to` | Datum? | letzter Tag der Gültigkeit, `null` entfernt das Ende |
| `remark` | Text | Bemerkung |

### TeacherOut

Die Ausbilder-Angaben einer Person (#718). Antwort der Routen unter `…/register/people/{person_id}/teacher`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `exists` | Boolean | `false`, wenn für die Person nichts gespeichert ist |
| `instruments` | Text | unterrichtete Instrumente, freier Text |
| `students` | Zahl? | Anzahl der Schüler, `null` wenn nicht angegeben |
| `weekly_hours` | Dezimalzahl als Text? | Wochenstunden, `null` wenn nicht angegeben |
| `hourly_rate` | Dezimalzahl als Text? | Stundensatz in Euro; `null`, wenn nicht angegeben oder dem Mitglied `mitglieder.beitraege` fehlt |
| `hourly_rate_visible` | Boolean | ob das Mitglied den Stundensatz sehen und ändern darf |
| `remark` | Text | Bemerkung |

### TeacherPatch

Body von `PATCH …/register/people/{person_id}/teacher`; ausgelassene Felder bleiben, `null` leert eine Zahl.

| Feld | Typ | Bedeutung |
|---|---|---|
| `instruments` | Text | unterrichtete Instrumente, höchstens 255 Zeichen |
| `students` | Zahl? | Anzahl der Schüler, 0 bis 10000 |
| `weekly_hours` | Dezimalzahl? | Wochenstunden, höchstens 168, zwei Nachkommastellen |
| `hourly_rate` | Dezimalzahl? | Stundensatz in Euro, höchstens 9999,99, zwei Nachkommastellen; nur mit `mitglieder.beitraege` (`403` ohne) |
| `remark` | Text | Bemerkung, höchstens 255 Zeichen |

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

### FeeKindIn

Body von `POST …/register/fee-kinds`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | Name, 1 bis 100 Zeichen, im Verein eindeutig (`409`) |
| `amount` | Dezimalzahl | Euro, 0 bis 99999,99, zwei Nachkommastellen |
| `rhythm` | [FeeRhythm](#feerhythm) | Standard `yearly` |
| `due_month` | Zahl | Standard 1, 1 bis 12 |
| `due_day` | Zahl | Standard 1, 1 bis 28 |
| `suggest_max_age` | Zahl? | 0 bis 120 |
| `suggest_status_id` | UUID? | Status des Vereins |
| `family` | Boolean | Standard `false` |

### FeeKindPatch

Body von `PATCH …/register/fee-kinds/{fee_kind_id}`; ausgelassene Felder bleiben.

| Feld | Typ | Bedeutung |
|---|---|---|
| `name` | Text | wie bei [FeeKindIn](#feekindin) |
| `amount` | Dezimalzahl | wie bei [FeeKindIn](#feekindin) |
| `rhythm` | [FeeRhythm](#feerhythm) | Rhythmus |
| `due_month` | Zahl | 1 bis 12 |
| `due_day` | Zahl | 1 bis 28 |
| `suggest_max_age` | Zahl? | 0 bis 120, `null` entfernt den Vorschlag |
| `suggest_status_id` | UUID? | `null` entfernt den Vorschlag |
| `family` | Boolean | Familienart |
| `archived` | Boolean | archiviert die Art oder holt sie zurück |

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
| `creditor_id` | Text | Gläubiger-ID für Lastschriften, leer ohne |
| `data_encryption_available` | Boolean | `false`, solange `DATA_ENCRYPTION_KEY` nicht gesetzt ist: IBANs lassen sich weder speichern noch ändern |

### FeeSettingsPatch

Body von `PATCH …/register/fee-settings`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `creditor_id` | Text | Gläubiger-ID der Form `DE98ZZZ09999999999`, höchstens 40 Zeichen; leer entfernt sie (`422` bei falscher Form) |

### PersonFeeOut

Ein Beitrag einer Person (#719). Antwort der Routen unter `…/register/people/{person_id}/fees`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Beitrags |
| `fee_kind_id` | UUID | Id der Beitragsart |
| `fee_kind_name` | Text | Name der Art |
| `valid_from` | Datum | erster Tag |
| `valid_to` | Datum? | letzter Tag, `null` ohne Ende |
| `amount` | Dezimalzahl als Text | Euro je Zahlung: 0 bei Befreiung, sonst `own_amount` oder der Betrag der Art |
| `own_amount` | Dezimalzahl als Text? | eigener Betrag dieser Zuweisung, `null` für den der Art |
| `exempt` | Boolean | befreit |
| `payer_person_id` | UUID? | wer bei einer Familienart zahlt |
| `payer_name` | Text | Name des Zahlungspflichtigen, leer ohne |
| `remark` | Text | Bemerkung |

### PersonFeeIn

Body von `POST …/register/people/{person_id}/fees`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `fee_kind_id` | UUID | Beitragsart des Vereins, nicht archiviert (`409`) |
| `valid_from` | Datum | erster Tag |
| `valid_to` | Datum? | letzter Tag, nicht vor `valid_from` (`422`) |
| `amount` | Dezimalzahl? | eigener Betrag, 0 bis 99999,99; `null` nimmt den der Art |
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
| `amount` | Dezimalzahl? | `null` nimmt den Betrag der Art |
| `exempt` | Boolean | befreit |
| `payer_person_id` | UUID? | `null` entfernt den Zahlungspflichtigen |
| `remark` | Text | Bemerkung, höchstens 255 Zeichen |

### BankOut

Die Bankdaten einer Person (#719), die IBAN nur maskiert. Antwort der Routen unter `…/register/people/{person_id}/bank`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `exists` | Boolean | `false`, wenn für die Person nichts gespeichert ist |
| `data_encryption_available` | Boolean | `false`, solange `DATA_ENCRYPTION_KEY` nicht gesetzt ist |
| `payment_method` | [PaymentMethod](#paymentmethod) | Zahlungsart, ohne Daten `transfer` |
| `has_iban` | Boolean | ob eine IBAN gespeichert ist |
| `iban_hint` | Text | Land und letzte vier Stellen, etwa `DE•• •••• 3000`, leer ohne IBAN |
| `bic` | Text | BIC, leer ohne |
| `holder_name` | Text | Name des Kontoinhabers |
| `holder_person_id` | UUID? | Person als Kontoinhaber |
| `mandate_reference` | Text? | Mandatsreferenz |
| `mandate_date` | Datum? | Tag der Unterschrift |
| `mandate_first_used` | Datum? | erste Benutzung |
| `mandate_last_used` | Datum? | letzte Benutzung |
| `mandate_state` | [MandateState](#mandatestate) | Stand des Mandats |

### BankPatch

Body von `PATCH …/register/people/{person_id}/bank`; ausgelassene Felder bleiben.

| Feld | Typ | Bedeutung |
|---|---|---|
| `payment_method` | [PaymentMethod](#paymentmethod) | Zahlungsart |
| `iban` | Text | neue IBAN, wird geprüft und verschlüsselt gespeichert; leer lässt die gespeicherte (`409` ohne `DATA_ENCRYPTION_KEY`, `422` bei ungültiger IBAN) |
| `clear_iban` | Boolean | `true` entfernt die IBAN (`409` ohne `DATA_ENCRYPTION_KEY`) |
| `bic` | Text | BIC, höchstens 20 Zeichen |
| `holder_name` | Text | Kontoinhaber, höchstens 100 Zeichen |
| `holder_person_id` | UUID? | `null` entfernt ihn |
| `mandate_reference` | Text | höchstens 35 Zeichen, im Verein eindeutig (`409`); leer: aus der Mitgliedsnummer, sobald ein Mandatstag gesetzt ist |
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

Stand des Lastschriftmandats ([BankOut](#bankout)).

| Wert | Bedeutung |
|---|---|
| `none` | kein Mandat |
| `active` | Mandat vorhanden und benutzbar |
| `expired` | 36 Monate nicht benutzt, ein neues Mandat ist nötig |

### QualificationState

Stand einer Qualifikation ([QualificationOut](#qualificationout)).

| Wert | Bedeutung |
|---|---|
| `valid` | gilt, das Ende liegt weiter als 60 Tage weg oder fehlt |
| `expiring` | läuft bald ab: das Ende liegt in den nächsten 60 Tagen |
| `expired` | abgelaufen: das Ende liegt vor heute |
| `superseded` | erneuert: ein späterer Eintrag derselben Qualifikation ersetzt ihn |

### RegisterChangesOut

Antwort von `GET /g/{slug}/register/sync` (#726).

| Feld | Typ | Bedeutung |
|---|---|---|
| `cursor` | Text | Undurchsichtiger Cursor für den nächsten Aufruf als `since`. Die App speichert ihn erst, wenn sie die Seite übernommen hat |
| `has_more` | Bool | Es folgt sofort eine weitere Seite |
| `full` | Bool | Die Seite gehört zu einem vollständigen Abgleich (der Aufruf hatte keinen Cursor). Nach dessen letzter Seite (`has_more` falsch) löscht die App alle Personen, die der Vollabgleich nicht genannt hat |
| `people` | Liste von [RegisterPersonOut](#registerpersonout) | Neue oder geänderte Personen als ganzes Stammblatt, ohne `memo` und `access_link` (beide `null`). Felder mit Sichtbarkeit `bearbeiten` und Fotos nicht freigegebener Personen nur mit `mitglieder.bearbeiten`. Tagesabhängige Werte (`age`, `minor`, `main_status`, `current`, `active_years`) gelten für den Tag der Antwort |
| `deleted` | Liste von UUID | Ids gelöschter Personen; die App entfernt sie samt allem, was sie lokal dazu hält |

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
| `years` | Zahl | erreichtes Alter (Geburtstag) oder volle Mitgliedsjahre (Jubiläum) |
| `kind` | Text | `birthday` oder `anniversary` |

### MandateDueOut

Ein Lastschriftmandat, das bald abläuft, in [UpcomingOut](#upcomingout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `person_id` | UUID | Id der Person |
| `name` | Text | Name der Person |
| `expires_on` | Datum | Tag, an dem das Mandat abläuft |

### PrivacyOut

Antwort von `GET …/register/privacy` (#724).

| Feld | Typ | Bedeutung |
|---|---|---|
| `retention` | [RetentionOut](#retentionout) | Aufbewahrungsfristen des Vereins |
| `due` | Liste von [DuePersonOut](#duepersonout) | Personen, deren Frist vorbei ist (Löschung fällig) |

### RetentionIn

Body von `PUT …/register/privacy` (#960). Alle drei Werte werden ersetzt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `left_months` | Zahl | Monate nach dem Austritt, 1 bis 240 |
| `deceased_months` | Zahl? | Monate nach dem Tod, 1 bis 600, `null` oder weggelassen für nie |
| `keep_chronicle` | Wahrheitswert | ob Name, Nummer, Ehrungen und Zeiträume nach einer Löschung bleiben, Standard `false` |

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

### BankLogOut

Antwort von `GET …/register/bank-log` (#928): eine Seite des Protokolls, neueste zuerst. Kein Eintrag enthält einen Bankwert.

| Feld | Typ | Bedeutung |
|---|---|---|
| `rows` | Liste von [BankAccessOut](#bankaccessout) | Einträge dieser Seite |
| `page` | Zahl | Nummer dieser Seite ab 1 |
| `pages` | Zahl | Zahl der Seiten |
| `total` | Zahl | Zahl aller Einträge |

### BankAccessOut

Ein Zugriff auf Bankdaten in [BankLogOut](#banklogout).

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | Id des Eintrags |
| `person_id` | UUID? | Id der Person, `null` nach deren Löschung |
| `member_number` | Text | Mitgliedsnummer der Person |
| `user_id` | UUID? | Id des Benutzers, `null` nach dessen Löschung |
| `user_name` | Text | Name des Benutzers |
| `action` | Text | `view` (angesehen), `change` (geändert), `delete` (gelöscht) oder `information` (Auskunft) |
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
| `kind` | Text | `address`, `phone`, `birthdays`, `anniversaries`, `areas` oder `report` |
| `title` | Text | Überschrift der Liste |
| `columns` | Liste von Text | Spaltenüberschriften |
| `rows` | Liste von Listen von Text | eine Liste von Text je Zeile, so lang wie `columns` |
| `note` | Text | was die Liste auslässt (etwa fehlende Einwilligungen oder Kürzung), leer ohne |
| `first` | Datum? | erster Tag des Zeitraums, nur bei `birthdays` und `anniversaries`, sonst `null` |
| `last` | Datum? | letzter Tag des Zeitraums |
| `on` | Datum? | Stichtag der Filter |
