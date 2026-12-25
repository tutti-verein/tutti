# Checklisten für wiederkehrende Änderungen

Kurze Abläufe für Änderungen, die immer gleich gebaut werden. Die Regeln dahinter stehen in den anderen Seiten
dieses Ordners.

## Migration zu einer Modelländerung

1. Letzte Migration: `ls alembic/versions/` (Schema `NNNN_<thema>.py`, Revision ist die vierstellige Nummer). Die
   neue bekommt die nächste Nummer, `down_revision` die bisher letzte.
2. Aufbau wie `alembic/versions/0031_statistics.py`: SPDX-Zeile, Docstring mit Titel, `Revision ID`, `Revises`,
   typisierte Kopfvariablen, `upgrade()` und `downgrade()` mit Docstring. Operationen von Hand mit `op.*` und `sa.*`,
   Namen von Constraints und Indizes wie bisher.
3. Pflichtspalte auf vorhandener Tabelle in drei Schritten: nullable anlegen, mit SQL befüllen (`op.execute`, nie mit
   ORM-Modellen aus `tutti.models`), auf `nullable=False` setzen.
4. `downgrade()` macht `upgrade()` rückgängig; geht das nicht ohne Datenverlust, steht das im Docstring.
5. Nur Postgres. Eine gemergte Migration wird nie geändert. Neue Tabellen mit Gruppen- oder Kontobezug haben
   `group_id` bzw. `account_id` mit Fremdschlüssel und passendem `ondelete`.
6. Prüfen: `uv run pytest -q -k "models_match_the_migrations"`, `tests/test_license_headers.py`, Tests der
   betroffenen Modelle. Im PR Risiken für bestehende Installationen nennen (Sperren großer Tabellen, Datenumzug).

## Seite oder Teil-Template

- Bausteine: `templates/base.html`, `group_base.html`, `admin/group_base.html`, `admin/app_base.html`, Teile in
  `templates/layout/`. Vor einem neuen Muster eine ähnliche Seite suchen und ihr folgen.
- CSS: Bootstrap 5 aus `static/vendor/bootstrap/`, eigene Regeln in `static/css/layout.css`. Farben nur über die
  Tokens `--nw-*` aus `theme.py`, nie feste Werte. Jede benutzte Klasse muss in Bootstrap oder `layout.css` stehen
  (`tests/test_stylesheets.py`).
- Icons Bootstrap Icons (`bi bi-…`), Interaktion htmx, Sortieren Sortable, alles unter `static/vendor/`.
- JavaScript nur als Datei in `static/js/`: kein Inline-Skript, kein `style="…"`, keine `on…`-Attribute.
- Meldungen über `flash(…)` und `layout/_toasts.html`, Formularfehler am Feld. Rechte nur über `ctx.can("…")`.
- Texte Deutsch, kurz, du-Form; Übersetzung in `src/tutti/locale/en/*.po`.
- Daten, Beträge und Zahlen über `date_de`, `day_month`, `money` und `format_number`, nie über ein festes `strftime`,
  sonst bleibt die englische Seite deutsch (`tests/test_i18n.py`).
- Der Titel des Fensters kommt aus dem Eintrag im Menü. Die Seite eines Objekts nennt es selbst:
  `{% set page_title = meeting.title %}` nach `extends`. Seiten über eine Person und vertrauliche Themen lassen das
  weg, sie gehören nicht in den Verlauf des Browsers.
- Touch-Ziele mindestens `--nw-touch` (44 px), sichtbarer Fokus, Label an jedem Feld, Kontrast mindestens 4.5:1.
  Drei Breiten (Handy 390 px, Tablet, Desktop), nichts läuft waagerecht über.
- Aktionsbuttons in `<div class="nw-actions">`, auch ein einzelner; Haupt-Button `btn-primary` zuletzt. Reine
  Icon-Buttons (`aria-label` oder `nw-icon-btn`) und `nw-actions-flat` bleiben, wie sie sind (siehe
  [Buttons auf dem Handy](web-api-und-dateien.md#buttons-auf-dem-handy)).
- Kommentare in CSS und Templates Englisch, SPDX-Kopf bei neuen Dateien.
- Prüfen: `uv run pytest -q tests/test_stylesheets.py tests/test_layout_css.py tests/test_templating.py` und die
  Tests der Route, danach die Seite hell und dunkel auf drei Breiten ansehen.

## API-Doku nach einer Änderung an `/api/v1`

1. Geänderte Routen, Antwortmodelle, Parameter, Fehlercodes finden:
   `git diff --name-only origin/develop...HEAD -- src/tutti` (vor allem `src/tutti/api/` und die `*api*.py` der
   Module).
2. `make api-schema`. Meldet `tests/test_api_contract.py` danach einen Bruch, die Änderung so umbauen, dass sie nur
   erweitert, sonst gehört sie nach `/api/v2` (Regeln unter „Versionierung“ in `docs/api/README.md`).
3. Deutsch nachziehen: `docs/api/endpunkte.md` (je Endpunkt `### METHODE /pfad` mit Rolle bzw. Berechtigung, Modul,
   Parametern, Antworten, Fehlern mit Statuscode und Anlass), `docs/api/modelle.md` (alle Felder mit Typ und
   Bedeutung, alle Aufzählungswerte), `docs/api/ablaeufe.md` nur bei geändertem Ablauf, `docs/api/README.md` nur bei
   geänderten Grundregeln.
4. Dasselbe englisch in `docs/en/api/` (gleiche Stelle, gleiche Überschriften, Begriffe aus den `.po`-Dateien).
5. Auch beschreiben, was kein Test prüft: Rechte, 404 für fremde Gruppen, 409-Fälle, ausgeschaltetes Modul (404).
   Beispiele nur mit erfundenen Daten.
6. Prüfen: `uv run pytest -q tests/test_api_docs.py tests/test_api_schema.py tests/test_api_contract.py
   tests/test_docs_english.py`.
