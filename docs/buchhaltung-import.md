# Buchungen aus einem anderen Programm übernehmen

Unter Verwaltung → „Buchhaltung“ → „Import“ (Rechte `buchhaltung.einrichten` und `buchhaltung.buchen`) übernimmt der Verein die Bücher seines alten Programms: Geldkonten, Sachkonten, Kostenstellen, Geschäftsjahre, Bestände und alle Buchungen. Danach stehen die alten Jahre in Journal, Suche und Auswertungen, und der Kassenbericht vergleicht mit dem Vorjahr.

Der Import nimmt eine Excel-Datei mit festem Aufbau, sie ist hier beschrieben. Für Commusic schreibt sie ein Skript.

1. Richte die Buchhaltung ein, bevor du importierst: den Monat, in dem das Geschäftsjahr beginnt, und die Geldkonten, die es noch gibt. War der Verein in alten Jahren umsatzsteuerpflichtig, trage auch den Umsatzsteuerstatus dieser Jahre ein. Ohne ihn kommen die Beträge brutto und ohne Umsatzsteuer.
2. Probiere den Import zuerst in einer Testinstallation, die nur der Verein erreicht, oder sichere vorher die Datenbank (siehe [Sicherung und Updates](sicherung-und-updates.md)). Rückgängig machen lässt er sich nicht: Übernommene Buchungen sind gebucht und lassen sich nur stornieren.
3. Lade die Datei hoch. Tutti ändert noch nichts, sondern zeigt, was es schreiben würde.
4. Ordne zu, wofür Geldkonten, Sachkonten und Kostenstellen stehen, und bestätige.

Mehrere Vereine, etwa Hauptverein und Förderverein, haben getrennte Bücher und je eine eigene Datei. In einem gemeinsamen Konto legst du sie unter „Getrennte Buchhaltung“ an (siehe [Funktionen](funktionen.md)) und spielst jede Datei in der Gruppe ein, die diese Bücher führt.

## Was der Import macht

- **Alles oder nichts:** Solange etwas offen ist, wird nichts geschrieben. Die Datei speichert Tutti nicht.
- **Nur leere Jahre:** Übernommen wird in Geschäftsjahre ohne Buchungen, die weder abgeschlossen noch festgeschrieben sind. Fehlende Jahre legt Tutti an, auch die zwischen den alten und den heutigen, damit keine Lücke bleibt. Die Jahre bleiben offen. Festschreiben und abschließen kannst du sie danach selbst.
- **Nummern:** Jede Buchung bekommt eine Nummer von Tutti in der Reihenfolge der Datei (`2023-0001`). Die alte Belegnummer steht an der Buchung und lässt sich suchen. Einen Beleg hat sie in Tutti nicht, als Grund steht dort „Übernommen aus …, Beleg …“.
- **Bestände:** Tutti rechnet Anfangsbestand und Buchungen jedes Geldkontos zusammen und vergleicht mit den Beständen der Datei. Passt etwas nicht, nennt die Prüfseite Jahr, Konto und beide Beträge. Du kannst die Datei korrigieren oder ausdrücklich „Trotzdem übernehmen“ wählen: Dann beginnt das Jahr mit dem Anfangsbestand der Datei, den Endbestand rechnet Tutti aus den Buchungen. Ein Anfangsbestand, der in Tutti schon eingetragen ist, bleibt.
- **Umsatzsteuer:** War der Verein an dem Tag regelbesteuert, rechnet Tutti die Steuer aus dem Steuersatz der Zeile. War er Kleinunternehmer, kommt der Bruttobetrag ohne Steuer.
- **Alte Konten:** Hat der Verein schon einen Kontenplan, schlägt die Prüfseite vor, neue Sachkonten und Kostenstellen danach zu archivieren. Sie bleiben in den Auswertungen, werden für neue Buchungen aber nicht mehr angeboten. Kommt später ein weiterer Teil der alten Bücher dazu, ordnet die Prüfseite ihn denselben Konten zu.
- **Aufbewahrung:** Jahre, die nicht mehr aufbewahrt werden müssen, nennt die Prüfseite. Lass sie weg, wenn der Verein sie nicht braucht.

Protokoll und Verlauf nennen den Import und wer ihn gemacht hat.

## Aus Commusic

Das Skript `scripts/commusic.py` aus dem [Repository](https://github.com/tutti-verein/tutti) liest die Datenbank von Commusic, eine Access-Datei (`Verein….mdb`), die in der Sicherung als `Datenbank.zip` liegt. Es ist dasselbe Skript wie für die [Mitglieder](mitglieder-import.md#aus-commusic) und schreibt beides in einem Lauf. Es läuft auf deinem Rechner, braucht kein Access und schickt nichts ins Netz.

```bash
uv run --only-group commusic python scripts/commusic.py /pfad/zu/Datenbank.zip --ziel /pfad/zum/ordner --buchungen-ab 2016
```

`--buchungen-ab` ist das erste Jahr, dessen Buchungen übernommen werden. Ohne die Angabe kommen alle. Das erste Jahr beginnt mit den Beständen, die Commusic dafür gespeichert hat.

Das Ergebnis ist `buchungen.xlsx`. Commusic führt jedes Jahr als eigenen Mandanten. Das Skript fügt die Jahre eines Vereins zusammen, über den Folgemandanten, den Namen oder gleiche Bestände. Enthält die Datenbank die Bücher mehrerer Vereine, entsteht je Verein eine Datei mit seinem Namen.

| Aus Commusic | wird in Tutti |
|---|---|
| Beleg mit Splittung | Buchung mit einer Zeile je Splittung |
| Finanzkonto, von dem gebucht wurde | Geldkonto. Ob Bank oder Kasse, rät das Skript am Namen |
| Buchung zwischen zwei Finanzkonten | Umbuchung |
| Buchung auf ein Eröffnungskonto | Anfangsbestand |
| Ertrags- und Aufwandskonto | Sachkonto mit seinem steuerlichen Bereich |
| Veranstaltung | Kostenstelle, gleiche Namen aus mehreren Jahren sind eine |
| Stornobeleg | Buchung mit umgekehrtem Vorzeichen, wie in Commusic |

Wurde eine Kontonummer später für ein anderes Geldkonto vergeben, bekommt das spätere einen Zusatz (`1000-2`). Was das Skript nicht entscheiden kann, steht in `pruefen.xlsx` im Blatt „Buchungen“, etwa ein Endbestand, der nicht zu den Buchungen passt. Lösche den Ordner nach dem Import.

## Die Arbeitsmappe

Eine Excel-Datei (`.xlsx`) mit den folgenden Blättern, zusammen höchstens 20.000 Zeilen. Die erste Zeile enthält die Überschriften. Die Namen der Blätter und Spalten sind fest, Groß- und Kleinschreibung, Leerzeichen und die Reihenfolge der Spalten spielen keine Rolle. Unbekannte Blätter und Spalten bleiben weg, die Prüfseite nennt sie. Tage schreibst du als Datum oder als `TT.MM.JJJJ`, Beträge in Euro mit höchstens zwei Nachkommastellen.

### Geldkonten

Bankkonten und Kassen, auch die aufgelösten.

| Spalte | Pflicht | Inhalt |
|---|---|---|
| `Konto` | ja | Nummer im alten Programm, bis 20 Zeichen |
| `Name` | ja | Name, bis 100 Zeichen |
| `Art` | nein | `Bank`, `Kasse`, `PayPal` oder `Sonstiges`. Leer = `Sonstiges` |

Hat der Verein in Tutti schon Geldkonten, wählst du für jedes Konto der Datei, welches es ist oder ob es neu ist. Zwei Konten der Datei können nicht dasselbe Geldkonto sein.

### Sachkonten

| Spalte | Pflicht | Inhalt |
|---|---|---|
| `Konto` | ja | Nummer im alten Programm, bis 20 Zeichen. Sie darf nicht auch ein Geldkonto sein |
| `Name` | ja | Name, bis 100 Zeichen |
| `Art` | ja | `Einnahme`, `Ausgabe`, `Anschaffung`, `Durchlaufend` oder `Umsatzsteuer` |
| `Bereich` | nein | üblicher Bereich: `Ideell`, `Vermögensverwaltung`, `Zweckbetrieb` oder `Wirtschaftlicher Geschäftsbetrieb` |

Jedes Sachkonto kommt neu dazu oder steht für eines, das es in Tutti schon gibt. Mehrere alte dürfen für dasselbe stehen. Neue bekommen ihre alte Nummer, mit Nullen auf die Länge des Kontenplans aufgefüllt, oder die nächste freie.

### Anfangsbestände

Was ein Geldkonto am Anfang und am Ende eines Geschäftsjahres enthielt. Nötig ist mindestens das erste Jahr, sonst beginnt jedes Konto mit 0. Mit allen Jahren prüft Tutti jedes einzeln.

| Spalte | Pflicht | Inhalt |
|---|---|---|
| `Jahr` | ja | Kalenderjahr, in dem das Geschäftsjahr beginnt |
| `Geldkonto` | ja | Nummer aus dem Blatt `Geldkonten` |
| `Anfangsbestand` | ja | Betrag |
| `Endbestand` | nein | Betrag. Leer = wird nicht verglichen |

### Buchungen

Beliebig viele Blätter, deren Name mit `Buchungen` beginnt, etwa `Buchungen 2023`. Zu welchem Geschäftsjahr eine Buchung gehört, sagt ihr Datum.

| Spalte | Pflicht | Inhalt |
|---|---|---|
| `Beleg` | nein | Belegnummer im alten Programm. Zeilen mit gleicher Nummer, gleichem Tag und gleichem Geldkonto sind eine Buchung |
| `Datum` | ja | Tag der Zahlung |
| `Geldkonto` | ja | Nummer aus dem Blatt `Geldkonten` |
| `Betrag` | ja | Bruttobetrag, positiv für Geld, das hereinkommt, negativ für Geld, das hinausgeht |
| `Sachkonto` | ja, außer bei Umbuchungen | Nummer aus dem Blatt `Sachkonten` |
| `Umbuchung auf` | nur bei Umbuchungen | das andere Geldkonto. Ein negativer Betrag geht dorthin, ein positiver kommt von dort |
| `Bereich` | nein | wie im Blatt `Sachkonten`. Leer = Bereich des Sachkontos. Hat auch das keinen, bleibt der Import offen |
| `Steuersatz` | nein | Prozent, `19` oder `7` |
| `Kostenstelle` | nein | Name, etwa der Veranstaltung |
| `Text` | nein | Buchungstext |
| `Zahlungspartner` | nein | Name |
| `Bemerkung` | nein | Text der einzelnen Zeile |

Zeilen ohne Betrag bleiben weg, die Prüfseite nennt ihre Zahl.

## Über die API

Dasselbe geht mit `POST /api/v1/g/<slug>/accounting/import/analyze` und `…/apply`, siehe [API](api/endpunkte.md#post-apiv1gslugaccountingimportanalyze). Ein Assistent am MCP-Server kann keine Dateien hochladen und deshalb nicht importieren.
