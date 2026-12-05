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

`Role` fasst nur zusammen, welche Stufe jemand hat. Die Standardrollen `board` (Vorstand) und `inventar` (Inventarwart) gehören nicht dazu: Wer nur sie trägt, hat `role` `member`. Was jemand darf, steht in `permissions`. Ein App-Admin ohne Mitgliedschaft in einer Gruppe erscheint dort mit `editor`.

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

Anlass einer Setlist.

| Wert | Bedeutung |
|---|---|
| `concert` | Konzert |
| `rehearsal` | Probe |
| `parade` | Umzug, Marsch |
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
| `features` | Liste von Text | Eingeschaltete Funktionen. Bekannt: `changes` (Offline-Abgleich über `GET /g/{slug}/changes`), `inventory_changes` (Offline-Abgleich des Inventars über `GET /g/{slug}/inventory/changes`, wo die Gruppe das Modul eingeschaltet hat), `quotas` (Kontingente gelten, `409` mit `quota_exceeded` ist möglich), `short_links` (Kurzlinks in QR-Codes, `GET /links/{code}`). `demo` (Demo-Installation: Die App zeigt die Demo-Benutzer aus `GET /demo/users` statt der Anmeldung beim Anbieter, siehe [Anmeldung in der Demo](ablaeufe.md#anmeldung-in-der-demo)). Unbekannte Werte ignoriert die App. Der frühere Schlüssel `app_membership` entfällt: Mitglieder nimmt der Vorstand im Web auf, die API hat dafür keinen Endpunkt. Eine App zeigt keinen Weg zum Beitreten und setzt keinen Schlüssel dafür voraus |
| `source_url` | Text? | Quellcode dieser Installation (AGPL), `null` ohne Angabe |
| `short_link_url` | Text | Muster der Kurzlinks in QR-Codes, `{code}` steht für den Code (z. B. `https://noten.example.org/l/{code}`). Daran erkennt die App gescannte Links dieses Servers. Neues Feld |
| `app_redirect_uri` | Text | Redirect-URI der nativen Apps, immer `tutti://oauth` und für jede Installation gleich. Der Betreiber trägt sie beim Identitätsanbieter als Redirect-URI des App-Clients ein, die App darf sie mit ihrer eigenen vergleichen. Authelia unterstützt sie nicht (erlaubt nur `http`/`https`), dort ist keine App-Anmeldung möglich. Neues Feld |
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
| `label` | Text | Name der Rolle auf Deutsch |
| `description` | Text | eine Zeile auf Deutsch, was der Benutzer darf |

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
| `avatar_url` | Text? | Pfad des Profilbilds (mit Token abrufen), `null` heißt: Initialen zeigen |
| `score_columns` | Liste von Text? | Felder der Notenliste neben dem Titel, `null` für den Standard |
| `onboarding` | [OnboardingInfo](#onboardinginfo) | Einrichten des Profils nach dem ersten Login, wie im Web |
| `show_recordings` | Wahrheitswert | „Meine Mappe“ zeigt zu jedem Stück den Link zur Aufnahme, gewählt auf der Mappenseite. Nur lesend. Neues optionales Feld (#530) |
| `groups` | Liste von [GroupInfo](#groupinfo) | Gruppen des Benutzers |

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

### OnboardingInput

| Feld | Typ | Bedeutung |
|---|---|---|
| `state` | Text, **Pflicht** | `open` (später), `done` (eingerichtet) oder `skipped` (übersprungen). `welcome` setzt nur der erste Login |

### GroupInfo

| Feld | Typ | Bedeutung |
|---|---|---|
| `slug` | Text | Kurzname der Gruppe, Teil jedes Gruppenpfads |
| `name` | Text | Name der Gruppe |
| `role` | [Role](#role) | Stufe des Benutzers in dieser Gruppe (Zusammenfassung: `editor` mit der Rolle Notenwart, sonst `member`). Kennt weder Vorstand noch Modulrollen, zum Anzeigen dient `role_names`. Für den App-Admin ohne Mitgliedschaft `editor` |
| `role_names` | Liste von Text | Namen der Rollen des Benutzers in dieser Gruppe zum Anzeigen: zuerst Vorstand, dann die Rollen der Module, dann eigene Rollen der Gruppe nach Name. „Mitglied“ nur, wenn er sonst keine Rolle hat. Für den App-Admin ohne Mitgliedschaft leer |
| `modules` | Liste von [ModuleInfo](#moduleinfo) | eingeschaltete Module in Reihenfolge der Navigation |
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
| `modules` | Liste von [ModuleStatsOut](#modulestatsout) | Kennzahlen der eingeschalteten Module, die welche anmelden (derzeit `noten` und `inventar`, Schlüssel siehe [Endpunkte, noten](endpunkte.md#kennzahlen-des-moduls-noten) und [Endpunkte, inventar](endpunkte.md#kennzahlen-des-moduls-inventar)). Neues Feld, immer vorhanden |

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
| `label` | Text | deutsche Beschreibung |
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

Ein Exportauftrag eines Kontos.

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | |
| `state` | [ExportState](#exportstate) | Fortschritt |
| `created_at` | Zeitpunkt | |
| `finished_at` | Zeitpunkt? | wann er fertig oder fehlgeschlagen ist |
| `expires_at` | Zeitpunkt? | bis wann das ZIP bereitliegt |
| `size_bytes` | Zahl? | Größe des ZIP |
| `error` | Text? | warum ein Export fehlgeschlagen ist, auf Deutsch |

### PermissionOut

Eine Berechtigung, die eine Rolle vergeben kann.

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | fester Bezeichner, `<bereich>.<aktion>`, zum Beispiel `noten.schreiben` |
| `label` | Text | kurze deutsche Beschreibung |
| `module` | Text? | Schlüssel des Moduls, dem sie gehört, `null` für den Kern |

### RoleOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | UUID | |
| `name` | Text | |
| `standard` | Bool | Standardrolle (`member`, `board`, `editor`, `inventar`): Die App verwaltet sie, sie ist schreibgeschützt |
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
| `from_oidc` | Bool | Immer `false`: Mitgliedschaften liegen in der App, der Anbieter vergibt keine. Nur noch für Clients von v1 vorhanden, optional (Voreinstellung `false`), nicht auswerten |

### MemberRolesInput

| Feld | Typ | Bedeutung |
|---|---|---|
| `role_ids` | Liste von UUID, **Pflicht** | die Rollen, die das Mitglied von jetzt an trägt, mindestens eine |

### RoleLogEntry

| Feld | Typ | Bedeutung |
|---|---|---|
| `at` | Zeitpunkt | |
| `actor` | Text | Name des Benutzers, der geändert hat, zum Zeitpunkt der Änderung |
| `action` | Text | `role.create`, `role.update`, `role.delete`, `member.add` (Aufnahme im Web), `member.roles` oder `member.remove` |
| `subject` | Text | Name der Rolle oder des Mitglieds |
| `detail` | Text? | was sich geändert hat, auf Deutsch |

### ModuleInfo

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | stabile Kennung: `noten`, `import`, `inventar` |
| `label` | Text | Name des Moduls für die Oberfläche |

### SuggestionOut

Ein vorhandener Wert eines Eingabefelds, siehe `GET /g/{slug}/suggest/{field}`.

| Feld | Typ | Bedeutung |
|---|---|---|
| `value` | Text | der Wert, wie gespeichert; diese Schreibweise übernehmen |
| `count` | Zahl | wie viele Einträge ihn verwenden |

---

## Notensätze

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
| `musical_key_name` | Text? | deutsche Anzeige der Tonart, z. B. `Es-Dur`, `fis-Moll`, `null` ohne `musical_key`. Nur lesend. Neues optionales Feld |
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
| `label` | Text | deutscher Name des Ereignisses, bei Gegenständen `retired` = „Ausgesondert“, `restored` = „Wieder aufgenommen“, `moved` = „Umgebucht“, `loaned` = „Ausgegeben“, `confirmed` = „Empfang bestätigt“ |
| `occurred_at` | Zeitpunkt | wann |
| `actor_id` | UUID? | wer, `null`, wenn der Benutzer nicht mehr existiert oder einer anderen Gruppe angehört (`confirmed` durch ein Mitglied der ausgebenden Partnergruppe) |
| `actor_name` | Text? | Name zur Zeit des Eintrags, bleibt bestehen; `null` in denselben Fällen wie `actor_id` außer einem gelöschten Benutzer |
| `data` | Objekt | Einzelheiten: bei `updated` `{"changes": {Feld: [alt, neu]}}`, bei `files_*` `{"files": [...]}`, bei Ausleihen Empfänger und Daten (Empfänger, Kontakt und Zustand nur mit dem Ausleihrecht; `condition` ist ein Wert von [Condition](#condition), bei Ereignissen vor #492 der damals eingetragene Text). Bei Ausgaben eines Gegenstands durch eine andere Gruppe fehlen `recipient_name`, `recipient_kind`, `recipient_contact` und `note`, dafür steht `lending_group` (Name der ausgebenden Gruppe). `confirmed` hat die Daten der Ausleihe plus `terms` (Bezeichnung des Bereichs der Leihbedingungen oder `null`), ohne Ausleihrecht nur Daten und `terms`. Bei Gegenständen: `created` und `deleted` mit Bezeichnung, Inventarnummer, Kategorie, Menge, Einheit und Standort, `updated` mit `changes` (Schlüssel `name`, `number`, `manufacturer`, `model`, `serial_number`, `quantity`, `unit`, `condition` als deutscher Name, `location`, `last_checked_on`, `replacement_value`, `note`, `purchase_date`, `purchase_shop`, `invoice_number`, `purchase_cost`, `receipt_filename`, `category` als Name und `details.<Schlüssel>` für Felder der Gegenstandsart), `retired` mit `{on, reason}`, `restored` mit `{on}`, `moved` mit `{from, to}` (Gruppennamen) |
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
| `recipient_kind` | [RecipientKind](#recipientkind) | Mitglied oder Freitext |
| `recipient_membership_id` | UUID? | Mitgliedschaft bei `member`, `null` bei Freitext oder nach dem Austritt |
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
| `label` | Text | deutscher Name des Bereichs, zum Beispiel `Instrumente` |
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
| `recipient` | Text | ja | Name, 1 bis 200 Zeichen. Passt er genau auf ein Mitglied, wird es `member`, sonst `text` |
| `contact` | Text? | nein | Kontakt, höchstens 200 Zeichen, nur für Freitext-Empfänger |
| `issued_on` | Datum? | nein | Standard heute |
| `due_on` | Datum? | nein | geplante Rückgabe, nicht vor der Ausgabe |
| `condition` | [Condition](#condition)? | nein | Zustand bei der Ausgabe: Wert oder deutsche Bedeutung (`Gut`), anderes `422` |
| `note` | Text? | nein | Notiz, höchstens 2000 Zeichen |
| `quantity` | Zahl | nein | Einheiten, mindestens 1, Standard 1. Über 1 nur für einen Bestand, höchstens dessen freie Einheiten. Neues optionales Feld |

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
| `reason` | Text | deutscher Grund, zum Beispiel schon ausgegeben, ausgesondert oder „Nicht gefunden.“ |

### IssueInput

Anfrage von `POST /g/{slug}/inventory/items/{item_id}/loans`. Der Gegenstand steht im Pfad, die Art `inventar.item` ist fest.

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `recipient` | Text | ja | Name, 1 bis 200 Zeichen. Passt er genau auf ein Mitglied, wird es `member`, sonst `text` |
| `contact` | Text? | nein | Kontakt, höchstens 200 Zeichen, nur für Freitext-Empfänger |
| `issued_on` | Datum? | nein | Standard heute |
| `due_on` | Datum? | nein | geplante Rückgabe, nicht vor der Ausgabe |
| `condition` | [Condition](#condition)? | nein | Zustand bei der Ausgabe: Wert oder deutsche Bedeutung (`Gut`), anderes `422` |
| `note` | Text? | nein | Notiz, höchstens 2000 Zeichen |
| `with_parts` | Wahrheitswert | nein | Standard `false`. `true` gibt die Teile des Satzes mit aus, jedes mit eigener Ausleihe. Neues optionales Feld |
| `quantity` | Zahl | nein | Einheiten, mindestens 1, Standard 1. Über 1 nur für einen Bestand, höchstens dessen freie Einheiten. Neues optionales Feld |

### ExtendInput

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `due_on` | Datum? | ja | neuer Termin, `null` für ohne Termin |
| `note` | Text? | nein | Notiz, höchstens 2000 Zeichen |

### ReturnInput

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `returned_on` | Datum? | nein | Standard heute, nicht vor der Ausgabe |
| `condition` | [Condition](#condition)? | nein | Zustand bei der Rückgabe: Wert oder deutsche Bedeutung (`Gut`), anderes `422` |
| `note` | Text? | nein | Notiz, höchstens 2000 Zeichen |
| `quantity` | Zahl? | nein | nur für Bestände: Einheiten, die zurückkommen, mindestens 1, höchstens die ausgegebenen der Ausleihe. Leer heißt alle. Bei weniger bleibt der Rest als offene Ausleihe unter der alten Id, die Antwort ist die neue, geschlossene Ausleihe. Neues optionales Feld |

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
| `skipped` | Liste von Text | nur bei der Ausgabe: je nicht ausgegebenem Teil ein deutscher Text aus Bezeichnung und Grund (zum Beispiel schon ausgegeben); leer sonst |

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
| `skipped` | Liste von Text | nur bei der Ausgabe: je nicht ausgegebenem Teil ein deutscher Text aus Bezeichnung und Grund; leer sonst |

Bei `422` ist `detail` kein Text, sondern `{"message": Text, "problems": [{"item_id": UUID, "label": Text, "error": Text}]}`: `label` ist Inventarnummer und Name (leer bei einem unbekannten Gegenstand), `error` der deutsche Grund.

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
| `kind` | [SetlistKind](#setlistkind) | Anlass, `repertoire` für eine Mappe |
| `status` | [SetlistStatus](#setliststatus) | geplant oder gespielt (eine Mappe ist immer `planned`) |
| `played_at` | Zeitpunkt? | wann als gespielt markiert |
| `sort_mode` | [SetlistSortMode](#setlistsortmode) | Reihenfolge der Stücke. Neues Feld |

### SetlistDetail

Eine Setlist mit Zeilen. Hat alle Felder von [SetlistSummary](#setlistsummary) und zusätzlich:

| Feld | Typ | Bedeutung |
|---|---|---|
| `rows` | Liste von [RowOut](#rowout) | Zeilen in Reihenfolge, bei gespielten Setlists der eingefrorene Stand |
| `total_duration_seconds` | Zahl | Summe der bekannten Dauern, Stücke ohne Dauer zählen 0 |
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
| `kind` | [SetlistKind](#setlistkind) | ja | Anlass, oder `repertoire` für eine Mappe. Nach dem Anlegen nicht mehr änderbar |
| `event_date` | Datum? | nein | Tag der Veranstaltung, bei einer Mappe ignoriert |
| `location` | Text? | nein | Ort, bei einer Mappe ignoriert |
| `sort_mode` | [SetlistSortMode](#setlistsortmode)? | nein | Reihenfolge der Stücke einer Mappe. Weggelassen: behalten (bei neuen `manual`). Andere Setlists sind immer `manual`. Neues optionales Feld |
| `entries` | Liste von [EntryInput](#entryinput)? | nein | alle Einträge in Reihenfolge. Weggelassen oder `null`: Einträge unverändert (beim Anlegen: leer). `[]`: alle entfernen |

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
| `message` | Text oder `null` | Grund eines Fehlers, Deutsch |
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
| `messages` | Liste von Text | Gründe und Hinweise, deutsch |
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
| `message` | Text? | kurzer Hinweis zum Schritt oder der Grund eines Fehlers, deutsch |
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
| `kind_label` | Text | Deutscher Name der Art, z. B. `Notensatz` oder `Gegenstand` |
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
| `label` | Text | Deutscher Name |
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
| `label` | Text | Deutsche Beschriftung, zum Beispiel `Stimmung` |
| `max_length` | Zahl | Höchste Länge des Werts in Zeichen |
| `listed` | Wahrheitswert | Das Feld hat je Kategorie eine geschlossene Werteliste (`CategoryOut.value_options`, bei `size` `size_options`). Ein anderer Wert ist nur erlaubt, wenn die Kategorie den Schlüssel in `free_fields` nennt. Neues optionales Feld |
| `default_options` | Liste von Text | Werte, mit denen eine neue Kategorie die Liste des Felds beginnt, wenn sie ohne `value_options` angelegt wird, zum Beispiel `["Herren", "Damen", "Unisex", "Kinder"]` für `cut` (#493). Leer ohne Vorgabe. Neues optionales Feld |

### AreaOut

Ein Bereich des Inventars mit seinen Zusatzfeldern. Die Bereiche sind fest.

| Feld | Typ | Bedeutung |
|---|---|---|
| `key` | Text | `instrument`, `clothing` (bis #494 `uniform`), `office`, `technology`, `event` oder `other` |
| `label` | Text | Deutscher Name, zum Beispiel `Instrumente` |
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
| `errors` | Text[] | Gründe für `error`, deutsch |
| `warnings` | Text[] | Hinweise, die den Import nicht stoppen, deutsch |
| `changes` | Objekt | bei `update`: deutscher Feldname auf `[alt, neu]` |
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
| `messages` | Text[] | Gründe, deutsch |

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
| `messages` | Text[] | Gründe und Hinweise, deutsch |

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
| `area_label` | Text | deutscher Name des Bereichs |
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
| `status_label` | Text | deutscher Name des Stands, z. B. `Offen` |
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
| `label` | Text | deutscher Name des Feldes, zum Beispiel `Größe` |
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
| `scope` | Text | deutsche Beschreibung von Bereich und Ort |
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
| `message` | Text | deutscher Grund, zum Beispiel ausgegeben |

### CountRetireOut

| Feld | Typ | Bedeutung |
|---|---|---|
| `retired` | Liste von UUID | Einträge, deren Gegenstand ausgesondert wurde |
| `problems` | Liste von [CountRetireProblemOut](#countretireproblemout) | Einträge, die sich nicht aussondern ließen |
