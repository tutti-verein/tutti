# Icon und Logo

Alle Dateien in diesem Ordner erzeugt `scripts/build_icons.py` (`make icons`) aus einer gemeinsamen
Geometrie. Geändert wird nur das Skript, danach `make icons` ausführen und die Dateien mit committen.

Das Motiv: drei aufgefächerte Notenblätter, auf dem vorderen ein Notensystem mit fünf Linien und ein
Violinschlüssel, dessen Spirale die G-Linie umschließt.

## Dateien

| Datei | Zweck |
|---|---|
| `layers/01-blatt-hinten.svg` … `layers/05-schluessel.svg` | Ebenen für Icon Composer (iOS, iPadOS, macOS), 1024×1024, ohne Maske |
| `tutti-icon.svg` | Vollständiges Icon mit Hintergrund, für Vorschauen und als Quelle der Web-Icons |
| `tutti-zeichen.svg` | Bildzeichen für die Weboberfläche, ohne Hintergrund, Linien und Schlüssel ausgespart |
| `favicon.svg` | Favicon in Petrol, wechselt die Akzentfarbe mit `prefers-color-scheme`, vereinfachte Marke ohne Notenlinien |
| `../../src/tutti/static/icons/<farbe>/` | Web-Icons je Farbe, die die App ausliefert: `favicon.svg`, `favicon-32.png`, `apple-touch-icon.png` (180), `icon-192.png`, `icon-512.png` |
| `Bravura-OFL.txt` | Lizenz der Schrift, aus der die Form des Schlüssels stammt |

Die Akzentfarbe in den Dateien dieses Ordners ist der Standard Petrol `#0f766e`. Wählt ein Benutzer
eine andere Farbe der Palette, liefert die App Bildzeichen, Favicon, Apple-Touch-Icon und Manifest in
dieser Farbe aus (siehe U2 im Plan). Die PNGs rendert das Skript mit einem Headless-Chromium
(`CHROMIUM` oder der Playwright-Pfad, `--svg-only` überspringt sie), weil einfachere Renderer wie
PyMuPDF Verlauf und Masken falsch zeichnen. Die Home-Screen-Icons behalten ihren Hintergrund, weil iOS
Transparenz schwarz füllt.

## Icon Composer

Für jede Farbe der Palette (`src/tutti/palette.py`) gibt es ein fertiges Bundle für Xcode 26 (iOS,
iPadOS, macOS, Liquid Glass):

| Bundle | Farbe | Akzent | Verlauf oben → unten | Dunkel: Blätter / Hintergrund |
|---|---|---|---|---|
| `Tutti.icon` | Petrol (Standard) | `#0f766e` | `#44948e` → `#0c5e58` | `#14a395` / `#0d1f1e` |
| `Tutti-Rot.icon` | Rot | `#ab383d` | `#ca5e5e` → `#892d30` | `#eb4e55` / `#251716` |
| `Tutti-Orange.icon` | Orange | `#b2511e` | `#d07449` → `#90421a` | `#f06c23` / `#251812` |
| `Tutti-Gelb.icon` | Gelb | `#976b15` | `#b58b46` → `#7b5714` | `#cc8f0d` / `#211a0e` |
| `Tutti-Blau.icon` | Blau | `#2765a5` | `#4d85c1` → `#1e5083` | `#378de4` / `#131c26` |
| `Tutti-Lila.icon` | Lila | `#754d9e` | `#926eba` → `#5d3c7e` | `#a26bda` / `#1e1824` |

`Tutti.icon` ist das primäre App-Icon, die übrigen trägt die native App in Xcode als alternative
App-Icons ein. Der Bundle-Name ohne `.icon` ist der Name für `setAlternateIconName`, Petrol stellt die
App mit `nil` wieder her. Verlauf und dunkle Farben sind aus dem Akzent in OKLCH mit denselben
Abständen wie bei Petrol abgeleitet, so wirken alle Icons gleich tief.

`make icons` erzeugt die Bundles vollständig, auch `icon.json`. Änderungen, die in Icon Composer
ausprobiert werden, gehören danach ins Skript, sonst überschreibt sie der nächste Lauf.

Aufbau jedes Bundles, von oben nach unten:

| Gruppe | Ebenen | Liquid Glass |
|---|---|---|
| Vorderes Blatt | `05-schluessel`, `04-notensystem` (32 %), `03-blatt-vorne` | Glanz, neutraler Schatten 50 %, Transluzenz 50 %, Lichtbrechung (Stärke 0,52), Weichzeichner 50 %, einzelne Beleuchtung |
| Hintere Blätter | `02-blatt-mitte` (45 %), `01-blatt-hinten` (22 %) | Glanz, neutraler Schatten 50 %, Transluzenz 50 % |

Die zwei Gruppen geben dem vorderen Blatt eigene Tiefe gegenüber den hinteren. Lichtbrechung und Weichzeichner
stammen aus dem Icon Composer für das aktuelle OS (Funktion `refractivity` in `icon.json`). Der Schlüssel
hat im hellen Icon die automatische Füllung, damit er auf dem Glas des Blatts lesbar bleibt. Die Blätter sind weiß,
Notensystem und Schlüssel in der Akzentfarbe. Im dunklen Icon werden die Blätter zur hellen Akzentfarbe,
Notensystem und Schlüssel nehmen die Farbe des Hintergrunds an. Getönt und Klar leitet das System aus
diesen Werten ab. Glanz, Schatten und Lichtbrechung setzt Liquid Glass, die Ebenen enthalten keine
eigenen Effekte. `layers/` enthält die Ebenen in Petrol, zum Nachbauen in Icon Composer.

## Lizenz des Schlüssels

Die Form des Violinschlüssels ist die Glyphe `gClef` (U+E050) aus der Notenschrift
[Bravura](https://github.com/steinbergmedia/bravura) von Steinberg Media Technologies, Version 1.482,
unter der SIL Open Font License 1.1 (`Bravura-OFL.txt`). Verwendet wird nur die Kontur dieser einen
Glyphe, gleichmäßig verstärkt und abgerundet. Die Schrift selbst wird nicht weitergegeben, der
geschützte Schriftname „Bravura“ ist davon nicht berührt.
