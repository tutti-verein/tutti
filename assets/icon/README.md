# Icon und Logo

Alle Dateien in diesem Ordner erzeugt `scripts/build_icons.py` (`make icons`) aus einer gemeinsamen
Geometrie. Geändert wird nur das Skript, danach `make icons` ausführen und die Dateien mit committen.

Das Motiv: drei aufgefächerte Notenblätter, auf dem vorderen ein Notensystem mit fünf Linien und ein
Violinschlüssel, dessen Spirale die G-Linie umschließt.

## Dateien

| Datei | Zweck |
|---|---|
| `tutti-icon.svg` | Vollständiges Icon mit Hintergrund, für Vorschauen und als Quelle der Web-Icons |
| `tutti-zeichen.svg` | Bildzeichen für die Weboberfläche, ohne Hintergrund, Linien und Schlüssel ausgespart |
| `favicon.svg` | Favicon in Petrol, wechselt die Akzentfarbe mit `prefers-color-scheme`, vereinfachte Marke ohne Notenlinien |
| `../../src/tutti/static/icons/<farbe>/` | Web-Icons je Farbe, die die App ausliefert: `favicon.svg`, `favicon-32.png`, `apple-touch-icon.png` (180), `icon-192.png`, `icon-512.png` |
| `../../src/tutti/static/icons/qr-sign.svg`, `qr-sign.png` | Zeichen für die Mitte großer QR-Codes und für Etiketten: vereinfachte Marke, immer Petrol, durchsichtiger Hintergrund |
| `varianten/` | Logo in allen Formen für fremde Dienste, siehe unten |
| `Bravura-OFL.txt` | Lizenz der Schrift, aus der die Form des Schlüssels stammt |

Die Akzentfarbe in den Dateien dieses Ordners ist der Standard Petrol `#0f766e`. Wählt ein Benutzer
eine andere Farbe der Palette, liefert die App Bildzeichen, Favicon, Apple-Touch-Icon und Manifest in
dieser Farbe aus (siehe U2 im Plan). Die PNGs rendert das Skript mit einem Headless-Chromium
(`CHROMIUM` oder der Playwright-Pfad, `--svg-only` überspringt sie), weil einfachere Renderer wie
PyMuPDF Verlauf und Masken falsch zeichnen. Die Home-Screen-Icons behalten ihren Hintergrund, weil iOS
Transparenz schwarz füllt.

## Logo für andere Dienste

`varianten/` enthält das Logo für alles außerhalb der App, etwa Dashboards, die Client-Seite eines
Anmeldeanbieters oder Icon-Sammlungen. Jede Variante gibt es als SVG und als PNG mit 512×512 px, der
Bereich außerhalb der Form ist durchsichtig. Die Farbe ist immer Petrol.

| Datei | Form | Wofür |
|---|---|---|
| `tutti-logo` | nur das Logo | heller Hintergrund |
| `tutti-logo-fuer-dunkel` | nur das Logo, helleres Petrol | dunkler Hintergrund |
| `tutti-logo-schwarz`, `tutti-logo-weiss` | nur das Logo, einfarbig | Druck, einfarbige Oberflächen |
| `tutti-quadrat`, `tutti-quadrat-dunkel` | Quadrat ohne runde Ecken | Dienste, die selbst zuschneiden |
| `tutti-squircle`, `tutti-squircle-dunkel` | Quadrat mit weichen Ecken wie bei iOS | Dashboards, App-Übersichten |
| `tutti-rund`, `tutti-rund-dunkel` | Kreis, Motiv etwas kleiner | Profilbilder, runde Kacheln |

Mit Hintergrund ist die helle Fassung weiß auf dem Verlauf des App-Icons, die dunkle Petrol auf
neutralem `#141416`. Anders als beim Bildzeichen der Weboberfläche ist der Schlüssel durch alle drei
Blätter gestanzt, sonst schienen die hinteren in großen Größen als Flecken durch.

## Icons der Apps

Die Icons der nativen Apps liegen in deren Repos und werden dort gepflegt, für iOS, iPadOS und macOS
als Bundles für Icon Composer in `tutti-ios` unter `App/Icons/`. Ändern sich hier die Geometrie oder
die Palette (`src/tutti/palette.py`), müssen sie dort nachgezogen werden.

## Lizenz des Schlüssels

Die Form des Violinschlüssels ist die Glyphe `gClef` (U+E050) aus der Notenschrift
[Bravura](https://github.com/steinbergmedia/bravura) von Steinberg Media Technologies, Version 1.482,
unter der SIL Open Font License 1.1 (`Bravura-OFL.txt`). Verwendet wird nur die Kontur dieser einen
Glyphe, gleichmäßig verstärkt und abgerundet. Die Schrift selbst wird nicht weitergegeben, der
geschützte Schriftname „Bravura“ ist davon nicht berührt.
