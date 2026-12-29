# Mitglieder aus einem anderen Programm übernehmen

Der Import der Mitgliederkartei liegt unter Verwaltung → „Import“ (Rechte `mitglieder.einrichten` und `mitglieder.bearbeiten`). Er hat drei Teile, die in dieser Reihenfolge laufen:

1. **Listen:** legt die Personen an, mit Anschrift, Kontakten und dem, was heute gilt. Die Listen dürfen aussehen, wie das alte Programm sie schreibt, die Spalten ordnest du auf der Seite zu. Einzelheiten stehen unter [Funktionen](funktionen.md#mitgliederverwaltung).
2. **Geschichte:** ergänzt, was früher war und was sonst zur Person gehört. Dafür gibt es eine Arbeitsmappe mit festem Aufbau, sie ist hier beschrieben.
3. **Fotos:** eine ZIP-Datei, jedes Bild heißt wie die Mitgliedsnummer (`12.jpg`).

Jeder Teil zeigt vorher einen Bericht und schreibt erst nach deiner Bestätigung. Alles lässt sich wiederholen: Dieselbe Datei ein zweites Mal ändert nichts. Probiere den Import mit echten Daten zuerst in einer Testinstallation, die nur der Verein erreicht, oder sichere vorher die Datenbank (siehe [Sicherung und Updates](sicherung-und-updates.md)). Das Übernehmen von einigen tausend Zeilen kann bis zu einer Minute dauern, lass die Seite so lange offen. Tutti speichert die Dateien nicht. Lösche sie nach dem Import auch bei dir, sie enthalten personenbezogene Daten.

## Aus Commusic

Die Listen, die Commusic selbst ausgibt, zeigen nur den heutigen Stand. Mehr steckt in der Datenbank, einer Access-Datei (`Verein….mdb`). In der Sicherung von Commusic liegt sie als `Datenbank.zip`. Das Skript `scripts/commusic.py` aus dem [Repository](https://github.com/tutti-verein/tutti) macht daraus die Dateien für alle drei Teile. Es läuft auf deinem Rechner, braucht kein Access und schickt nichts ins Netz.

1. Installiere [uv](https://docs.astral.sh/uv/) und lade das Repository herunter.
2. Rufe im Ordner des Repositorys auf:

   ```bash
   uv run --only-group commusic python scripts/commusic.py /pfad/zu/Datenbank.zip --ziel /pfad/zum/ordner --letzter-einzug 2026-03-15
   ```

   `--letzter-einzug` ist der Tag, an dem der Verein zuletzt Beiträge per Lastschrift eingezogen hat. Steht in Commusic bei einer Person ein Tag im Feld „Mandat letzte Benutzung“, gilt er statt dieser Angabe. Oft ist das Feld leer. Ohne beides gelten Mandate, die älter als 36 Monate sind, als verfallen.

3. Sieh dir `pruefen.xlsx` an, falls die Datei entsteht. Sie nennt, was das Skript nicht entscheiden kann und deshalb weglässt, etwa unmögliche Tage und ungültige IBANs, dazu doppelt erfasste Personen, Ehemalige, bei denen noch ein Bereich offen ist, und Notizen Ehemaliger, in denen Kontakt- oder Bankdaten stehen könnten.
4. Importiere der Reihe nach `mitglieder.xlsx` unter „Listen“, `geschichte.xlsx` unter „Geschichte“ und `fotos.zip` unter „Fotos“.

| Aus Commusic | wird in Tutti |
|---|---|
| Nummer der Person | Mitgliedsnummer. Personen, die schon in der Kartei stehen, brauchen vorher dieselbe Nummer |
| Aktives und Förderndes Mitglied | `Aktiv` und `Passiv/Fördernd`, weitere Status behalten ihren Namen |
| Besetzung | Instrumente. Sammelnamen wie „Trompete / Flügelhorn“ ordnest du auf der Prüfseite zu |
| Memo, Zusätze, Titel und Tätigkeit | Notiz |
| Beiträge mit einem Betrag | Beitragsart ohne ersten Tag, den wählst du auf der Prüfseite |

Wer keinen laufenden Status mehr hat, gilt als ehemalig und wird am Tag nach dem letzten Eintrag `Ausgetreten`, Verstorbene werden mit dem Todestag `Verstorben`. Beide kommen mit Zeiträumen, Ehrungen, Qualifikationen, Notiz und Foto, aber ohne Anschrift, Kontakte, Beiträge und Bankdaten. Noten, Inventar und Protokolle wandelt das Skript nicht um. Führt der Verein in Commusic auch seine Bücher, schreibt es daneben `buchungen.xlsx`, siehe [Buchungen aus einem anderen Programm übernehmen](buchhaltung-import.md#aus-commusic).

Die Dateien darf nur dein Benutzer lesen, die Ausgabe des Skripts nennt nur Anzahlen. Lösche den Ordner nach dem Import.

## Die Arbeitsmappe der Geschichte

Eine Excel-Datei (`.xlsx`) mit einem Blatt je Thema, oder je Blatt eine CSV-Datei, die so heißt wie das Blatt (`Zeiträume.csv`). Möglich sind bis zu 2.000 Zeilen je Blatt und 5.000 zusammen. Ein größeres Thema verteilst du auf mehrere CSV-Dateien desselben Namens in getrennten Durchläufen. Die erste Zeile enthält die Überschriften, jede weitere Zeile sagt genau eine Sache über eine Person. Blätter, die du nicht brauchst, lässt du weg. Die Namen der Blätter und Spalten sind fest, Groß- und Kleinschreibung, Leerzeichen und die Reihenfolge der Spalten spielen keine Rolle.

Jedes Blatt braucht die Spalte `Mitgliedsnummer`. Damit findet Tutti die Person, sie muss schon in der Kartei sein. Mit den freiwilligen Spalten `Nachname` und `Vorname` prüft Tutti zusätzlich, ob die Nummer zur richtigen Person gehört: Passt der Name nicht, bleibt die Zeile weg und steht im Bericht. Tage schreibst du als Datum oder als `TT.MM.JJJJ`.

### Angaben

Familienstand, Hochzeitstag und eine Notiz.

| Spalte | Pflicht | Inhalt |
|---|---|---|
| `Familienstand` | nein | freier Text |
| `Hochzeitstag` | nein | Tag |
| `Notiz` | nein | Text bis 500 Zeichen je Zelle. Eine längere Notiz verteilst du auf mehrere Zeilen derselben Person, Tutti fügt sie zusammen |

### Zeiträume

Status, Bereiche, Funktionen und Instrumente, auch die beendeten.

| Spalte | Pflicht | Inhalt |
|---|---|---|
| `Art` | ja | `Status`, `Bereich`, `Funktion` oder `Instrument` |
| `Wert` | ja | Name in der Werteliste, etwa `Aktiv` |
| `Von` | nein | erster Tag, leer = unbekannt |
| `Bis` | nein | letzter Tag, leer = läuft noch |
| `Zählt für Ehrungen` | nein | `ja` oder `nein`, nur bei einem Status. Leer = wie beim Status üblich |
| `Bemerkung` | nein | bis 255 Zeichen |

Wer ausgetreten oder verstorben ist, bekommt einen Zeitraum mit dem passenden Status (`Ausgetreten`, `Verstorben`), der am ersten Tag danach beginnt. Läuft in Tutti oder in der Mappe daneben noch ein anderer Status, ein Bereich oder eine Funktion, bleibt der Austritt weg und der Bericht nennt den Widerspruch. Dasselbe gilt, wenn mit dem Austritt in Tutti Beiträge enden würden, eigene oder für andere bezahlte: Beende sie zuerst.

### Ehrungen

| Spalte | Pflicht | Inhalt |
|---|---|---|
| `Ehrung` | ja | Name der Ehrung |
| `Verliehen am` | ja | Tag, nicht in der Zukunft |
| `Anlass` | nein | etwa `Jahreskonzert` |
| `Verliehen von` | nein | `Verein`, `Verband` oder `Kreis`, nur für eine Ehrung, die Tutti neu anlegt |
| `Bemerkung` | nein | bis 255 Zeichen |

Neu angelegte Ehrungen haben keine Regel. Ab wie vielen Jahren sie fällig sind, trägst du danach bei der Ehrung ein.

### Qualifikationen

| Spalte | Pflicht | Inhalt |
|---|---|---|
| `Qualifikation` | ja | Name in der Werteliste |
| `Erworben am` | nein | Tag, leer = unbekannt |
| `Gültig bis` | nein | Tag |
| `Bemerkung` | nein | bis 255 Zeichen |

### Beziehungen

| Spalte | Pflicht | Inhalt |
|---|---|---|
| `Beziehung` | ja | was die **andere** Person für diese ist, etwa `Elternteil` oder `Kind` |
| `Andere Mitgliedsnummer` | ja | Mitgliedsnummer der anderen Person |

Eine Zeile je Paar reicht. Steht eine Beziehung von beiden Seiten in der Mappe, entsteht sie einmal.

### Beiträge

Nur mit dem Recht `mitglieder.beitraege`, sonst bleibt das Blatt weg.

| Spalte | Pflicht | Inhalt |
|---|---|---|
| `Beitragsart` | ja | Name der Beitragsart |
| `Betrag` | nein | Euro, etwa `25,00`. Pflicht, wenn es die Beitragsart in Tutti noch nicht gibt |
| `Befreit` | nein | `ja` oder `nein` |
| `Von` | nein | erster Tag. Leer = der Tag, den du auf der Seite wählst |
| `Bis` | nein | letzter Tag |
| `Bemerkung` | nein | bis 255 Zeichen |

Für Beiträge ohne ersten Tag schlägt die Seite den 1. Januar des nächsten Jahres vor, damit für die Vergangenheit keine Forderungen entstehen. Eine neue Beitragsart bekommt den Betrag, den die meisten ihrer Zeilen haben.

### Bankdaten

Nur mit dem Recht `mitglieder.beitraege`, sonst bleibt das Blatt weg. Ohne `DATA_ENCRYPTION_KEY` (siehe [Konfiguration](konfiguration.md)) sind Bankdaten gesperrt.

| Spalte | Pflicht | Inhalt |
|---|---|---|
| `Zahlungsart` | nein | `Lastschrift`, `Überweisung` oder `Bar` |
| `IBAN` | nein | Pflicht, wenn ein Mandat angegeben ist |
| `BIC` | nein | |
| `Kontoinhaber` | nein | |
| `Mandatsreferenz` | nein | je Rechtsträger nur einmal vergeben |
| `Mandat vom` | nein | Tag der Unterschrift |
| `Mandat zuletzt genutzt` | nein | Tag des letzten Einzugs mit dem alten Programm, braucht `Mandat vom` |
| `Rechtsträger` | nein | wem das Mandat erteilt ist, z. B. dem Förderverein, so geschrieben wie unter „Getrennte Buchhaltung“. Leer für den Verein selbst |

Eine Person hat ein Konto. Stehen in Tutti schon Bankdaten, bleiben sie. Ein Mandat verfällt 36 Monate nach dem letzten Einzug. Trage bei älteren Mandaten deshalb ein, wann zuletzt eingezogen wurde, sonst zählt der Tag der Unterschrift. Der Bericht kennzeichnet verfallene Mandate, damit zieht Tutti nichts ein.

Zahlt jemand an Verein und Förderverein, bekommt jedes Mandat seine eigene Zeile. Beide gelten für dasselbe Konto, die IBAN reicht in einer davon. Nennt die zweite Zeile ein anderes Konto, bleibt sie weg, ebenso eine mit einem Rechtsträger, den Tutti nicht kennt.

## Was der Bericht zeigt

- **Namen zuordnen:** Gibt es einen Namen in Tutti nicht, legt der Import ihn an, wenn du nichts anderes auswählst. Instrumente und Beziehungsarten legt er nicht an, sie warten auf deine Zuordnung. Tutti merkt sich deine Auswahl für das nächste Mal.
- **Zeilen, die nicht passen:** Zeilen ohne passende Person und Zellen, die sich nicht lesen lassen, mit Blatt und Zeile.
- **Weggelassen:** was nicht übernommen wird, mit dem Grund. Was in Tutti steht, gewinnt immer. Leere Felder füllt der Import bei Zeiträumen, Qualifikationen und Angaben, etwa einen fehlenden Beginn. Weicht etwas ab, nennt der Bericht die Felder, geändert wird nichts.
- **Wird übernommen:** alle neuen Einträge je Person.

Über die API geht dasselbe mit `/api/v1/g/<slug>/register/import/history/analyze` und `…/apply`, siehe [API](api/endpunkte.md#post-apiv1gslugregisterimporthistoryanalyze).
