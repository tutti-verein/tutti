# Verbrauch und Betrieb

Kontingente, Statistiken, Kennzahlen, Demo, geteilter Zustand, IdP-Ausfall und Metriken.

- **Kontingente** (`quotas/`): Zähler (`account_usage`, `usage_events`, `book`) laufen immer, Grenzen nur mit
  `QUOTAS_ENABLED`. Gebucht wird über Mapper-Events an `ScoreFile` und `ImportJob` (`quotas/events.py`), wer
  Dateien daneben speichert (Logo, Schrift), ruft `refresh_storage`. Vor einer verbrauchenden Aktion
  `ensure_room(db, settings, account_id, metric, group_id)` (sperrt die Zeile, vorher `group_id`, denn überall gilt
  erst die Gruppe, dann der Zähler, #1085; wer die Gruppe schon hält, lässt sie weg; lehnt erst ab, wenn die Grenze
  schon erreicht ist, wirft `QuotaExceededError`, Web 409 mit Text, API 409 mit `code` `quota_exceeded`). Grenzen kommen
  aus `entitlements_for(settings)`. `quotas/reconcile.py` gleicht beim Start und nachts ab (`QUOTA_RECONCILE`, in
  Tests aus), vorher ruft `run_housekeeping` die `ModuleSpec.housekeeping` aller Module. Mitgliedergrenzen sperren nie bestehende Mitglieder aus und gelten beim Aufnehmen eines Mitglieds. Ungeprüft bleiben bewusst Konto-Import, Seed und
  Admin-Handgriffe.
- **Statistiken** (`stats/`): nur Zähler, nie wer was geladen hat. Zählende Kennzahlen addiert `bump`
  (`count_download`, `count_finished`, `count_review`), Momentaufnahmen schreibt `snapshot_all` nachts, alte Tage
  faltet `compact`. „Aktiv“ ist `memberships.last_seen_on`, einmal am Tag in `load_group_context` gesetzt.
  Seiten, CSV und API lesen nur `stats/read.py`. Neue Zähler nur hier. Module melden ihre Kennzahlen über die
  `ModuleSpec`: `stat_figures` (`StatFigure` aus `stats/figures.py`, Schlüssel `<modul>.<name>`, `additive` für
  Zähler über `bump`) und `stat_snapshot(db, group)` für die nächtliche Momentaufnahme (Beispiele `modules/noten/stats.py` mit Ausleihe und Kaufdaten und `modules/inventar/stats.py`: Bestand je Bereich über `stock_figures`, zählend `ADDED_METRIC`/`RETIRED_METRIC` aus `service.py`, Importe zählen nicht, siehe `counted=False`). `snapshot_modules`
  (`stats/daily.py`) ruft nur eingeschaltete Module auf, je Modul ein Savepoint, Fehler werden geloggt und
  übersprungen. Anzeige über `StatsData.modules` und `AccountRow.modules`, Beschriftung über `label_for`
  (`stats/labels.py`).
- **Kennzahlen der Übersichtsseiten** (`stats/overview.py`, Kern): `ModuleSpec.overview_figures(db, group)` liefert
  `OverviewFigure` (`key`, `label`, `value`, `permission`, `path`, `unit`, aus `stats/figures.py`), live aus den
  Modultabellen gezählt, anders als `stats/read.py` (nur die nächtliche Tagestabelle). Seiten rufen
  `overview_figures(db, ctx, module_key)`, das nur Kennzahlen mit erfüllter `permission` zurückgibt (`None` = alle mit
  Leserecht), und zeigen sie mit dem Makro `overview_figures(figures, slug)` aus `templates/_overview_figures.html`
  (CSS `nw-figures`, `nw-figure`). Regel (26.11.2026): Bestandszahlen sehen alle mit Leserecht, Ausleihe, Kaufdaten und
  Zustand nur, wer im Modul schreiben bzw. ausleihen darf. Wer die Gruppe verwaltet (`gruppe.verwalten`, Vorstand), sieht
  alle Kennzahlen: Der Vorstand sieht immer alles. Beispiele `modules/noten/stats.py`, `modules/inventar/stats.py`.
  Diagramme (#373): `ModuleSpec.overview_charts(db, group, may)` liefert `OverviewChart` mit `ChartSeries` (`stats/charts.py`,
  serverseitig gezeichnete SVG-Säulen ohne JavaScript wegen der CSP; Hilfen `cost_chart`, `due_chart`, `combine_charts`).
  `overview_charts(db, ctx, module_key)` in `stats/overview.py` filtert nach `permission` wie die Kennzahlen und gibt dem Modul
  dieselbe Prüfung als `may(permission)` mit, damit es Diagramme ohne Recht gar nicht erst zählt. `stats_charts`
  füllt die Statistikseite (kombiniertes Kostendiagramm, Abschnitte je Modul). Anzeige mit den Makros `chart` und `charts`
  aus `templates/_chart.html` (Template-Global `chart_view`, Tabelle als Textalternative). Farben nur über Klassen `nw-chart-*`
  und die Tokens `--nw-chart-1..3`, `--nw-chart-alert` in `static/css/layout.css`, nie im SVG. Neue Diagramme kommen nur
  hierüber, die Zeitreihen der Statistikseite (`downloads_chart`, `sets_chart`) aus `stats/read.py`.
- **Demo** (`demo/`, #256, nur mit `DEMO_MODE`, sonst 404 und keine Demo-Tokens): `/demo` und `POST /demo/login` (Benutzer aus
  `demo/users.py`, `ensure_demo_users`, nie App-Admin), `GET /api/v1/demo/users` und `POST /api/v1/demo/token` (HS256 mit aus
  `SECRET_KEY` abgeleitetem Schlüssel, `demo/tokens.py`, `get_api_user` prüft sie vor dem IdP). `/auth/login` und `/auth/logout`
  führen auf `/demo`. `demo/reset.py` löscht nachts Schema und Dateien, migriert und seedet neu (Advisory Lock, Kommentar am
  Schema), `prepare_demo(engine, settings)` seedet beim ersten Start. Grenzen über `DemoEntitlements` und `limits_enforced`, Uploads über
  `max_upload_mb`. Tests dafür laufen gegen eine eigene Datenbank (`tests/test_demo.py`, Fixture `reset_database`).
- **Geteilter Zustand** (`shared_state.py`, `ratelimit.py`): Rate-Limits und Caches über `request.app.state.shared`
  (Valkey mit `VALKEY_URL`, sonst Speicher des Prozesses, bei Ausfall Rückfall, Werte mit HMAC aus `SECRET_KEY` signiert). Nur Beschleunigung, nie für
  Korrektheit: Gecachte Berechtigungen hängen an `groups.rights_version`, das Trigger hochzählen (Migration `0033`, seit `0151` einmal je
  Anweisung statt je Zeile).
  Neue Limits in `DEFAULT_LIMITS`, angewandt mit `enforce(request, "<name>", <nutzer oder adresse>)`.
- **IdP-Ausfall** (#143): `api/tokens.py` liest Discovery (`DISCOVERY_TTL_SECONDS`) und JWKS (`JWKS_TTL_SECONDS`) selten und teilt
  sie mit Zeitpunkt über `shared_state` (`oidc:discovery`, `oidc:jwks`), bei Ausfall bleiben die letzten Schlüssel in Gebrauch.
  Braucht ein Token den IdP und er ist nicht erreichbar, wirft der Verifizierer `IdpUnavailableError`, `get_api_user` antwortet 503
  mit `Retry-After` statt 401. Im Web-Login macht `auth/routes.py` (`is_unreachable`, `idp_unreachable`) daraus die Fehlerseite mit 503.
  Jeder Aufruf des IdP wird mit `count_idp_call(source, purpose, outcome)` gezählt.
- **Metriken und Logs** (`observability.py`): `/metrics` (`METRICS_ENABLED`, optional `METRICS_TOKEN`),
  `RequestMetricsMiddleware` zählt nach Routenvorlage, nie nach echtem Pfad, und vergibt `X-Request-Id`. In Labels
  nie Namen, E-Mails oder Kurznamen. Neue Metriken hier anlegen und in der Tabelle von `docs/metriken-und-logs.md` nennen.
