# Web, API und Dateien

API, MCP-Server, Anmeldeanbieter, Verwaltung, Oberfläche, Speicher und Dateiablage.

- **Heute und Ortszeit** (`clock.py`, #307): Tageswerte nur über `clock.today()`, angezeigte Zeiten über `to_local`, Tagesende über `end_of_day`, alle in der Zeitzone aus `TZ`; nie `date.today()`, `datetime.now(UTC).date()` oder ein festes `ZoneInfo` (`tests/test_clock.py` prüft das). Gespeichert wird weiter in UTC (`utc_now`).
- Sync-SQLAlchemy mit `def`-Routen, nur die OIDC-Routen sind `async`. Modelle und Migrationen
  (`alembic/versions/NNNN_<thema>.py`) müssen übereinstimmen, `test_models_match_the_migrations` prüft das.
- **API** (`src/tutti/api/`, Module bringen ihre über `load_api_routers` mit): `ApiUser`, `ApiGroupAccess`,
  `RequireApiPermission` lesen nur das Bearer-Token, nie das Cookie (deshalb kein CSRF). `api/tokens.py` prüft
  Signatur, `iss`, `aud`, `exp`, Claims laufen durch `apply_claims` wie beim Web-Login. Fehler unter `/api/` sind
  JSON.
- **Wiederholte Anfragen** (#1061, `api/idempotency.py`): `get_api_caller` (steckt in `ApiUser`) schreibt den
  `Idempotency-Key` als erste Anweisung in die Transaktion der Anfrage, Schlüssel und Änderung werden also nur zusammen
  gespeichert. Die `IdempotencyMiddleware` legt die Antwort verschlüsselt ab, bevor der Client sie bekommt. Neue Routen
  brauchen nichts dafür, solange sie `ApiUser` oder einen Gruppenzugang der API nutzen. Die Tabelle
  `idempotency_keys` steht bewusst nicht im Export und verweist nicht auf die Gruppe (der Fremdschlüssel würde die
  Zeile der Gruppe sperren, bevor die Anfrage es tut).
- **MCP-Server** (#378, #457, `src/tutti/mcp_server/`, Doku `docs/mcp.md`): eigener Container mit `scripts/start.sh mcp` (`python -m tutti.mcp_server`, Compose-Dienst `mcp` im Profil `mcp`), ohne Migrationen und Import-Worker. Nur OAuth: Jedes Mitglied meldet sich beim Anbieter an, der Server ist eine geschützte Ressource mit eigener Audience (`MCP_OIDC_AUDIENCE` Pflicht, `MCP_OIDC_ISSUER`, `MCP_OIDC_SCOPES`, `MCP_PUBLIC_URL`). `server.py`: `mcp_settings` baut die Settings des Prozesses mit diesen Werten als `oidc_api_*` (Prüfungen von `config.py` und `auth/providers.py` gelten, Fehler `McpConfigError`, Exit 78), `OAuthMiddleware` prüft jedes Token einmal mit `get_api_user` der API (Signatur, `iss`, `aud`, `exp`, `apply_claims`, `OIDC_REQUIRED_GROUPS`, 503 bei IdP-Ausfall) und legt `McpUser` in den Scope (`USER_STATE_KEY`), 401 mit `WWW-Authenticate: Bearer … resource_metadata=` auf `/.well-known/oauth-protected-resource{pfad}` (RFC 9728, `metadata_url`). `entra_relay.py` (#1379, nur `OIDC_PROVIDER=entra`): Der Server nennt sich selbst als Anmeldeserver (RFC 8414), `/mcp/token` reicht Token-Anfragen an Entra weiter und ergänzt fehlende Scopes beim Erneuern (sonst `AADSTS90009`). Ohne Secret und Zustand, Tokens stehen nie im Log. Ist der Container weg, antwortet die App unter diesen Pfaden mit 503 (`main.py`). `gateway.py` ruft die API im Prozess über `ApiGateway` als dieses Mitglied auf (ContextVar `CURRENT_USER`, `install_overrides` überschreibt nur `get_api_user`): Mitgliedschaft, Rollen, Konto-Zustand und `set_actor` laufen durch `load_group_context` wie in der App, im Protokoll steht das Mitglied. **Overrides nur in diesem Prozess, nie in der App, die Benutzer erreicht.** Keine Gruppen oder Rechte aus der Umgebung, kein festes Token (`MCP_CLIENTS` wird mit Warnung ignoriert; Entscheidung vom 02.12.2026, #457: im Protokoll steht immer das Mitglied, ersetzt die Dienstbenutzer aus #378). Frühere Dienstbenutzer mit `SERVICE_SUBJECT_PREFIX` (`models/user.py`) bleiben als Bearbeiter alter Einträge, kommen nie in `users_without_membership` und werden in `auth/oidc.py` beim Login abgelehnt. `tools.py` nutzt die Eingabemodelle der API wieder (`list_groups` liest `/api/v1/me`), neue API-Routen unter einer Gruppe erreicht `call_api` ohne Änderung, ein eigenes Tool nur, wenn es sich lohnt. Tests in `tests/test_mcp_server.py` (Tokens von `FakeIdp` mit Audience `tutti-mcp`). **Verbinden** (#456, `mcp_setup.py`, analog zu „App einrichten“): `public_url` (`MCP_PUBLIC_URL` oder `BASE_URL` + `MCP_PATH`, dieselbe Regel für Server und App), `ASSISTANTS` (erlaubte Schlüssel für `MCP_ASSISTANTS`, `config.py` prüft sie beim Start) und `mcp_setup_context` liefern der Profilseite (`_mcp_steps.html`) alle Werte, `ServerInfo.mcp` in `GET /api/v1/server` dieselben. Ohne `MCP_OIDC_CLIENT_ID` und `MCP_GATEWAY_URL` (`mcp_enabled`) fehlt der Abschnitt und `mcp` ist `null`. Hinter einem Gateway (`MCP_GATEWAY_URL`) nennt `connect_url` dessen Adresse statt `public_url`, `member_client_id` ist leer. Die Schritte je Assistent stehen nicht in der App, sondern in der Anleitung auf der Website (`GUIDE_URL`, tutti-website `docs/apps/ki-assistent.md`).
- **Anmeldeanbieter** (`OIDC_PROVIDER`: `pocketid`, `authentik`, `authelia`, `entra`, `generic`): `auth/providers.py` hält die
  Voreinstellungen (`preset_for`) und die Startprüfungen (`check_issuer`, `check_scopes`, `check_api`, `check_api_issuer`), `config.py` ruft sie auf. `OIDC_API_ISSUER` (`Settings.api_issuer`, leer gilt `OIDC_ISSUER`; `api/tokens.py` prüft `iss` dagegen) darf nur bei Authentik abweichen und nur eine Anwendung auf demselben Host sein, weil Benutzer allein über ihre Kennung erkannt werden.
  Admin-Gruppen und Zulassung kommen aus `OIDC_GROUPS_CLAIM`, gelesen nur mit `read_groups(claims, claim)`, nie mit festem
  `"groups"`. `OIDC_REQUIRED_GROUPS` greift in `apply_claims` (`LoginNotAllowedError`, Web 403, API 401, vor dem
  Anlegen des Benutzers). Bei Entra fragt `api/tokens.py` den Userinfo-Endpunkt nie (`Settings.api_userinfo`).
  Die Kennung des Benutzers liest `apply_claims` aus `Settings.subject_claim` (Entra `oid`, sonst `sub`), nie fest aus `sub`. Admin-Gruppen bestehen
  `OIDC_REQUIRED_GROUPS` immer.
- **Verwaltung** (`admin/`): `group_routes.py` unter `/g/{slug}/admin/…`, `app_routes.py` unter `/admin/…`. Die
  Seitenleiste der Verwaltung entsteht in `group_admin_sections` (`modules/__init__.py`) aus `GROUP_ADMIN_ENTRIES`, `INSTRUMENTS_ENTRY`/`SCORES_INSTRUMENTS_ENTRY`, `LOAN_TERMS_ENTRY`, `STATS_ENTRY`, `USAGE_ENTRY` und den `admin_nav` der Module. `group_sidebar` entscheidet über `in_admin`, ob die Menüs des Tagesgeschäfts oder die Abschnitte der Verwaltung stehen (kein Menüeintrag aktiv und Seite der Verwaltung oder unter `/g/{slug}/admin`). Templates `group_base.html`, `layout/_side.html` (Makros `side_link`, `side_menu`, `side_section`); kein Band über dem Inhalt, beide Verwaltungen beginnen die Seitenleiste mit dem Weg zurück (#475: die App-Verwaltung merkt sich über `/admin?from=<slug>` die Gruppe in der Sitzung, `admin/back_link.py`, `/admin/back` führt dorthin, sonst zur Startseite); die Einrichtungsseiten des Inventars erben `admin/group_base.html`, der PDF-Import (`/admin/imports`) erbt `group_base.html` und steht im Menü Noten. Unten führt „Verwaltung“ auf die erste erlaubte Seite. Erster Punkt ist „Allgemein“
  (`/admin/general`, `/admin` leitet dorthin): Installation, Version, Quellcode und Lizenz. Die Version liefert
  `build_info.py` aus `build_info.json` (CI, nicht in Git), Templates nutzen `build_info`, `changelog_url`,
  `commit_url` und `license_url`. `release_stage` ist die Entwicklungsstufe aus `RELEASE_STAGE` in `build_info.py`
  (derzeit „Beta“, leer, sobald Tutti stabil ist), Sidebar und Modal zeigen sie neben der Version. `release.yaml`
  liest dieselbe Zeile mit `sed`, sie bleibt deshalb einzeilig in der Form `RELEASE_STAGE = "…"`. Einen Footer gibt es nicht, der Quellcode-Link (`SOURCE_URL`) steht im Modal der Sidebar.
- **Oberfläche:** Die CSP verbietet Inline-Skripte und -Styles und das Einbetten durch fremde Seiten (`frame-ancestors`), JavaScript liegt in `static/js/`, Gruppendesign
  kommt aus einer CSS-Route. Farben nur über die Tokens `--nw-*` aus `theme.py`, eigene Regeln in
  `static/css/layout.css`, jede benutzte Klasse muss existieren (`tests/test_stylesheets.py`). Meldungen nach
  Aktionen mit `flash(request, "…")` (Toasts), Formularfehler bleiben am Feld.
- **Speicher** (`filestore.py`): Gespeicherte Dateien nur über `file_store(settings)` mit Schlüsseln (`score_file_key`,
  `import_key`, `picture_key`, `receipt_key`, …), nie über Pfade unter `DATA_DIR`. Neue Dateien entstehen in `staging_path` und gehen
  fertig per `save` in den Speicher, gelesen wird mit `local_path` (Kontextmanager) oder `response` (mit `Range`).
  `STORAGE_BACKEND=s3` testet `tests/test_scaling.py` mit moto. Nur Caches der Instanz (Mappen, Stimmen mit Metadaten, Lese-Cache) liegen
  direkt unter `DATA_DIR`; `purge_local_files` (nachts mit dem Kontingentabgleich) löscht dort auch die Dateien unter
  `<group_id>/cache/*/`, die `INSTANCE_CACHE_MAX_AGE_SECONDS` (3 Tage) niemand genutzt hat, auch in Gruppen ohne neuen Bau und in
  gelöschten (`delete_prefix` erreicht die lokalen Platten nicht). Rollen des Images über `scripts/start.sh web|worker|mcp|migrate`.
- **Hochgeladene Fotos und Dokumente** (`attachment_files.py`, #1092): Inventar, Planung, Ausschuss und
  Mitgliederverwaltung prüfen sie mit denselben Funktionen. `read_upload(upload, settings)` liest höchstens
  `MAX_UPLOAD_MB` (Urkunden und Nachweise der Mitgliederverwaltung haben eigene, kleinere Grenzen), `prepare_file(content, kind)` prüft am Inhalt, dreht Fotos aufrecht, entfernt EXIF und zeichnet die
  Vorschau. Beide lehnen mit `AttachmentFileError` ab (Meldung und `field`). Tabellen zum Einlesen gehen über
  `table_import.read_upload`.
- **Dateien:** Stimmen unter `DATA_DIR/<group_id>/<score_set_id>/` (Downloadnamen entstehen beim Ausliefern), Logo
  und Schmuckschrift unter `DATA_DIR/<group_id>/`, Importe unter `DATA_DIR/<group_id>/imports/<job_id>/`,
  zusammengebaute Mappen unter `DATA_DIR/<group_id>/cache/folders/`, Stimmen mit Metadaten unter `DATA_DIR/<group_id>/cache/parts/`, forScore-Exporte unter `DATA_DIR/<group_id>/cache/forscore/`, Profilbilder unter `DATA_DIR/users/<user_id>/` (nur vom Host des IdP oder mit `GRAVATAR_FALLBACK` von `www.gravatar.com`, am Inhalt geprüft), Anhänge im Inventar unter `DATA_DIR/<group_id>/inventory/<item_id>/`, Kontoexporte unter
  `DATA_DIR/accounts/<id>/exports`. Schriften werden am Inhalt geprüft und immer als WOFF2 neu geschrieben.
  Druckdesign der Gruppe (Logo, Schmuckschrift, Hauptfarbe) in gedruckten PDFs: nur über `src/tutti/print_design.py` (`hex_to_rgb`, `logo_png`, `heading_font_ttf`, `heading_measure`, `fit_heading`, `embed_heading_font`, `HEADING_FONT`). Seit #606 liegen dort auch die Bausteine für neue Drucksachen: `load_print_design(store, group)` liest `PrintDesign` (Logo als PNG; ein SVG-Logo wird über sein Druck-PNG gedruckt (`ensure_print_logo`, `print_logo_name`, Umwandlung und Prüfung in `src/tutti/svg_logo.py`, #681), nie ungeprüft an MuPDF übergeben (eingebettete Rasterbilder `data:` werden für den Druck weggelassen, Elemente, `<use>` und verschachtelte Verweise sind begrenzt; scheitert die Umwandlung, merkt die Marker-Datei `<Logo>.print.failed` das, mit `PRINT_CHECK_VERSION` als Inhalt; ein Marker einer älteren Prüfung zählt nicht); Hauptfarbe; Schmuckschrift) einmal je Zeichnung, `SheetFonts` bettet Inter und Schmuckschrift je Seite ein und schreibt Zeilen in der Schmuckschrift (sonst fette Inter), `draw_letterhead(page, fonts, box, group_name=…, title=…, design=…, layout=…)` zeichnet den Briefkopf in einen beliebigen Ausschnitt einer Seite (ganze Breite A4/A3, eine A5-Hälfte, eine Karte), `HeadLayout` setzt die Maße, `HeadLayout.scaled` verkleinert oder vergrößert sie. Das Inhaltsverzeichnis der Setlists (`modules/noten/setlists/toc.py`), die Scheine (`loans/slip_render.draw_head`) und der Schichtplan (`modules/organisation/shift_pdf.py`) nutzen es; Infozettel (#607), Kuchenzettel (#608) und weitere PDFs mit Druckdesign nehmen es von dort.

## Druckansichten

Jede HTML-Druckansicht (Setlist, Schichtplan, Mitbringliste, Checkliste, Vorschau des Druckkopfs) erbt von `src/tutti/templates/print/base.html` (#681). Die Basis liefert Seitenrahmen ohne App-Layout, Schriften, `print.css`, das Design der Gruppe (`design_url`), die Symbolleiste mit „Zurück“ (`back_url`, ohne Wert entfällt der Link) und „Drucken“ sowie `print.js`; der `<body>` trägt `data-print-base`. Blöcke: `title`, `head_extra`, `toolbar` (ganz überschreibbar, leer bei Vorschauen), `toolbar_before` und `toolbar_after` (Schaltflächen vor und nach „Drucken“), `content`, `scripts`. Den Kopf zeichnet das Macro `sheet_head(group, logo_url, title, kicker=…, variant=…)` aus `print/_sheet_head.html`: Logo oben rechts (ohne Logo weder Bild noch Lücke), darüber die Zeile (Standard Gruppenname), der Titel und mit `{% call %}` die Zeile darunter. Die Route übergibt `group`, `design_url`, `logo_url` und `back_url`. Ein neues druckbares Dokument erbt von der Basis und baut kein eigenes Layout; `tests/test_print_base.py` schlägt an, wenn eine Vorlage `print.css` ohne die Basis lädt. Die PDFs (`draw_letterhead`) sind davon unberührt. Seiten, die nur Einstellungen zum Drucken zeigen (Infozettel drucken, Druckvorlagen), sind normale Seiten der App.

## Buttons auf dem Handy

Unter 576 px gehen Buttons einheitlich über die volle Breite des Inhalts (#644, #675). Ab 576 px ändert sich nichts. Die Regel
steht zentral in `static/css/layout.css` (Kommentar „Button rows on a phone“), Seiten brauchen keine eigene Klasse.

- **Aktionsbuttons einer Seite stehen immer in `.nw-actions`**: Seitenende, Formularende, Kopf. Ein einzelner
  `class="btn …"` direkt im Formular oder Container bleibt auf dem Handy so breit wie sein Text.
- **Ein Button:** volle Breite. **Ab zwei Buttons:** Raster aus zwei gleich breiten Spalten. Bei ungerader Zahl nimmt der
  erste Button eine ganze Zeile, die letzte Zeile ist ein Paar. Der Haupt-Button (`btn-primary`) steht deshalb im
  Template zuletzt und erscheint rechts. Formulare und Dropdowns in der Reihe strecken mit.
- **Seitenkopf (`.nw-page-head`):** Titelblock und Aktionen stehen untereinander, die Aktionen gehen über die volle
  Breite. Ein einzelner Button direkt im Kopf wird ebenso gestreckt.
- **Ausnahmen:** reine Icon-Buttons (Klasse `nw-icon-btn` oder ein `aria-label` am Button; ein Button mit sichtbarem Text hat keins; die Regel kommt ohne verschachteltes `:has()` aus, das Browser still verwerfen), Reihen
  in `.nw-member`, `.nw-section-head > .nw-actions`, `.nw-shift-setup-row > .nw-actions` und Tabellenzellen. Soll ein
  Button neben einem Link oder Badge in einer Zeile stehen, bekommt die Reihe `nw-actions-flat`.
- Gezählt wird nur, was sichtbar ist: `noscript`, versteckte Inputs und `template` zählen nicht mit.
- **Eckenradius:** Alle Buttons und Felder runden gleich (`--nw-radius`, 8 px), auch `btn-sm`, `btn-lg` und kleine
  Felder. Dafür setzt `layout.css` Bootstraps `--bs-border-radius-sm` und `-lg` auf denselben Wert. Eigene Buttons
  nutzen `var(--nw-radius)` statt eines festen Werts; rund (`50%`) bleiben nur kreisförmige Icon-Buttons.

## Fehler am Feld

Ein abgelehntes Feld ist überall gleich gekennzeichnet (#1264): `is-invalid` und `aria-invalid="true"` am Feld, die
Meldung direkt darunter, `aria-describedby` nennt sie nach dem Hilfetext des Felds. Das schreiben nur die Makros in
`templates/_field_error.html`, `tests/test_field_errors.py` sucht in allen Templates nach Kennzeichnungen von Hand.

```jinja
{% from "_field_error.html" import field_attrs, field_error, refusals %}
{{ refusals(errors) }}                                                {# oben auf der Seite #}
<input {{ field_attrs(errors, "name", help="name-hint") }} id="name" name="name">
{{ field_error(errors, "name") }}
```

- **`errors`** sind Meldungen nach dem Namen des Felds im Formular. Die Route macht sie mit `errors_at(error, names)`
  (`tutti.forms`) aus dem Fehler des Dienstes. `names` übersetzt, was im Formular anders heißt
  (`{"person_id": "person"}`). Ohne Feld steht die Meldung unter `form`. Wiederholte Felder einer Liste heißen
  `name#<Nummer ab 0>`.
- **Oben steht jede Meldung,** auch die mit Feld. So geht keine verloren, wenn das Formular das Feld nicht (oder nur
  versteckt) hat. `static/js/modal-retry.js` nimmt oben weg, was man an einem gekennzeichneten Feld liest, klappt ein
  geschlossenes `<details>` darüber auf und setzt den Fokus auf das erste fehlerhafte Feld. Ohne ein solches Feld (etwa
  ein vorbelegtes Mitglied in versteckten Feldern) bleibt die Meldung oben und bekommt den Fokus. Dasselbe
  gilt für einen Teil, den htmx tauscht. Ohne JavaScript steht die Meldung an beiden Stellen.
- **Die Eingabe bleibt stehen.** Zeigt die Route das Formular wieder, gibt sie ihm mit, was abgeschickt wurde. Sonst
  steht der gespeicherte, gültige Wert im gekennzeichneten Feld. Ausnahmen: Dateien und der Name, den man zum Löschen
  oder Zurücksetzen bestätigt.
  Kam eine Datei mit, die nicht selbst abgelehnt wurde, sagt `file_again(choose_again)` unter `refusals`, dass sie noch
  einmal gewählt werden muss (#1324). Sonst speichert der zweite Versuch still ohne sie.
  Ein solches Formular trägt `data-nw-no-retry`: Der Browser merkt sich davon nichts, der Server hat die Werte ja.
  `tests/test_field_errors.py` prüft das.
- **Redirect mit rotem Toast** (`flash(..., "danger", field="<name>")`) oder eine Fehlerseite 400, 409 oder 422
  (`FieldError`) wirken bei allen anderen Formularen auf einer eigenen Seite wie im Modal (unten, „Fehler“): Hat die Seite
  das Feld, stehen die Eingaben wieder im Formular und die Meldung am Feld, sonst bleibt der Toast. Auch was schon FastAPI
  ablehnt (Pflichtfeld leer, Text länger als `max_length`), nennt sein Feld (`refused_input` in `tutti.errors`).
- **Was der Browser sich dafür merkt.** Beim Absenden eines solchen Formulars stehen seine Werte in `sessionStorage`, nur
  in diesem Tab. Nie dabei sind Passwörter, Tokens und Dateien, nur
  die Namen der Felder, in denen eine Datei gewählt war. Daran steht nach der Ablehnung derselbe Hinweis, auch im Modal.
  Ein Formular, dessen Route jede Datei einzeln speichert (Belegeingang), trägt `data-nw-files-kept` und bekommt ihn
  nicht. Enthält das Formular eine IBAN, BIC oder einen
  Kontoinhaber, merkt er sich gar keinen Wert, nur die Meldung kommt noch ans Feld. Formulare mit mehr als 500
  Feldern und Formulare auf einer Seite, die selbst die Antwort auf ein POST ist (`data-nw-posted` am `<body>`), werden
  gar nicht gemerkt: Deren Adresse führt per GET nicht sicher zurück. Der nächste Seitenaufruf von Tutti im selben Tab
  löscht den Eintrag, auch bei Erfolg. Führt das Absenden zur Anmeldung, bleibt er bis zur Rückkehr liegen, danach ist er
  weg, und älter als zwei Minuten wird er nicht mehr benutzt. Mit dem Tab verschwindet er in jedem Fall.
- **Formulare in Modals** brauchen die Makros nicht, dort kennzeichnet `modal-retry.js` das Feld. Es genügt, dass die
  Route das Feld nennt, wie es im Formular heißt.
- **Tests:** `refused_fields(page)` aus `tests/markup.py` liest die gekennzeichneten Felder einer Seite mit ihrer
  Meldung und prüft dabei, dass `aria-describedby` auf vorhandene Elemente zeigt.

## Formulare als Modal

Formulare, die auf einer Seite eine Aktion öffnen (Hinzufügen, Hochladen, Bearbeiten), sind Bootstrap-Modals und keine
aufklappenden `<details>` (Entscheidung vom 11.12.2026, #760). So behalten die Knöpfe ihre Position, und es ist immer nur
ein Formular offen. Vorbild ist `#retire-modal` in `inventory/detail.html`, ein Beispiel mit mehreren Formularen ist
`scores/_parts.html`. Die Organisation ist umgestellt (#764, Abschnitt am Ende).
Im Inventar sind sie umgestellt (#763): ein Dialog je Anhang (`attachment-<id>`, Titelbild, Beleg und Löschen als
eigene Formulare daneben, per `form=`-Attribut ausgelöst) und ein gemeinsamer Dialog je Inventur (`inventory-count.js`,
Gegenstand und Werte aus den `data-*` des Knopfs, `return_to` für das Wiederöffnen nach einer Ablehnung).

- **Auslöser:** ein `<button type="button" data-bs-toggle="modal" data-bs-target="#id">` in einer `.nw-actions`-Reihe
  (auf dem Handy volle Breite). Ist der Auslöser ein reiner Icon-Button (etwa der Stift je Datei), behält er sein
  `aria-label`.
- **Aufbau:** `.modal.fade` mit `tabindex="-1"`, `aria-labelledby` und `aria-hidden="true"`, darin `.modal-dialog`
  und das `<form class="modal-content" method="post">` mit `modal-header` (`h2.modal-title.fs-5` und `btn-close`),
  `modal-body` und `modal-footer` („Abbrechen“ und der Haupt-Button zuletzt). Größere Formulare bekommen
  `modal-dialog-scrollable modal-fullscreen-sm-down`. Das Modal steht außerhalb von Listen und `<details>`, sonst
  bleibt es versteckt. Pro Datensatz ein Modal mit eindeutiger ID (`edit-file-<id>`).
- **Fokus:** das erste Feld trägt `autofocus`, `static/js/confirm.js` setzt den Fokus beim Öffnen (`shown.bs.modal`).
- **Ohne JavaScript** tun die Auslöser nichts, wie bei den übrigen Modals und Menüs der App (Bootstrap-JS ist
  Voraussetzung der Oberfläche).
- **Fehler (#790).** Lehnt der Server einen Eintrag ab, öffnet `static/js/modal-retry.js` das Modal wieder mit den
  eingegebenen Werten. Die Route muss dafür nichts Besonderes tun, es genügt der gewohnte Weg:
  - Redirect mit rotem Toast (`flash(request, msg, "danger")`, in den Modulen etwa `refuse(...)`): die Meldung
    steht danach im Modal. Nur Toasts mit `data-nw-refused` zählen, das setzt `flash` für jede `danger`-Meldung
    selbst. Eine `danger`-Meldung, die keine abgelehnte Eingabe meldet (Export gescheitert, Test-Mail nicht
    zugestellt), bekommt `refused=False` und öffnet nichts. Ablehnungen eines Service gehen über `flash_refusal`
    (in den Modulen `refuse(...)`, `page_change(...)`): Zeigte das Modal einen älteren Stand (`version_conflict`,
    #1304, #1307), bleibt es zu. Die Seite zeigt den neuen, das wieder geöffnete Modal schickte nur die alte `version`
    noch einmal. Hat jemand darin einen Text getippt (`keep_text=True`), öffnet es sich trotzdem, und die Meldung
    sagt, wie er in den neuen Stand kommt. Fehlt das Modal auf der Seite, bleibt der Toast stehen. Nennt der Fehler sein Feld (`flash(..., field="<name>")`, `CommitteeError.field`), steht sie
    mit `is-invalid` und `invalid-feedback` am Feld und das Feld bekommt den Fokus, sonst als Alert oben im Modal.
  - Fehlerseite 400, 409 oder 422 (`HTTPException`, `FieldError(status, text, feld)` aus `tutti.errors`, ungültige
    Formularwerte): die Seite führt sofort zur Seite des Formulars zurück, dort öffnet sich das Modal mit der Meldung.
  - Hat inzwischen jemand anders gespeichert (`flash(..., field="version")`, #1300): Die Eingaben kommen zurück, auch die
    alte `version`, ein zweites Speichern scheitert also wieder. Trägt das Formular `data-nw-renew-version`, behält
    `version` den Stand der neuen Seite, und ein zweites Speichern ersetzt den anderen Stand. Das Attribut gehört nur an
    Dialoge, deren Meldung das sagt. Nach jeder anderen Ablehnung kommt immer die alte `version` zurück.
  - Ganze Seiten mit `version` (#1307) kommen mit allen Eingaben und einem Link zum gespeicherten Stand zurück. In der
    Organisation nehmen sie nur nach „inzwischen geändert“ die neue Version an, und die Meldung sagt, dass ein zweites
    Speichern den gespeicherten Stand ersetzt (`seen_form.outdated`). In der Buchhaltung bleiben sie bei der alten,
    die Eingaben überträgt man in den gespeicherten Stand (`buchhaltung/_outdated.html`).
  - Lädt das Modal sein Formular erst per htmx nach (Fassung einer Satzung, #1314), ist es nach dem Redirect leer, und
    `modal-retry.js` hat nichts zu füllen. Die Route zeigt die Seite dann selbst mit Grund und Eingaben, auch ohne
    JavaScript (`bylaw_routes.refuse_typed`): 422 mit ausgefülltem Formular, wenn sich der Fehler darin beheben lässt, 409
    mit Feldern nur zum Kopieren, wenn inzwischen jemand gespeichert hat oder die Fassung kein Entwurf mehr ist.
  - Eine so beantwortete Seite steht unter der Adresse des Formulars, die oft nur POST annimmt (#1318). Kleine Formulare
    im Rahmen der Seite (Farbmodus, Sprache, Akzentfarbe, Einrichtungshinweis) nehmen für `next` deshalb immer
    `return_page(request)` (`tutti/return_page.py`) und nie `request.url.path`: nach einem GET die Seite selbst, sonst
    die Seite davor (`Referer`, nur die eigene Herkunft), ohne sie die nächste Seite oberhalb der Adresse.
  - Erfolg (kein roter Toast): nichts wird wiederhergestellt.

  Warum im Browser und nicht in der Session: Die Session ist ein signiertes Cookie von rund 4 KB, eine
  Beschreibung passt oft nicht hinein, Passwörter und Dateien dürften nie auf dem Weg liegen, und jede Route müsste
  die Werte selbst ablegen. Stattdessen merkt sich das Skript beim Absenden die Werte des Formulars (Text, Auswahl,
  Häkchen, Mehrfachauswahl) mit Modal-Id und Seite in `sessionStorage` (nur dieser Tab). Passwort-, Datei- und
  Token-Felder (Name enthält `passw`, `secret`, `token`, `csrf` oder endet auf `pin`) fehlen immer. IBAN und
  Kontoinhaber bleiben in einem Modal dabei: Ein leeres IBAN-Feld heißt dort „wie gespeichert“, ohne die Eingabe ginge
  die neue IBAN beim zweiten Speichern still verloren. Der nächste Seitenaufruf nimmt den Eintrag in jedem Fall
  heraus, er wird also höchstens einmal benutzt und nach zwei Minuten ignoriert. Das Modal muss auf der Seite stehen,
  zu der die Route zurückführt (gleicher Pfad und Query), sonst bleibt es zu; kam die Meldung von einer Fehlerseite,
  zeigt das Skript sie dann als Toast. Rücksprungziel, Aktion des Formulars und `formaction` des Knopfs müssen zur
  eigenen Herkunft gehören (`new URL(…).origin`). Ein Eintrag, den kein Seitenaufruf abholt (Download), verfällt nach
  zwei Minuten. Die Werte gehen nur in Felder des
  Formulars im Modal, Fehlertexte setzt das Skript als Text ein.
  - Ein Dialog, den ein Skript je Zeile füllt (Thema, Aufgabe), bekommt Aktion und Titel mitgespeichert, dazu die
    `data-*` des Knopfs, der ihn geöffnet hat. Was `show.bs.modal` sonst aus dem Auslöser einstellt (Modus,
    Schreibschutz, Auswahl der Kandidaten), stellt ein Modul über das Ereignis `nw:modal-restored` her
    (`event.detail.trigger`), ohne die wiederhergestellten Werte zu überschreiben (Vorbild `committee-work.js`).
  - `data-nw-no-retry` am Formular schaltet es ab. Das Skript schickt keine Ereignisse `input`/`change` beim
    Füllen, damit abhängige Felder die Eingabe nicht wieder ändern. Was beim Wiederöffnen zusätzlich in das Modal
    kam (Meldungen, `is-invalid`, `aria-invalid`, der Eintrag in `aria-describedby`), nimmt es beim Schließen
    wieder heraus.
  - Die Formulare im Inventar (#763) und in der Organisation (#764) haben es seit ihrer Umstellung auf Modals.
- **Doppelt gesendet (#1101).** `static/js/confirm.js` sperrt jedes abgeschickte POST-Formular, bis die nächste Seite
  da ist, der Knopf trägt so lange `aria-busy="true"`. Ein Formular, dessen Antwort eine Datei ist, lässt die Seite
  stehen und bekommt deshalb `data-nw-download`.
- **Fehler von htmx (#1101).** Antwortet der Server mit einem Fehler oder fehlt die Verbindung, zeigt
  `static/js/toasts.js` einen roten Toast und setzt eine geänderte Auswahl zurück. Wer die Meldung selbst zeigt, trägt
  `data-nw-own-error`. Eigene Skripte melden Fehler mit `window.nwShowError(text)`.
- **Prüft eine Route ein Feld und rendert die Seite selbst neu,** muss sie das Modal dafür selbst öffnen.
- **Organisation (#764).** `static/js/organisation-modals.js` füllt die Modals, die eine Seite für viele Zeilen teilt, aus
  den `data-*` des Knopfs (Auslöser und `nw:modal-restored`, damit #790 nur Titel, Routen und Teile setzt, nicht die
  eingegebenen Werte):
  - Aufgabenzeilen (`_task_row.html`): ein Modal `#task-modal` je Seite (`_task_modal.html`) mit Status, Notiz und
    Reihenfolge in einem Formular, die Knöpfe senden per `formaction` an die Route ihres Teils; nicht erlaubte Teile sind
    versteckt und deaktiviert. Die Notizen selbst bleiben eine aufklappende Liste, sie sind kein Formular.
  - Arbeitspakete (`project.html`): Menü „Weitere Aktionen“ mit den Links (Bearbeiten, Aufgabe, Checkliste, die Seiten
    sind eigene Formulare) und Verschieben, Löschen im Bestätigungs-Modal `#package-delete-modal`.
  - Dokumente, Fotos und Kontakte eines Projekts (`_project_records.html`): `#document-modal`, `#contact-link-modal`
    und je ein Bestätigungs-Modal zum Löschen bzw. Entfernen (ohne Wiederherstellung, `data-nw-no-retry`).
  - Schichtplan (`shifts.html`, `_shift_cell.html`): „Einteilen“ lädt per htmx `_shift_assign.html` in `#shift-assign-modal`.
    Jedes Formular darin antwortet mit dem Formular und der Zelle des Plans als Out-of-Band-Tausch, die Tabelle springt
    nicht. Ohne JavaScript führt der Link zur Seite `shift_assign.html` mit denselben Formularen. Die Formulare im Modal
    tragen `data-nw-no-retry`, Fehler stehen als Hinweis im Formular.
  - Bleiben aufklappend, weil Liste statt Formular: „N zusammengeführte Einträge“ mit einem „Trennen“-Knopf je Eintrag
    (`_feedback_row.html`) und die Notizen eines Projekts (`_project_records.html`, nur ein Link „Bearbeiten“).

## Zwischenspeicher für Oberfläche und Dateien

`src/tutti/static_assets.py` (#679). `url_for('static', path=…)` hängt in jedem Template automatisch `?v=<Hash>` an (kurzer SHA-256 des Inhalts, je Pfad gemerkt und bei geänderter Datei neu berechnet), Templates bauen keine `/static/`-Adressen von Hand (`tests/test_static_cache.py`). `VersionedStaticFiles` antwortet mit passendem Hash `public, max-age=31536000, immutable`, sonst `no-cache`, auch bei `304`. `HtmlCacheMiddleware` setzt auf HTML-Antworten ohne eigenes `Cache-Control` `no-cache`. Erzeugte Antworten in `ui.py` (`/theme`, `/manifest`) haben keine Version in der Adresse und nutzen deshalb `no-cache` mit `ETag` statt `max-age`. Schriften in `fonts.css` und die Bootstrap Icons werden nicht umgeschrieben und bei jeder Nutzung per `304` geprüft. Hinweise für Proxy und CDN stehen in [betrieb.md](../betrieb.md).

## API-Parität der Web-Aktionen

Entscheidung vom 16.12.2026 („Weg C“, Meilenstein „API-Parität“, #917): Was die Oberfläche ändern kann, kann auch die
API. Die Oberfläche bleibt serverseitig gerendert (Jinja, htmx) und ruft die API nicht selbst auf. Beide rufen dieselbe
Funktion im Fachmodul.

- **Regel:** Eine neue schreibende Web-Aktion (`POST` der Oberfläche) kommt nur zusammen mit ihrer API-Route in
  denselben PR. Abfragen und Regeln stehen im Fachmodul, die Web-Route liest das Formular, ruft die Funktion und rendert.
  Fehlt die Funktion, wird sie aus der Web-Route dorthin verschoben.
- **Test:** `tests/test_web_api_parity.py` liest alle `POST`-Routen der Oberfläche (auch aus eingebundenen Routern) und
  verlangt für jede genau einen Eintrag:
  - `COVERED`: Web-Route → API-Methode und -Pfad (der Test prüft, dass die API-Route existiert). Die API ändert ein
    Objekt oft ganz (`PATCH`, `PUT` mit der ganzen Gliederung), wo die Oberfläche eine Route je Feld, Schritt oder
    Eintrag hat. Dann zeigen mehrere Web-Routen auf dieselbe API-Route.
  - `EXCEPTIONS` mit Grund: Sitzung und Anmeldung, Werkszustand, Testmail, Zwischenschritte eines Assistenten, den die
    API in einem Aufruf erledigt (Vorschau, Prüfung der Zuordnung), Druckblätter von Daten, die die API als JSON
    gibt, und die Bestätigung des Zugangslinks nach der Anmeldung (#960).
  - `KNOWN_GAPS`: echte Lücke, nach Bereich gruppiert mit dem Issue, das sie schließt. Die Tabelle schrumpft nur
    (`MAX_KNOWN_GAPS`), ein veralteter Eintrag lässt den Test scheitern, neue Routen kommen nie hierher.
- **Inventur vom 18.12.2026:** Von 405 Web-Aktionen haben 392 eine API-Route, 13 sind Ausnahmen, keine ist eine
  Lücke. Der Vergleich der Pfade überzählt stark, weil die API anders benennt und Objekte ganz ändert. Die
  Zuordnung entstand deshalb aus den aufgerufenen Funktionen der Fachmodule und den Eingabemodellen der API.
- **Fachlogik im Fachmodul (#929):** Regeln und Änderungen stehen im Fachmodul, die Web-Route liest das Formular, ruft die
  Funktion, übersetzt deren Fehler in die Antwort und rendert. Stand 19.12.2026: Notensatz löschen
  (`catalog/service.remove_score_set`, Sperre durch Setlisten und Ausleihe) und Datei hochladen
  (`scores/service.add_score_file`, Speicherplatz, PDF-Prüfung, Dublette) liegen im Fachmodul statt doppelt in Web und
  API; ebenso die Suche nach dem Tagesordnungspunkt für „Aufgabe daraus“ (`ausschuss/tasks.appointments_item_id`), der
  Eintrag auf der Teilnehmerliste (`ausschuss/meetings.find_attendance`), die Prüfung einer Ausleihe aus der Adresse
  (`loans/service.open_loan_by_id`) und das Laden einer Mitgliedschaft der Gruppe (`groups/membership.membership_of_group`).
  Notensätze, Dateien, Kommentare und Setlists schreiben Web und API über `catalog/saving.py`, `scores/files.py`,
  `catalog/comments.py` und `setlists/saving.py` (#1092): Der Dienst prüft in fester Reihenfolge, setzt die Felder und
  flusht, die Route committet (nur `scores/files.py` committet selbst, weil danach der Status berechnet wird).
  Geblieben sind `select(`-Abfragen, die nur Daten für die Anzeige zusammenstellen (Listen, Auswahlfelder, Namen zu
  Ids); eine Abfrage mit Regel gehört ins Fachmodul.
- **Lesende Seiten (#928):** `tests/test_web_api_parity_get.py` ordnet jede `GET`-Route der Oberfläche ebenso ein.
  - `COVERED`: Seite → API-`GET`, der dieselben Daten liefert (eine Liste und ihr Fragment, eine Seite und ihr
    Download teilen sich eine API-Route).
  - `EXCEPTIONS` mit Grund (`REASONS` im Test): Formulare und Bestätigungsseiten, htmx-Fragmente eines Formulars,
    Navigation, Dateien des Designs (Stylesheet, Logo, Avatar, Manifest), Anmeldung, Betrieb (`/health`, `/metrics`),
    Kalender-Feed, öffentliche Setlist-Ansicht, Druckansichten und Exportdateien von Daten, die die API als JSON gibt.
  - `KNOWN_GAPS`: Seite mit Daten, die die API nicht liefert, je Bereich mit Issue (#969 Startseiten und Kalender,
    #970 Verwaltung der Instanz, #971 Einladung und Protokoll der Mitgliederversammlung). Die Tabelle schrumpft nur.
  - Inventur vom 19.12.2026: Von 314 Web-Seiten haben 189 eine API-Route, 111 sind Ausnahmen, 14 sind Lücken. Keine
    Felder nur für die Darstellung (Farben, Texte der Oberfläche) und kein HTML in der API.
