# Web, API und Dateien

API, MCP-Server, Anmeldeanbieter, Verwaltung, Oberfläche, Speicher und Dateiablage.

- **Heute und Ortszeit** (`clock.py`, #307): Tageswerte nur über `clock.today()`, angezeigte Zeiten über `to_local`, Tagesende über `end_of_day`, alle in der Zeitzone aus `TZ`; nie `date.today()`, `datetime.now(UTC).date()` oder ein festes `ZoneInfo` (`tests/test_clock.py` prüft das). Gespeichert wird weiter in UTC (`utc_now`).
- Sync-SQLAlchemy mit `def`-Routen, nur die OIDC-Routen sind `async`. Modelle und Migrationen
  (`alembic/versions/NNNN_<thema>.py`) müssen übereinstimmen, `test_models_match_the_migrations` prüft das.
- **API** (`src/tutti/api/`, Module bringen ihre über `load_api_routers` mit): `ApiUser`, `ApiGroupAccess`,
  `RequireApiPermission` lesen nur das Bearer-Token, nie das Cookie (deshalb kein CSRF). `api/tokens.py` prüft
  Signatur, `iss`, `aud`, `exp`, Claims laufen durch `apply_claims` wie beim Web-Login. Fehler unter `/api/` sind
  JSON.
- **MCP-Server** (#378, #457, `src/tutti/mcp_server/`, Doku `docs/mcp.md`): eigener Container mit `scripts/start.sh mcp` (`python -m tutti.mcp_server`, Compose-Dienst `mcp` im Profil `mcp`), ohne Migrationen und Import-Worker. Nur OAuth: Jedes Mitglied meldet sich beim Anbieter an, der Server ist eine geschützte Ressource mit eigener Audience (`MCP_OIDC_AUDIENCE` Pflicht, `MCP_OIDC_ISSUER`, `MCP_OIDC_SCOPES`, `MCP_PUBLIC_URL`). `server.py`: `mcp_settings` baut die Settings des Prozesses mit diesen Werten als `oidc_api_*` (Prüfungen von `config.py` und `auth/providers.py` gelten, Fehler `McpConfigError`, Exit 78), `OAuthMiddleware` prüft jedes Token einmal mit `get_api_user` der API (Signatur, `iss`, `aud`, `exp`, `apply_claims`, `OIDC_REQUIRED_GROUPS`, 503 bei IdP-Ausfall) und legt `McpUser` in den Scope (`USER_STATE_KEY`), 401 mit `WWW-Authenticate: Bearer … resource_metadata=` auf `/.well-known/oauth-protected-resource{pfad}` (RFC 9728, `metadata_url`). `gateway.py` ruft die API im Prozess über `ApiGateway` als dieses Mitglied auf (ContextVar `CURRENT_USER`, `install_overrides` überschreibt nur `get_api_user`): Mitgliedschaft, Rollen, Konto-Zustand und `set_actor` laufen durch `load_group_context` wie in der App, im Protokoll steht das Mitglied. **Overrides nur in diesem Prozess, nie in der App, die Benutzer erreicht.** Keine Gruppen oder Rechte aus der Umgebung, kein festes Token (`MCP_CLIENTS` wird mit Warnung ignoriert; Entscheidung vom 02.12.2026, #457: im Protokoll steht immer das Mitglied, ersetzt die Dienstbenutzer aus #378). Frühere Dienstbenutzer mit `SERVICE_SUBJECT_PREFIX` (`models/user.py`) bleiben als Bearbeiter alter Einträge, kommen nie in `users_without_membership` und werden in `auth/oidc.py` beim Login abgelehnt. `tools.py` nutzt die Eingabemodelle der API wieder (`list_groups` liest `/api/v1/me`), neue API-Routen unter einer Gruppe erreicht `call_api` ohne Änderung, ein eigenes Tool nur, wenn es sich lohnt. Tests in `tests/test_mcp_server.py` (Tokens von `FakeIdp` mit Audience `tutti-mcp`). **Verbinden** (#456, `mcp_setup.py`, analog zu „App einrichten“): `public_url` (`MCP_PUBLIC_URL` oder `BASE_URL` + `MCP_PATH`, dieselbe Regel für Server und App), `ASSISTANTS` (erlaubte Schlüssel für `MCP_ASSISTANTS`, `config.py` prüft sie beim Start) und `mcp_setup_context` liefern der Profilseite (`_mcp_steps.html`) alle Werte, `ServerInfo.mcp` in `GET /api/v1/server` dieselben. Ohne `MCP_OIDC_CLIENT_ID` und `MCP_GATEWAY_URL` (`mcp_enabled`) fehlt der Abschnitt und `mcp` ist `null`. Hinter einem Gateway (`MCP_GATEWAY_URL`) nennt `connect_url` dessen Adresse statt `public_url`, `member_client_id` ist leer. Die Schritte je Assistent stehen nicht in der App, sondern in der Anleitung auf der Website (`GUIDE_URL`, tutti-website `docs/apps/ki-assistent.md`).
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
  (derzeit „Alpha“, leer, sobald Tutti stabil ist), Sidebar und Modal zeigen sie neben der Version. `release.yaml`
  liest dieselbe Zeile mit `sed`, sie bleibt deshalb einzeilig in der Form `RELEASE_STAGE = "…"`. Einen Footer gibt es nicht, der Quellcode-Link (`SOURCE_URL`) steht im Modal der Sidebar.
- **Oberfläche:** Die CSP verbietet Inline-Skripte und -Styles, JavaScript liegt in `static/js/`, Gruppendesign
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
- **Dateien:** Stimmen unter `DATA_DIR/<group_id>/<score_set_id>/` (Downloadnamen entstehen beim Ausliefern), Logo
  und Schmuckschrift unter `DATA_DIR/<group_id>/`, Importe unter `DATA_DIR/<group_id>/imports/<job_id>/`,
  zusammengebaute Mappen unter `DATA_DIR/<group_id>/cache/folders/`, Stimmen mit Metadaten unter `DATA_DIR/<group_id>/cache/parts/`, forScore-Exporte unter `DATA_DIR/<group_id>/cache/forscore/`, Profilbilder unter `DATA_DIR/users/<user_id>/` (nur vom Host des IdP oder mit `GRAVATAR_FALLBACK` von `www.gravatar.com`, am Inhalt geprüft), Anhänge im Inventar unter `DATA_DIR/<group_id>/inventory/<item_id>/`, Kontoexporte unter
  `DATA_DIR/accounts/<id>/exports`. Schriften werden am Inhalt geprüft und immer als WOFF2 neu geschrieben.
  Druckdesign der Gruppe (Logo, Schmuckschrift, Hauptfarbe) in gedruckten PDFs: nur über `src/tutti/print_design.py` (`hex_to_rgb`, `logo_png`, `heading_font_ttf`, `heading_measure`, `fit_heading`, `embed_heading_font`, `HEADING_FONT`). Seit #606 liegen dort auch die Bausteine für neue Drucksachen: `load_print_design(store, group)` liest `PrintDesign` (Logo als PNG; ein SVG-Logo wird über sein Druck-PNG gedruckt (`ensure_print_logo`, `print_logo_name`, Umwandlung und Prüfung in `src/tutti/svg_logo.py`, #681), nie ungeprüft an MuPDF übergeben (eingebettete Rasterbilder `data:` werden für den Druck weggelassen, Elemente, `<use>` und verschachtelte Verweise sind begrenzt; scheitert die Umwandlung, merkt die Marker-Datei `<Logo>.print.failed` das); Hauptfarbe; Schmuckschrift) einmal je Zeichnung, `SheetFonts` bettet Inter und Schmuckschrift je Seite ein und schreibt Zeilen in der Schmuckschrift (sonst fette Inter), `draw_letterhead(page, fonts, box, group_name=…, title=…, design=…, layout=…)` zeichnet den Briefkopf in einen beliebigen Ausschnitt einer Seite (ganze Breite A4/A3, eine A5-Hälfte, eine Karte), `HeadLayout` setzt die Maße, `HeadLayout.scaled` verkleinert oder vergrößert sie. Das Inhaltsverzeichnis der Setlists (`modules/noten/setlists/toc.py`), die Scheine (`loans/slip_render.draw_head`) und der Schichtplan (`modules/organisation/shift_pdf.py`) nutzen es; Infozettel (#607), Kuchenzettel (#608) und weitere PDFs mit Druckdesign nehmen es von dort.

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

## Formulare als Modal

Formulare, die auf einer Seite eine Aktion öffnen (Hinzufügen, Hochladen, Bearbeiten), sind Bootstrap-Modals und keine
aufklappenden `<details>` (Entscheidung vom 11.12.2026, #760). So behalten die Knöpfe ihre Position, und es ist immer nur
ein Formular offen. Vorbild ist `#retire-modal` in `inventory/detail.html`, ein Beispiel mit mehreren Formularen ist
`scores/_parts.html`. Ältere aufklappende Formulare im Inventar und in der Organisation werden umgestellt (#763, #764),
bis dahin sind sie kein Vorbild.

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
- **Fehler** zeigen die Routen wie bisher als Toast nach dem Redirect oder als Fehlerseite, das Modal wird nicht
  erneut geöffnet. Prüft eine Route ein Feld und rendert die Seite selbst neu, muss sie das Modal dafür öffnen.

## Zwischenspeicher für Oberfläche und Dateien

`src/tutti/static_assets.py` (#679). `url_for('static', path=…)` hängt in jedem Template automatisch `?v=<Hash>` an (kurzer SHA-256 des Inhalts, je Pfad gemerkt und bei geänderter Datei neu berechnet), Templates bauen keine `/static/`-Adressen von Hand (`tests/test_static_cache.py`). `VersionedStaticFiles` antwortet mit passendem Hash `public, max-age=31536000, immutable`, sonst `no-cache`, auch bei `304`. `HtmlCacheMiddleware` setzt auf HTML-Antworten ohne eigenes `Cache-Control` `no-cache`. Erzeugte Antworten in `ui.py` (`/theme`, `/manifest`) haben keine Version in der Adresse und nutzen deshalb `no-cache` mit `ETag` statt `max-age`. Schriften in `fonts.css` und die Bootstrap Icons werden nicht umgeschrieben und bei jeder Nutzung per `304` geprüft. Hinweise für Proxy und CDN stehen in [betrieb.md](../betrieb.md).
