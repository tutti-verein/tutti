# Speicher eines Browser-Tabs

Stand: 19.12.2026 (#767). Tutti ist serverseitig gerendert, jeder Seitenwechsel lädt die Seite neu, htmx
tauscht nur Teile (Filter der Notenliste und des Inventars, Projektaufgaben). Der Speicher eines Tabs soll
deshalb klein bleiben und **nicht mit der Zahl der Seitenwechsel wachsen**.

## Messen

Das Skript `scripts/measure_browser_memory.py` startet die App mit den Demo-Daten (wie
`scripts/screenshots.py`, Wegwerf-Datenbank aus `TEST_DATABASE_URL`) und läuft in **einem** Tab feste Wege ab,
denn ein Leck zeigt sich nur in einem Tab, der lange lebt:

```
uv run --group screenshots python scripts/measure_browser_memory.py [--json datei.json]
```

Nach jedem Schritt erzwingt es eine Speicherbereinigung und liest über das Chrome DevTools Protocol
(`Performance.getMetrics`) den JS-Heap, die DOM-Knoten, Event-Listener und Dokumente, dazu die belegte Größe
(`VmRSS`) der Renderer-Prozesse aus `/proc` (nur Linux). Der Weg: Start, Notenliste, Setlist, Inventar,
Notensatz mit 25 Stimmen, Projekt der Organisation, Protokoll; danach 50 Seitenwechsel und 50 htmx-Tausche
des Notenfilters.

Von Hand: in Chromium DevTools → Memory (Heap-Snapshot, „Allocation instrumentation“) und Performance
Monitor, in Safari Web Inspector → Timelines → Memory und Activity Monitor je Prozess des Tabs. Safari
und Chromium bilanzieren verschieden (Safari zählt Seiten-Cache und Bildpuffer mit), Vergleiche gelten
deshalb nur innerhalb eines Browsers.

## Messwerte (Chromium, Demo-Daten, 19.12.2026)

| Seite | JS-Heap | DOM-Knoten | Listener | Renderer |
|---|---|---|---|---|
| Start | 0,8 MB | 2 000 | 56 | 103 MB |
| Notenliste | 0,9 MB | 2 300 | 78 | 97 MB |
| Setlist | 0,9 MB | 2 100 | 89 | 105 MB |
| Inventar | 0,9 MB | 2 700 | 56 | 103 MB |
| Notensatz mit 25 Stimmen | 1,0 MB | 22 900 | 404 | 120 MB |
| Projekt der Organisation | 1,0 MB | 7 500 | 207 | 118 MB |
| Protokoll | 1,0 MB | 7 700 | 262 | 130 MB |

Nach 50 Seitenwechseln im selben Tab bleibt der Heap bei 1,0 MB und der Renderer bei 130 bis 140 MB (die
Spanne kommt vom Abbau und Aufbau der Seiten, nicht von Wachstum). 50 htmx-Tausche des Filters (jeder wartet die Antwort ab) lassen den
Heap bei 2,1 MB und die Listener bei 103; die DOM-Knoten schwanken zwischen 2 200 und 2 300 ohne Trend. Die rund 100 MB Grundlast sind der leere Renderer von Chromium.

Befunde zu den Verdächtigen aus #767:

- **htmx-Verlauf:** Nur drei Filter setzen `hx-push-url`; ihre Schnappschüsse liegen höchstens zehnmal
  (`historyCacheSize` 10) im Speicher des Browsers, wenige 100 KB. Es gibt kein `hx-boost`.
- **Listener und Observer nach einem Tausch:** Jedes Skript in `static/js/` hängt seine Listener am Dokument
  oder an Elementen der geladenen Seite; Skripte, die getauschte Teile brauchen, binden sie über `htmx:afterSwap`
  neu. Kein Wachstum in der Messung.
- **PDF-Ansicht:** Eingebettet ist ein PDF nur auf der Seite eines Belegs der Buchhaltung (#694, ein `iframe` mit
  `loading="lazy"`, erst ab Tablet-Breite). Alle anderen PDFs öffnet der Browser in einem eigenen Tab.
- **Bilder:** Listen und Detailseiten laden die Vorschaubilder (`preview`) mit `loading="lazy"`, die nicht
  verzögerten Bilder sind Logo und QR-Codes (klein).
- **Große DOM-Bäume:** Der Notensatz mit vielen Stimmen ist mit rund 23 000 Knoten die größte Seite
  (Auswahllisten je Zeile der Besetzung). Sie liegt unter der Grenze, bleibt aber der Kandidat, falls
  jemand einen Tab mit sehr vielen Stimmen meldet.
- **Service Worker, Cache Storage, IndexedDB:** Die Web-App benutzt keine; `localStorage` halten nur nicht gespeicherte
  Entwürfe des Protokolls und den Zustand der Seitenleiste.

Die gemeldeten 1,2 GB in Safari (11.12.2026) ließen sich mit Chromium und Demo-Daten **nicht** nachstellen. Wer
sie wieder sieht, misst in Safari (Timelines → Memory) die Seite und das Datenvolumen der Gruppe und hängt
beides an #767.

## Safari von Hand messen (#980)

Die Messung in Safari lief bisher nur ferngesteuert über `safaridriver` (Kommentare in #767): Ein Tab, Speicher
des WebContent-Prozesses mit `footprint` (`phys_footprint`, der Wert der Spalte „Speicher“ im Activity Monitor), zehn
Sekunden nach dem Laden. Ergebnis: Die einzelnen Seiten liegen bei 137 bis 225 MB, auch mit einer großen Gruppe
(1 500 Notensätze mit je 25 Stimmen, 1 500 Gegenstände, 200 Sitzungen), das Datenvolumen macht also keinen
Unterschied. Im selben Tab kamen aber bei jedem Seitenwechsel rund 5 MB dazu, auf jeder Tutti-Seite gleich viel
(Start der Gruppe 5,6 MB, Protokoll 4,7 MB), nicht auf `/health` (0 MB). Die gemeldeten 1,2 GB erklärt das nicht. Ob
das Wachstum von Safari (Seiten-Cache, Skriptkontext) oder von der Fernsteuerung kommt, klärt eine Messung ohne
Fernsteuerung. Chromium zeigt kein Wachstum (siehe oben).

**Vorbereitung.** Eine leere Dev-Umgebung (`make dev`, im Worktree) und, für die große Gruppe,

```
python -m tutti.loadtest.seed --groups 1 --members 150 --score-sets 1500 --parts 25 --items 1500 --meetings 200 --meeting-interval-days 18
```

(ohne Argumente reicht `make seed` für die Demo-Daten). Safari ohne Erweiterungen: ein privates Fenster oder ein
eigenes Profil, **ein** Tab, keine Fernsteuerung (kein `safaridriver`). Web Inspector öffnen (Entwickler →
Web Inspector, Timelines → Memory, Aufnahme starten) und im Activity Monitor den Prozess „Safari Web Content“ des
Tabs suchen (Spalte „Speicher“; die Prozesse heißen nach der Adresse des Tabs).

Mit dem Safari-MCP (`safaridriver --mcp`) lehnt Safari `http://localhost` ab, wenn „HTTPS-Only“ an ist
(Fehler `WebKitErrorDomain:305`, „Die Steuerung ist fehlgeschlagen“). Dann den Modus in den Safari-Einstellungen
ausschalten oder localhost freigeben. Den Prozess des Tabs findet man dort mit `footprint -p <pid>` für die neuen
`com.apple.WebKit.WebContent`-Prozesse nach dem Start des automatisierten Safari (er läuft mit `--automation`).

**Ablauf, je Seite getrennt und in dieser Reihenfolge:**

1. Die Startseite der Gruppe (`/g/<slug>/`) 30 Mal hintereinander neu laden, über einen Link der Seite oder die
   Adresszeile (nicht Cmd+R, das lädt am Cache vorbei). Den Speicher des Tab-Prozesses nach 10, 20 und 30
   Seitenwechseln notieren, jeweils zehn Sekunden nach dem Laden.
2. Dasselbe mit `/health` (liefert nur Text, ohne Skripte und Schriften).
3. Wächst die Startseite, `/health` aber nicht: Den Tab für jeden Verdächtigen neu beginnen, einen Verdächtigen
   abgeschaltet: `modal-retry.js`, `suggest.js`, die Schriften (`static/vendor/fonts/fonts.css`, Bootstrap-Icons), danach alle
   Skripte. Abschalten geht in den Entwicklerwerkzeugen unter Quellen → Inhaltsblocker oder durch Auskommentieren
   des `<script>` in einer lokalen Fassung von `templates/base.html` (nicht committen). Was beim Abschalten das
   Wachstum entfernt, ist die Ursache.
4. Den Seiten-Cache ansehen: In der Konsole `addEventListener('pageshow', e => console.log(e.persisted))` setzen und
   mit Zurück/Vor navigieren. `persisted` = `true` heißt, Safari hält die Seite samt Skriptkontext im Cache
   (`back/forward cache`); das erklärt Wachstum je Seitenwechsel, das mit dem Verlauf aufhört. Zum Gegenversuch
   Safari neu starten (der Seiten-Cache ist danach leer) und die Reihe wiederholen.
5. Wächst der Tab auch ohne Skripte und Schriften weiter, ist es Safari selbst (Seiten-Cache, Verlauf der
   Seitenwechsel im selben Tab): Das ist kein Fehler der App, dann genügt der Befund hier, und #980 wird geschlossen.

**Ergebnis festhalten.** Je Messreihe eine Zeile in dieser Tabelle (Datum, Safari-Version, Daten, Seite, Speicher
nach 10/20/30 Seitenwechseln, Befund), dazu ein Screenshot der Timeline „Memory“ (Aufteilung JS, DOM, Bilder)
als Kommentar an #980. Keine echten Personendaten.

| Datum | Safari | Daten | Seite | 10 | 20 | 30 | Befund |
|---|---|---|---|---|---|---|---|
| 19.12.2026 | ferngesteuert (`safaridriver`) | Demo-Seed und große Gruppe | Start der Gruppe | | | | rund +5 MB je Seitenwechsel, `/health` wächst nicht, Ursache offen (#767) |
| 20.12.2026 | 27.3, Safari-MCP (`safaridriver --mcp`) | Demo-Seed | Start der Gruppe (Start 119 MB) | 194 MB | 280 MB | 357 MB | rund +8 MB je Seitenwechsel |
| 20.12.2026 | 27.3, Safari-MCP | Demo-Seed | `/health` (Start 330 MB) | 361 MB | 384 MB | 418 MB | rund +3 MB je Seitenwechsel, wächst also auch |
| 20.12.2026 | 27.3, Safari-MCP | Demo-Seed | Start der Gruppe, alle Skripte aus (Start 81 MB) | 179 MB | | | rund +10 MB, Skripte nicht die Ursache |
| 20.12.2026 | 27.3, Safari-MCP | Demo-Seed | Start der Gruppe, Skripte, Schriften und Icons aus (Start 73 MB) | 134 MB | | | rund +6 MB, auch das bleibt |
| 20.12.2026 | 27.3, Safari-MCP | Demo-Seed | Start der Gruppe mit `location.replace` (Start 80 MB) | 173 MB | | | rund +9 MB, kein Verlaufseintrag und kein Seiten-Cache, wächst trotzdem |

**Ergebnis (20.12.2026, #980).** Der Tab-Prozess wächst in Safari mit jedem vollen Seitenwechsel, auch ohne alle
Skripte der App, ohne Schriften und Icons, ohne Verlaufseintrag (`location.replace`) und auf der reinen Textseite
`/health` (rund 3 MB). Der Seiten-Cache hält die Seite zwar (`pageshow.persisted` ist `true`, Variablen auf `window`
bleiben beim Zurück erhalten), erklärt das Wachstum aber nicht. Nach Schritt 5 ist das Safari selbst und kein
Fehler der App. Die Reihen schwanken zwischen 6 und 10 MB je Seitenwechsel, jede ist eine einzelne Messung. Offen
bleibt, ob `safaridriver` einen Teil beiträgt: Auch der Safari-MCP läuft ferngesteuert, eine Messung in einem
normalen Fenster ohne Automatisierung gibt es nicht. Die gemeldeten 1,2 GB (11.12.2026) sind damit weiter nicht
nachgestellt, nach 30 Seitenwechseln lag der Tab bei unter 420 MB.

## Grenzen

`tests/test_browser_memory.py` läuft die Messung (mit Playwright, sonst übersprungen) und prüft: je Seite
JS-Heap unter 50 MB, unter 40 000 DOM-Knoten, unter 800 Listenern und Renderer unter 300 MB; nach 50
Seitenwechseln wächst der Heap um weniger als 5 MB, nach 50 Tauschen wachsen Heap um weniger als 5 MB,
Listener um höchstens 20 und DOM-Knoten um höchstens 200. Eine Überschreitung ist ein Fehler, kein Grund,
die Grenze zu heben. Der Test läuft in der CI im Job `browser` (#1106), dazu lokal vor jedem PR, der Skripte in
`static/js/` oder große Seiten ändert.

## Regel für Skripte

Ein Skript in `static/js/` baut bei einem htmx-Tausch ab, was es aufgebaut hat: Listener, Observer
(`ResizeObserver`, `MutationObserver`, `IntersectionObserver`), Intervalle und Zeitgeber an Elementen, die
getauscht werden, hängen am getauschten Element selbst oder werden in `htmx:beforeCleanupElement` entfernt.
Globale Listener am `document` werden einmal beim Laden der Seite angelegt, nie in einem Tausch-Handler. Ein
Skript für eine eigene Seite hängt am Seitenwechsel, nicht am Tausch.
