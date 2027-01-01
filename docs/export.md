# Tabellenexport

Tutti schreibt die Daten einer Gruppe als Tabellen, die sich in Excel, LibreOffice oder einem anderen Tabellenprogramm öffnen lassen. Die Tabellen gehören zum Kontoexport (ZIP auf der Kontoseite, Version 5). Sie sind zum Lesen, Auswerten und Weiterverarbeiten gedacht; wer Gruppen in eine andere Tutti-Installation umziehen will, nimmt den Kontoimport mit `export.json`.

## Aufbau des Archivs

```
export.json                              vollständige Daten für den Import in Tutti
files/<Gruppe>/buchhaltung/buchhaltung.json   die Buchhaltung für den Import, mit IBANs im Klartext
files/<Gruppe>/mitglieder/mitglieder.json     die Mitgliederkartei für den Import, mit IBANs im Klartext
tables/<Gruppe>/<modul>.xlsx             alle Tabellen eines Moduls, ein Blatt je Tabelle
tables/<Gruppe>/<modul>/<tabelle>.csv    dieselben Tabellen als CSV
files/<Gruppe>/…                         Dateien (Stimmen, Logos, Fotos, Belege), auf die die Tabellen verweisen
```

- `<Gruppe>` ist der Name der Gruppe, bei zwei Gruppen mit gleichem Namen steht der Kurzname in eckigen Klammern dahinter.
- Das Modul `allgemein` enthält, was zu keinem Modul gehört: Gruppe, Mitglieder, Rollen, Protokoll, Ausleihen, Leihbedingungen, Kurzlinks, Wertelisten, das Rollenprotokoll und frühere Kurznamen. Jedes eingeschaltete Modul hat seine eigene Arbeitsmappe (`## <Modul>` unten).
- `files/<Gruppe>/` trägt denselben Ordnernamen wie `tables/<Gruppe>/`.
- Verweise auf Dateien stehen in den Tabellen als vollständiger Pfad der Datei im Archiv, so wie er wirklich ist (`files/<Gruppe>/allgemein/logo.png`).
- `buchhaltung.json` liegt bei der Gruppe, die die Buchhaltung führt. Führen mehrere Rechtsträger eines Kontos getrennte Bücher, hat jeder seine eigene Datei bei seiner Gruppe.
- Die älteren Dateien `metadata/*.csv` bleiben vorerst im Archiv.

## Die Tabellen verbinden

Jede Zeile hat in der ersten Spalte ihre `id`. Ein Verweis auf eine andere Zeile heißt `<ding>_id` und hat daneben den lesbaren Namen (`person_id` und `person_name`). Wer Tabellen verbinden will (in Excel mit SVERWEIS oder XVERWEIS, in LibreOffice mit VLOOKUP), nimmt dafür die ID und nicht den Namen, denn Namen sind nicht eindeutig. IDs sind Text und stehen in der XLSX-Datei als Text, damit Excel sie nicht als Zahl liest.

## Format der CSV-Dateien

- UTF-8 mit BOM, damit Excel Umlaute richtig liest. Trennzeichen ist das Semikolon, Text mit Semikolon oder Zeilenumbruch steht in Anführungszeichen.
- Daten stehen als `JJJJ-MM-TT`. Hinter jeder Datumsspalte `<spalte>` folgt `<spalte>_de` mit demselben Tag als `TT.MM.JJJJ`, weil viele Programme ISO-Daten falsch lesen. Die Spalte `_de` steht nicht in den Tabellen unten, sie gibt es zu jeder Spalte vom Typ Datum.
- Zeitpunkte stehen als `JJJJ-MM-TT hh:mm:ss` in der **Ortszeit der Instanz** (Zeitzone `TZ` der Tutti-Installation), ohne Angabe der Zeitzone.
- Dezimalzahlen haben einen Punkt als Trenner und keine Tausendertrennung.
- Wahrheitswerte heißen `ja` und `nein`.
- Text, den ein Tabellenprogramm als Formel ausführen würde (Anfang `=`, `+`, `-`, `@`), bekommt ein Hochkomma vorangestellt.

## Format der XLSX-Dateien

- Ein Blatt je Tabelle, die Kopfzeile ist fett und beim Blättern fixiert, mit Filter.
- Daten sind echte Daten (Format `JJJJ-MM-TT`), Zeitpunkte echte Zeitpunkte in Ortszeit der Instanz (Format `JJJJ-MM-TT hh:mm:ss`), Zahlen sind Zahlen. Auch hier folgt auf jede Datumsspalte die Spalte `_de`.
- Dieselben Regeln für Wahrheitswerte und Formel-Schutz wie bei CSV.
- Eine Zelle fasst höchstens 32767 Zeichen: Längere Texte sind in der XLSX auf 32.000 Zeichen gekürzt (mit `…[gekürzt]`), in der CSV vollständig.

## Export eines einzelnen Moduls

Neben dem Kontoexport gibt es in der Verwaltung jedes Moduls (und für „Allgemein“) die Seite **Export** unter `/g/<Kurzname>/admin/export/<modul>`. Der Knopf „Exportieren“ baut im Hintergrund ein ZIP mit genau diesem Modul dieser Gruppe: dieselben Tabellen (`tables/<Gruppe>/<modul>.xlsx` und die CSV-Dateien) und die Dateien, auf die sie verweisen (`files/<Gruppe>/…`), aber ohne `export.json`. Das ZIP erscheint in der Liste der Seite mit Zustand, Zeitpunkt, Größe, Ablaufdatum und Download. Es liegt wie der Kontoexport 7 Tage bereit und wird in der Nacht danach gelöscht; pro Modul und Gruppe läuft immer nur ein Export. Exportieren geht auch in einem Konto, das nur lesbar ist. Gibt ein laufender Export 15 Minuten lang kein Lebenszeichen, etwa nach einem Neustart des Servers, gilt er als fehlgeschlagen, und ein neuer kann starten.

| Modul | Einrichtungsrecht | zusätzlich nötig |
|---|---|---|
| Allgemein | `gruppe.verwalten` | nichts, das Allgemeine hat kein Leserecht |
| Noten | `noten.schreiben` | `noten.lesen` |
| Import | `import.verwenden` | nichts, der Import hat kein Leserecht |
| Inventar | `inventar.schreiben` | `inventar.lesen` |
| Organisation | `organisation.vorlagen` | `organisation.lesen` |
| Ausschuss | `ausschuss.vorlagen` | `ausschuss.lesen` |
| Mitgliederverwaltung | `mitglieder.einrichten` | `mitglieder.lesen` |
| Buchhaltung | `buchhaltung.einrichten` | `buchhaltung.lesen` |

Der Export braucht das Einrichtungsrecht **und** das Leserecht des Moduls, denn er enthält nie mehr, als die Person in der App sieht. Fehlt eines davon, antwortet die Seite mit 403 (Anzeige, Start und Download), und der Eintrag „Export“ steht nicht in der Seitenleiste. Eine fremde Gruppe oder ein ausgeschaltetes Modul antwortet mit 404. Auch der Download prüft die Rechte noch einmal und verlangt zusätzlich die eingeschränkten Rechte, mit denen der Export gebaut wurde: Wer eines davon nicht (mehr) hat, sieht den Export nicht in der Liste, und der Download antwortet mit 404. Schaltet jemand das Modul zwischen Start und Lauf aus, endet der Export als fehlgeschlagen. Läuft schon ein Export des Moduls (auch von jemand anderem), sperrt die Seite den Knopf und nennt nur, dass einer läuft; ein Modulexport blockiert den Kontoexport nicht.

Dieselben Schritte gehen über die API unter `/api/v1/g/<Kurzname>/export` (Teile nennen, Exporte listen, starten, ZIP laden), mit denselben Rechten und Antworten; siehe [API](api/endpunkte.md).

Was die Person nicht sehen darf, steht nicht im Export ihres Moduls; der Kontoexport enthält alles bis auf wenige persönliche Angaben (in der Buchhaltung angefangene Auslagen und gemerkte Bankverbindungen) und ist den Besitzern des Kontos vorbehalten. Ohne das jeweilige Recht fehlt:

| Modul | Recht | Es fehlt im Export |
|---|---|---|
| Ausschuss | `ausschuss.vertraulich` | vertrauliche Themen, Tagesordnungspunkte, Beschlüsse, Aufgaben, Verknüpfungen und Dokumente samt Dateien; die Protokollstände (`snapshot` in `committee_meetings` und `committee_meeting_versions`) verlieren ihre vertraulichen Einträge, ihre Prüfsumme `snapshot_sha256` bleibt wie gespeichert und passt dann nicht mehr zum gekürzten Text. Ein sichtbarer Punkt, dessen Thema vertraulich ist, nennt das Thema nicht, und eine Satzungsfassung oder ein Beschluss, die auf einen verborgenen Beschluss verweisen, nennen dessen ID nicht. |
| Organisation | `organisation.helfer` | die Tabellen `org_people` (Helferkartei) und `org_requests` (Anfragen an Helfer) sowie Telefon, E-Mail und Notiz in `org_contacts` |
| Organisation | `organisation.schichten` | die Tabellen `org_info_sheets` und `org_info_sheet_prints` (Info-Blätter mit Telefon der Ansprechperson) und die Standardtexte `print_texts` in `org_settings` |
| Organisation | `organisation.feedback` | die Tabelle `org_feedback` sowie Dokumente und Fotos, die zu einer Rückmeldung gehören (Zeilen in `org_attachments` samt Dateien) |
| Organisation | `organisation.kasse` | die Tabellen der Kassen (`org_cash_registers`, `org_cash_lines`, `org_cash_counts`, `org_cash_expenses`, `org_cash_people`, `org_cash_confirmations`) und der Getränke (`org_drink_articles`, `org_drink_deliveries`, `org_drink_delivery_items`) sowie die Belege und Abrechnungen der Kassen (Zeilen in `org_attachments` samt Dateien) |
| Organisation | `inventar.lesen`, `noten.lesen` | Zeilen von `org_reservations` und `org_references`, die auf Objekte des Inventars bzw. der Noten verweisen, solange die Person das jeweilige Modul nicht lesen darf |
| Inventar | `inventar.freigeben` | die Tabelle `shares` (Freigaben an andere Gruppen) |
| Allgemein | je Art | die Tabelle `history` enthält nur Ereignisse von Arten, deren Verlauf die Person lesen darf (bei Tagesordnungspunkten, Themen, Beschlüssen und Aufgaben des Ausschusses also nur mit `ausschuss.vertraulich`, bei Anfragen an Helfer mit `organisation.helfer`), `loans` nur Ausleihen von Arten, die sie sehen darf |
| Allgemein | `mitglieder.beitraege` | im Verlauf der Mitglieder (`history`) steht bei Beiträgen nur, dass sie sich geändert haben, nicht welche Beitragsart und welche Tage |
| Allgemein | `ausschuss.lesen` oder `buchhaltung.buchen` | die Tabelle `addresses` (Adressbuch); es reicht eines der Rechte, solange sein Modul eingeschaltet ist |

Noten und Import haben keine solchen Einschränkungen: Wer sie exportieren darf, sieht in der App alles, was darin steht.

- Für neue Module: Eine Tabelle, Spalte oder Datei kann in ihrem Schema eine Berechtigung verlangen (`requires`), eine Zeilenregel kommt über `ModuleSpec.export_restrict`, ein Feld im Verlauf über `HistoryKind.restricted`; die Rechte, auf die ein Modul achtet, nennt `ModuleSpec.export_rights`.

## Was nie exportiert wird

Geheimnisse (Zugangslinks, Token, Schlüssel) und Daten des Anmeldeanbieters (Kennung `sub`, E-Mail-Adresse des Anbieters). Mitglieder erscheinen nur mit Namen und IDs der App.

## Spalten und Typen

Die Spalte `Spalte` unten ist der stabile Schlüssel, die Überschrift in den Dateien ist die deutsche Bezeichnung dazu. Typen: Text, Zahl, Dezimalzahl, ja/nein, Datum (`JJJJ-MM-TT`), Zeit (Ortszeit), ID (Text).

## Allgemein

Arbeitsmappe `allgemein.xlsx`.

### group

Die Einstellungen der Gruppe, genau eine Zeile.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Gruppe |
| `slug` | Text | Kurzname in Adressen (`/g/<slug>`) |
| `name` | Text | Name der Gruppe |
| `account_id` | ID | ID des Kontos, zu dem die Gruppe gehört |
| `account_name` | Text | Name des Kontos |
| `accounting_books_id` | ID | ID der weiteren Buchhaltung im Konto, zu der die Gruppe gehört (z. B. die des Fördervereins), leer bei der Hauptbuchhaltung |
| `accounting_books_name` | Text | Name des Vereins, der diese weitere Buchhaltung führt, leer bei der Hauptbuchhaltung |
| `enabled_modules` | Text | Eingeschaltete Module, durch Komma getrennt |
| `module_order` | Text | Reihenfolge der Module im Menü, durch Komma getrennt |
| `print_primary_color` | Text | Hauptfarbe der Druckvorlagen (`#rrggbb`) |
| `print_accent_color` | Text | Akzentfarbe der Druckvorlagen |
| `print_font` | Text | Schrift der Druckvorlagen |
| `print_heading_font_name` | Text | Name der eigenen Überschriftschrift |
| `logo_original_name` | Text | Ursprünglicher Dateiname des Logos |
| `logo_uploaded_at` | Zeit | Zeitpunkt des Hochladens des Logos |
| `logo_file` | Text | Pfad der Datei im Archiv (`files/<Gruppe>/allgemein/logo.<endung>`) |
| `heading_font_file` | Text | Pfad der Datei im Archiv (`files/<Gruppe>/allgemein/heading-font.<endung>`) |
| `slip_signatures` | ja/nein | Unterschriftszeilen auf Leih- und Ausgabeschein |
| `slip_guardian_line` | ja/nein | Zeile für Erziehungsberechtigte auf dem Schein |
| `created_at` | Zeit | Zeitpunkt, an dem die Gruppe angelegt wurde |

### members

Die Mitglieder der Gruppe, eine Zeile je Mitgliedschaft. Ohne Anmeldedaten des Anbieters (Kennung `sub`, E-Mail-Adresse).

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Mitgliedschaft |
| `user_id` | ID | ID des Benutzers |
| `display_name` | Text | Anzeigename |
| `instruments` | Text | Instrumente, durch Semikolon getrennt |
| `roles` | Text | Namen der Rollen, durch Komma getrennt |
| `last_seen_on` | Datum | Tag, an dem das Mitglied zuletzt die App benutzt hat |
| `source` | Text | Herkunft der Mitgliedschaft: `manual` (vom Vorstand aufgenommen) oder `register` (von der Mitgliederverwaltung angelegt, sie endet mit dem Bereich der Person) |

### roles

Die Rollen der Gruppe mit ihren Rechten.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Rolle |
| `key` | Text | Fester Schlüssel einer vordefinierten Rolle, leer bei eigenen Rollen |
| `name` | Text | Name der Rolle |
| `permissions` | Text | Schlüssel der Rechte, durch Komma getrennt (`noten.lesen`) |

### member_roles

Welches Mitglied welche Rolle hat, eine Zeile je Paar.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | Zusammengesetzt aus `<membership_id>:<role_id>` |
| `membership_id` | ID | ID der Mitgliedschaft (`members.id`) |
| `user_id` | ID | ID des Benutzers |
| `display_name` | Text | Name des Mitglieds |
| `role_id` | ID | ID der Rolle (`roles.id`) |
| `role_name` | Text | Name der Rolle |
| `source` | Text | Herkunft der Rolle: `manual` (vom Vorstand vergeben) oder `register` (von einer laufenden Funktion der Mitgliederverwaltung vergeben, sie endet mit der Funktion) |

### history

Das Protokoll aller Objekte der Gruppe (Noten, Inventar, Ausleihen …), ältestes Ereignis zuerst.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Ereignisses |
| `seq` | Zahl | Laufende Nummer, ordnet Ereignisse desselben Zeitpunkts |
| `occurred_at` | Zeit | Zeitpunkt des Ereignisses |
| `kind` | Text | Art des Objekts (`<modul>.<objekt>`) |
| `object_id` | ID | ID des Objekts, auch wenn es inzwischen gelöscht ist |
| `event` | Text | Art des Ereignisses |
| `user_id` | ID | ID des Benutzers, der es ausgelöst hat |
| `user_name` | Text | Name des Benutzers zum Zeitpunkt des Ereignisses |
| `data` | Text | Einzelheiten als JSON |
| `note` | Text | Notiz zum Ereignis |
| `origin` | Text | Herkunft: `web`, `app` oder `assistant` (KI-Assistent über den MCP-Server); leer bei automatischen Änderungen und bei Ereignissen aus der Zeit vor #1458 |

### loans

Jede Ausleihe oder Ausgabe aller Module, offen und zurückgegeben, ältere zuerst. Verweist auf Objekte über `kind` und `object_id`; `object_label` ist ihr Name heute (leer, wenn das Objekt gelöscht ist).

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Ausleihe |
| `kind` | Text | Art des Objekts (`<modul>.<objekt>`) |
| `object_id` | ID | ID des Objekts |
| `object_label` | Text | Name des Objekts |
| `quantity` | Zahl | Zahl der Einheiten, 1 bei einem Einzelstück |
| `stock` | ja/nein | Stammt aus einem Bestand |
| `written_off` | ja/nein | Als verloren ausgebucht, nicht zurückgegeben |
| `recipient_kind` | Text | `member` (Mitglied der Gruppe), `register` (Person der Mitgliederkartei) oder `text` (Freitext) |
| `recipient_membership_id` | ID | ID der Mitgliedschaft des Empfängers, leer bei Freitext oder nach dem Austritt |
| `recipient_user_id` | ID | ID des Benutzers des Empfängers |
| `recipient_register_person_id` | ID | ID der Person in der Mitgliederkartei (`register_people`), leer ohne Verknüpfung (#721) |
| `recipient_name` | Text | Name des Empfängers |
| `recipient_contact` | Text | Kontaktangabe des Empfängers |
| `issued_on` | Datum | Tag der Ausgabe |
| `issued_by_id` | ID | ID des Benutzers, der ausgegeben hat |
| `issued_by_name` | Text | Name des Ausgebenden |
| `due_on` | Datum | Tag, an dem die Rückgabe fällig ist |
| `returned_on` | Datum | Tag der Rückgabe, leer solange offen |
| `returned_by_id` | ID | ID des Benutzers, der zurückgenommen hat |
| `returned_by_name` | Text | Name des Rücknehmenden |
| `condition_out` | Text | Zustand bei der Ausgabe (Schlüssel) |
| `condition_in` | Text | Zustand bei der Rückgabe (Schlüssel) |
| `note` | Text | Notiz |
| `confirmed_at` | Zeit | Zeitpunkt, an dem der Empfänger den Empfang in der App bestätigt hat |
| `confirmed_terms` | Text | Kopie der Leihbedingungen, die bestätigt wurden |
| `created_at` | Zeit | Zeitpunkt, an dem die Ausleihe angelegt wurde |

### loan_terms

Die Leihbedingungen der Gruppe, ein Text je Bereich.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Eintrags |
| `scope` | Text | Bereich (`noten`, `inventar.instrument` …) |
| `text` | Text | Text der Bedingungen |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |
| `updated_by_id` | ID | ID des Benutzers, der zuletzt geändert hat |
| `updated_by_name` | Text | Name dieses Benutzers |

### object_links

Die Kurzlinks der Objekte (QR-Codes auf gedruckten Etiketten). Der Code ist Teil der gedruckten Adresse `/l/<code>`, kein Geheimnis und gibt keine Rechte.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Kurzlinks |
| `code` | Text | Code des Kurzlinks |
| `kind` | Text | Art des Objekts (`<modul>.<objekt>`) |
| `object_id` | ID | ID des Objekts |
| `created_at` | Zeit | Zeitpunkt, an dem der Kurzlink entstand |

### value_lists

Die Listen, aus denen die Gruppe Werte wählt (Hersteller, Modelle, Standorte, Shops, Kreise), eine Zeile je Wert.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | Zusammengesetzt aus `<list_id>:<position>` |
| `list_id` | ID | ID der Liste |
| `kind` | Text | Art der Liste (`manufacturer`, `model`, `location`, `shop`, `circle`) |
| `scope` | Text | Geltungsbereich: leer für die ganze Gruppe, sonst der Bereich (bei Modellen `<bereich>/<hersteller>`) |
| `position` | Zahl | Stelle in der Liste, ab 1 |
| `value` | Text | Der Wert |

### role_audit

Wer wann welche Rolle oder Zuordnung geändert hat, ältestes zuerst.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Eintrags |
| `at` | Zeit | Zeitpunkt der Änderung |
| `actor_id` | ID | ID des Benutzers, der geändert hat |
| `actor_name` | Text | Name dieses Benutzers |
| `action` | Text | Art der Änderung |
| `subject` | Text | Rolle oder Mitglied, das betroffen ist |
| `detail` | Text | Einzelheiten als Text, nur in älteren Einträgen |
| `detail_data` | Text | Einzelheiten als JSON (Rollennamen, Rechte) |
| `origin` | Text | Herkunft: `web`, `app` oder `assistant` (KI-Assistent über den MCP-Server); leer bei automatischen Änderungen und bei Einträgen aus der Zeit vor #1458 |

### slug_aliases

Frühere Kurznamen der Gruppe; alte Adressen leiten auf den aktuellen weiter.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des früheren Kurznamens |
| `slug` | Text | Früherer Kurzname in Adressen (`/g/<slug>`) |
| `created_at` | Zeit | Zeitpunkt, an dem der Kurzname durch eine Umbenennung frei wurde |

### addresses

Das Adressbuch der Gruppe: andere Vereine, Firmen und Stellen, an die sie schreibt (#1435).

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `name` | Text | Verein oder Name |
| `contact_person` | Text | Ansprechperson |
| `address` | Text | Straße, Postleitzahl und Ort als Zeilen |
| `email` | Text | E-Mail-Adresse |
| `salutation` | Text | Anrede als ganze Zeile |
| `note` | Text | Notiz, steht nie im Schreiben |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

## Noten

Arbeitsmappe `noten.xlsx`. Das Modul exportiert alles, was das Notenarchiv speichert. Nicht dabei sind die Download-Aufträge für Mappen (`FolderExport`, kurzlebige Kopien dessen, was die Tabellen schon enthalten) und die Löschmarken des Offline-Abgleichs (`SyncDeletion`, reine Buchführung). Der öffentliche Freigabelink einer Setlist ist ein Geheimnis und wird nicht exportiert, nur ob er eingerichtet ist und bis wann er gilt. Werke des Kontos, zu denen die Gruppe keinen Notensatz hat, werden nicht exportiert. Die PDFs der Stimmen und die Belege liegen unter `files/<Gruppe>/<Notensatz>/`, die Tabellen nennen ihren Pfad im Archiv.

### pieces

Die Werke, auf die sich die Notensätze der Gruppe beziehen, je Werk eine Zeile. Werke anderer Gruppen des Kontos fehlen.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Werks |
| `title` | Text | Titel |
| `composer` | Text | Komponist |
| `arranger` | Text | Arrangeur |
| `publisher` | Text | Verlag |
| `genre` | Text | Genre |
| `gema_work_number` | Text | GEMA-Werknummer |
| `duration_seconds` | Zahl | Dauer in Sekunden |
| `difficulty` | Text | Schwierigkeit |
| `tags` | Text | Schlagworte, durch Semikolon getrennt |
| `tempo_bpm` | Zahl | Tempo in Schlägen pro Minute |
| `time_signature` | Text | Taktart (`6/8`) |
| `musical_key` | Text | Tonart als Kürzel (`Eb`, `F#m`) |
| `musical_key_name` | Text | Tonart ausgeschrieben (`Es-Dur`) |
| `is_reference` | ja/nein | Das Werk stammt aus dem Referenzkatalog des Betreibers, nicht aus dem Konto |

### score_sets

Die Notensätze der Gruppe mit Kaufdaten und Beleg.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Notensatzes |
| `piece_id` | ID | ID des Werks (`pieces`) |
| `piece_title` | Text | Titel des Werks |
| `archive_number` | Text | Archivnummer |
| `storage_location` | Text | Lagerort der Papiernoten |
| `status` | Text | Vollständigkeit (`complete`, `incomplete`, `missing`) |
| `file_count` | Zahl | Anzahl der Dateien (`score_files`) |
| `purchase_date` | Datum | Kaufdatum |
| `purchase_shop` | Text | Shop oder Verlag, bei dem gekauft wurde |
| `invoice_number` | Text | Rechnungsnummer |
| `purchase_cost` | Dezimalzahl | Kosten in Euro |
| `receipt_filename` | Text | Dateiname des Belegs |
| `receipt_content_type` | Text | Dateityp des Belegs |
| `receipt_size_bytes` | Zahl | Größe des Belegs in Byte |
| `receipt_file` | Text | Pfad des Belegs im Archiv (`files/<Gruppe>/<Notensatz>/beleg-<Name>`) |
| `publisher_url` | Text | Webseite des Verlags zur Ausgabe |
| `recording_url` | Text | Webadresse einer Aufnahme |
| `created_at` | Zeit | Wann der Notensatz angelegt wurde |

### score_set_lineup

Die erwartete Besetzung eines Notensatzes: je Instrument und Stimmung eine Zeile mit den Stimmen, die vorhanden sein sollen.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `score_set_id` | ID | ID des Notensatzes |
| `score_set_title` | Text | Titel des Werks |
| `instrument_id` | ID | ID des Instruments |
| `instrument_name` | Text | Name des Instruments |
| `tuning` | Text | Stimmung (`B`, `Es`), leer ohne |
| `parts` | Text | Erwartete Stimmen (`1; 2; Solo`), leer für eine Stimme |

### score_files

Die Dateien eines Notensatzes, je PDF eine Zeile: Stimmen, Partituren und Sonstiges.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Datei |
| `score_set_id` | ID | ID des Notensatzes |
| `score_set_title` | Text | Titel des Werks |
| `role` | Text | Art der Datei (`score`, `part`, `other`) |
| `instrument_id` | ID | ID des Instruments, leer für Sonstiges |
| `instrument_name` | Text | Name des Instruments |
| `tuning` | Text | Stimmung |
| `part` | Text | Stimme (`1`, `Solo`) |
| `label` | Text | Bezeichnung, wie die Oberfläche sie zeigt (`Klarinette in B 2`) |
| `page_count` | Zahl | Anzahl der Seiten |
| `size_bytes` | Zahl | Größe in Byte |
| `sha256` | Text | Prüfsumme der Datei |
| `uploaded_by_id` | ID | ID des Benutzers, der die Datei hochgeladen hat |
| `uploaded_by_name` | Text | Name dieses Benutzers |
| `created_at` | Zeit | Wann die Datei hochgeladen wurde |
| `file` | Text | Pfad der Datei im Archiv (`files/<Gruppe>/<Notensatz>/<Stimme>.pdf`) |

### score_set_comments

Die Anmerkungen zu den Notensätzen (zum Beispiel, welche Stimme fehlt), älteste zuerst.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Anmerkung |
| `score_set_id` | ID | ID des Notensatzes |
| `score_set_title` | Text | Titel des Werks |
| `author_id` | ID | ID des Benutzers, der sie geschrieben hat |
| `author_name` | Text | Name dieses Benutzers |
| `body` | Text | Text der Anmerkung |
| `created_at` | Zeit | Wann sie geschrieben wurde |

### setlist_types

Die Typen, die eine Setlist haben kann (Konzert, Probe, Umzug oder eigene), in der Reihenfolge der Gruppe.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Typs |
| `name` | Text | Name |
| `position` | Zahl | Stelle in der Liste, ab 0 |
| `setlist_count` | Zahl | Wie viele Setlists diesen Typ haben |
| `created_at` | Zeit | Wann der Typ angelegt wurde |

### setlists

Die Setlists der Gruppe und die Mappen des Repertoires (`kind` = `repertoire`).

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Setlist |
| `name` | Text | Name |
| `kind` | Text | Art (`event` für einen Auftritt oder eine Probe, `repertoire` für eine Mappe) |
| `type_id` | ID | ID des Typs (`setlist_types`), leer bei Mappen |
| `type_name` | Text | Name des Typs, z. B. Konzert, leer bei Mappen |
| `event_date` | Datum | Datum des Auftritts oder der Probe, leer bei Mappen |
| `location` | Text | Ort |
| `status` | Text | `planned` oder `played` |
| `sort_mode` | Text | Sortierung der Stücke (`manual`, `alphabetical`) |
| `entry_count` | Zahl | Anzahl der Einträge (`setlist_entries`) |
| `played_at` | Zeit | Wann die Setlist als gespielt abgeschlossen wurde |
| `played_snapshot` | Text | Stand der Liste beim Abschluss als JSON |
| `share_active` | ja/nein | Ein öffentlicher Freigabelink ist eingerichtet (der Link selbst nicht) |
| `share_expires_at` | Zeit | Bis wann der Freigabelink gilt |
| `share_show_recordings` | ja/nein | Der Freigabelink zeigt auch die Aufnahmen |
| `recordings` | Text | Eigene Aufnahmen des Auftritts als JSON (Liste mit `label` und `url`) |
| `created_at` | Zeit | Wann die Setlist angelegt wurde |

### setlist_entries

Die Zeilen der Setlists und Mappen in ihrer Reihenfolge: Stücke und Überschriften.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Eintrags |
| `setlist_id` | ID | ID der Setlist |
| `setlist_name` | Text | Name der Setlist |
| `position` | Zahl | Stelle in der Liste, ab 0 |
| `kind` | Text | `piece` oder `heading` |
| `score_set_id` | ID | ID des Notensatzes bei einem Stück |
| `score_set_title` | Text | Titel des Werks |
| `text` | Text | Text einer Überschrift |
| `added_at` | Zeit | Wann der Eintrag in die Liste kam |

### setlist_templates

Die gespeicherten Vorlagen für Setlists (`kind` = `event`) und Mappen (`kind` = `repertoire`).

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Vorlage |
| `name` | Text | Name, je Art eindeutig |
| `kind` | Text | `event` für eine Setlist-Vorlage, `repertoire` für eine Mappen-Vorlage |
| `entry_count` | Zahl | Anzahl der Einträge (`setlist_template_entries`) |
| `created_at` | Zeit | Wann die Vorlage angelegt wurde |

### setlist_template_entries

Die Zeilen der Vorlagen in ihrer Reihenfolge: Stücke und Überschriften.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Eintrags |
| `template_id` | ID | ID der Vorlage |
| `template_name` | Text | Name der Vorlage |
| `position` | Zahl | Stelle in der Liste, ab 0 |
| `kind` | Text | `piece` oder `heading` |
| `score_set_id` | ID | ID des Notensatzes bei einem Stück, leer, wenn er gelöscht wurde |
| `score_set_title` | Text | Titel des Werks beim Speichern der Vorlage |
| `text` | Text | Text einer Überschrift |

### part_requests

Die fehlenden Noten (#1467): welche Stimme jemand auf Papier braucht und wie weit sie ist.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Anfrage |
| `membership_id` | ID | ID der Mitgliedschaft, leer bei jemandem ohne Konto |
| `person_name` | Text | Wer die Noten braucht |
| `score_set_id` | ID | ID des Notensatzes, leer bei einem Stück, das nicht (mehr) im Archiv steht |
| `title` | Text | Titel des Stücks |
| `instrument_id` | ID | ID des Instruments |
| `instrument_name` | Text | Name des Instruments |
| `tuning` | Text | Stimmung |
| `part` | Text | Stimmbezeichnung |
| `reason` | Text | `lost` (verloren), `no_printer` (kann nicht selbst drucken), `never_received` (nie bekommen) oder `other` |
| `note` | Text | Bemerkung für den Notenwart |
| `status` | Text | `open`, `ready` (liegt bereit), `handed_over` (übergeben) oder `declined` (abgelehnt) |
| `answer` | Text | Nachricht des Notenwarts |
| `created_by_id` | ID | ID des Benutzers, der sie eingetragen hat |
| `created_by_name` | Text | Name dieses Benutzers |
| `created_at` | Zeit | Wann angefragt |
| `status_at` | Zeit | Seit wann der Status gilt |

## Import

Arbeitsmappe `import.xlsx`. Das Modul speichert die hochgeladenen PDFs des Import-Assistenten, bis sie bestätigt oder nach der Aufbewahrungsfrist gelöscht werden. Die PDFs liegen unter `files/<Gruppe>/import/<ID8>-<Name>`, mit den ersten acht Zeichen der Auftrags-ID vor dem Dateinamen. Nicht exportiert sind reine Betriebsangaben der Verarbeitung (`heartbeat_at`, `stored_name` des Uploads).

### import_jobs

Die Importaufträge der Gruppe, je hochgeladenem PDF eine Zeile.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Auftrags |
| `filename` | Text | Dateiname des Uploads |
| `sha256` | Text | Prüfsumme der Datei |
| `size_bytes` | Zahl | Größe in Byte |
| `page_count` | Zahl | Anzahl der Seiten |
| `status` | Text | Stand des Auftrags (`queued`, `running`, `done`, `failed`) |
| `progress` | Zahl | Fortschritt in Prozent |
| `message` | Text | Meldung, zum Beispiel der Grund eines Fehlschlags |
| `attempts` | Zahl | Zahl der Versuche |
| `created_by_id` | ID | ID des Benutzers, der hochgeladen hat |
| `created_by_name` | Text | Name dieses Benutzers |
| `created_at` | Zeit | Wann hochgeladen wurde |
| `started_at` | Zeit | Wann die Verarbeitung begann |
| `finished_at` | Zeit | Wann sie endete |
| `suggested_title` | Text | Vorgeschlagener Titel |
| `suggested_composer` | Text | Vorgeschlagener Komponist |
| `suggested_arranger` | Text | Vorgeschlagener Arrangeur |
| `suggestion_confidence` | Dezimalzahl | Sicherheit des Vorschlags, 0 bis 1 |
| `suggested_piece_id` | ID | Werk-ID des Kontokatalogs, nicht unbedingt in `pieces` (dort stehen nur Werke mit Notensatz dieser Gruppe) |
| `suggested_piece_title` | Text | Titel dieses Werks, damit die Zeile auch ohne `pieces` lesbar bleibt |
| `target_score_set_id` | ID | ID des Notensatzes, der beim Upload gewählt wurde |
| `target_score_set_title` | Text | Titel des Werks dieses Notensatzes |
| `source_metadata` | Text | Angaben, die forScore zum PDF gespeichert hat, als JSON |
| `setlist_id` | ID | ID der Entwurfs-Setlist des forScore-Uploads |
| `setlist_name` | Text | Name dieser Setlist |
| `setlist_placeholder` | Text | Text des Platzhalters in der Setlist |
| `file` | Text | Pfad des PDFs im Archiv (`files/<Gruppe>/import/<Name>`) |

### import_pages

Der Kopftext, den die Texterkennung auf jeder Seite eines Auftrags fand.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Seite |
| `job_id` | ID | ID des Auftrags |
| `job_filename` | Text | Dateiname des Auftrags |
| `page_number` | Zahl | Seitenzahl, ab 1 |
| `header_text` | Text | Erkannter Text am Seitenkopf |
| `source` | Text | Herkunft des Textes (`text` Textebene, `ocr` Texterkennung, `none` nichts lesbar) |
| `rotation` | Zahl | Drehung in Grad, mit der die Seite lesbar wurde |

### import_parts

Die Stimmen, die die Zuordnung in einem Auftrag erkannt hat.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Stimme |
| `job_id` | ID | ID des Auftrags |
| `job_filename` | Text | Dateiname des Auftrags |
| `position` | Zahl | Reihenfolge der Stimmen im PDF |
| `instrument_id` | ID | ID des erkannten Instruments |
| `instrument_name` | Text | Name des Instruments |
| `tuning` | Text | Stimmung |
| `part` | Text | Stimme (`1`, `Solo`) |
| `pages` | Text | Seiten der Stimme im PDF, durch Semikolon getrennt |
| `confidence` | Dezimalzahl | Sicherheit der Erkennung, 0 bis 1 |
| `uncertain` | ja/nein | Die Erkennung ist unsicher und braucht eine Prüfung |
| `vision_suggested` | ja/nein | Das Instrument stammt von der Bilderkennung |

## Inventar

Arbeitsmappe `inventar.xlsx`. Nur vorhanden, wenn das Modul eingeschaltet ist. Der Export enthält die eigenen Gegenstände der Gruppe, auch ausgesonderte, mit allen Angaben einschließlich der Anschaffungs- und Wiederbeschaffungswerte. Gegenstände, die andere Gruppen dieser Gruppe freigegeben haben, stehen im Export ihrer Besitzerin. Ausleihen, Verlauf (Protokoll), Kurzlinks und Wertelisten (Hersteller, Modelle, Standorte, Shops) stehen im Teil `allgemein`, die Abgleichszeilen der App für den Offline-Betrieb sind kein Datenbestand und fehlen. Bewusst nicht exportiert sind außerdem bei den Gegenständen `receipt_*` (ungenutzt, Belege sind Dateien mit `purchase_receipt`) und `change_seq` (Zähler des Abgleichs) sowie bei den Dateien `stored_name`, `preview_stored_name` und `preview_size_bytes` (interne Namen und Größen der Kopien).

### categories

Die Kategorien der Bereiche, in Reihenfolge ihres Bereichs.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Kategorie |
| `area` | Text | Schlüssel des Bereichs (`instrument`, `clothing`, `office`, `technology`, `event`, `other`) |
| `area_name` | Text | Name des Bereichs |
| `name` | Text | Name der Kategorie |
| `number_prefix` | Text | Präfix neuer Inventarnummern in dieser Kategorie |
| `position` | Zahl | Stelle in der Liste des Bereichs |
| `check_interval_months` | Zahl | Standardabstand zwischen zwei Prüfungen in Monaten |
| `check_kinds` | Text | Erlaubte Prüfarten, durch `; ` getrennt |
| `check_intervals` | Text | Erlaubte Prüfabstände in Monaten, durch `; ` getrennt |
| `size_options` | Text | Größen, in denen die Gegenstände kommen, in dieser Reihenfolge, durch `; ` getrennt |
| `free_fields` | Text | Felder, für die auch Werte außerhalb der Liste erlaubt sind, durch `; ` getrennt |
| `value_options` | Text | Werte der übrigen Listenfelder (Farbe, Schnitt …) als JSON |
| `created_at` | Zeit | Zeitpunkt, an dem die Kategorie angelegt wurde |

### items

Die Gegenstände der Gruppe, eine Zeile je Gegenstand (bei Beständen je Bestand), nach Inventarnummer.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Gegenstands |
| `number` | Text | Inventarnummer, je Gruppe eindeutig |
| `name` | Text | Bezeichnung |
| `area` | Text | Schlüssel des Bereichs |
| `area_name` | Text | Name des Bereichs |
| `category_id` | ID | ID der Kategorie |
| `category_name` | Text | Name der Kategorie |
| `parent_id` | ID | ID des Hauptgegenstands, wenn der Gegenstand Teil eines Satzes ist (Koffer, Mundstück) |
| `parent_number` | Text | Inventarnummer des Hauptgegenstands |
| `parent_name` | Text | Bezeichnung des Hauptgegenstands |
| `manufacturer` | Text | Hersteller |
| `model` | Text | Modell |
| `serial_number` | Text | Seriennummer |
| `quantity` | Zahl | Anzahl bei Beständen, sonst 1 |
| `unit` | Text | Einheit der Anzahl (Stück …) |
| `condition` | Text | Zustand als Schlüssel (`new`, `very_good`, `good`, `used`, `needs_repair`, `defective`) |
| `location` | Text | Standort |
| `last_checked_on` | Datum | Tag der letzten Prüfung oder Wartung |
| `check_interval_months` | Zahl | Prüfabstand dieses Gegenstands in Monaten, vor dem der Kategorie |
| `check_kind` | Text | Art der Prüfung |
| `replacement_value` | Dezimalzahl | Wiederbeschaffungswert in Euro (Versicherung) |
| `details` | Text | Weitere Felder des Bereichs als JSON (Stimmung, Größe, Farbe, Schnitt …) |
| `instrument_id` | ID | ID des Instruments aus der gemeinsamen Liste |
| `instrument_name` | Text | Name dieses Instruments |
| `note` | Text | Bemerkungen |
| `retired_on` | Datum | Tag der Aussonderung, leer für Gegenstände im Bestand |
| `retired_reason` | Text | Grund der Aussonderung |
| `purchase_date` | Datum | Anschaffungsdatum |
| `purchase_shop` | Text | Händler |
| `invoice_number` | Text | Rechnungsnummer |
| `purchase_cost` | Dezimalzahl | Anschaffungswert in Euro |
| `created_at` | Zeit | Zeitpunkt, an dem der Gegenstand angelegt wurde |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### item_attachments

Die Fotos und Dokumente der Gegenstände (Handbücher, Rechnungen, Prüfberichte). Die Dateien liegen im Archiv, die Vorschaubilder nicht.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Datei |
| `item_id` | ID | ID des Gegenstands |
| `item_number` | Text | Inventarnummer des Gegenstands |
| `item_name` | Text | Bezeichnung des Gegenstands |
| `maintenance_id` | ID | ID des Wartungseintrags, zu dem die Datei gehört |
| `kind` | Text | Art: `photo` oder `document` |
| `title` | Text | Titel |
| `filename` | Text | Name der hochgeladenen Datei |
| `content_type` | Text | Dateityp (MIME) |
| `size_bytes` | Zahl | Größe in Byte |
| `sha256` | Text | Prüfsumme der Datei (SHA-256) |
| `position` | Zahl | Stelle in der Reihenfolge am Gegenstand |
| `is_cover` | ja/nein | Ob das Foto das Titelbild in Listen ist |
| `purchase_receipt` | ja/nein | Ob das Dokument der Beleg des Kaufs ist |
| `created_by_id` | ID | ID des Benutzers, der die Datei hochgeladen hat; leer, wenn er kein Mitglied dieser Gruppe ist (ausgetreten oder aus einer Partnergruppe) |
| `created_by_name` | Text | Name dieses Benutzers |
| `created_at` | Zeit | Zeitpunkt des Hochladens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |
| `file` | Text | Pfad der Datei im Archiv (`files/<Gruppe>/inventar/<ID>-<Dateiname>`), leer, wenn die gespeicherte Datei fehlt |

### maintenance

Wartungen, Reparaturen und Prüfungen der Gegenstände, dazu die Schaden- und Verlustmeldungen von Mitgliedern, ältestes zuerst.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Eintrags |
| `item_id` | ID | ID des Gegenstands |
| `item_number` | Text | Inventarnummer des Gegenstands |
| `item_name` | Text | Bezeichnung des Gegenstands |
| `kind` | Text | Art: `maintenance`, `repair` oder `inspection` |
| `status` | Text | Stand: `open`, `in_progress`, `done` oder `deferred` |
| `description` | Text | Schaden oder Arbeit |
| `reported_on` | Datum | Tag der Meldung |
| `done_on` | Datum | Tag der Erledigung |
| `result` | Text | Ergebnis |
| `provider` | Text | Werkstatt, Firma oder Person, die die Arbeit gemacht hat |
| `invoice_number` | Text | Rechnungsnummer |
| `cost` | Dezimalzahl | Kosten in Euro |
| `next_due_on` | Datum | Vereinbarter Tag der nächsten Prüfung, vor dem Abstand der Kategorie |
| `check_kind` | Text | Art der Prüfung bei Prüfungen |
| `note` | Text | Bemerkungen |
| `report_kind` | Text | Bei einer Meldung eines Mitglieds: `damage` (Schaden) oder `loss` (Verlust), sonst leer |
| `reported_by_id` | ID | Benutzer-ID des meldenden Mitglieds; leer, wenn es die Gruppe verlassen hat oder zu einer Partnergruppe gehört |
| `reported_by_name` | Text | Name dieses Mitglieds; bei einer Partnergruppe nur der Name der Gruppe |
| `report_text` | Text | Text der Meldung, wie das Mitglied ihn geschickt hat |
| `created_at` | Zeit | Zeitpunkt, an dem der Eintrag angelegt wurde |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### shares

Die Freigaben, die die Gruppe anderen Gruppen des Kontos gibt. Erhaltene Freigaben stehen im Export der freigebenden Gruppe.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Freigabe |
| `recipient_group_id` | ID | ID der Gruppe, die den Zugriff bekommt |
| `recipient_group_name` | Text | Name dieser Gruppe |
| `category_id` | ID | ID der Kategorie, auf die sich die Freigabe beschränkt; leer für das ganze Inventar |
| `category_name` | Text | Name dieser Kategorie |
| `level` | Text | Stufe: `read` (ansehen), `issue` (ausgeben) oder `write` (ändern) |
| `created_at` | Zeit | Zeitpunkt, an dem die Freigabe entstand |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### counts

Die Inventuren (Zählungen eines Bereichs oder Standorts), älteste zuerst.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Inventur |
| `area` | Text | Schlüssel des gezählten Bereichs, leer für alle Bereiche |
| `area_name` | Text | Name dieses Bereichs |
| `location` | Text | Gezählter Standort, leer für alle Standorte |
| `note` | Text | Bemerkungen |
| `started_at` | Zeit | Zeitpunkt des Beginns |
| `started_by_id` | ID | ID des Benutzers, der die Inventur begonnen hat |
| `started_by_name` | Text | Name dieses Benutzers |
| `finished_at` | Zeit | Zeitpunkt des Abschlusses, leer solange sie läuft |
| `finished_by_id` | ID | ID des Benutzers, der sie abgeschlossen hat |
| `finished_by_name` | Text | Name dieses Benutzers |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### count_entries

Die Zeilen der Inventuren, eine je Gegenstand. Nummer, Bezeichnung und Einheit sind die vom Beginn der Inventur und bleiben stehen, auch wenn der Gegenstand später gelöscht wird.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `count_id` | ID | ID der Inventur |
| `item_id` | ID | ID des Gegenstands; leer, wenn er gelöscht wurde |
| `number` | Text | Inventarnummer beim Beginn |
| `name` | Text | Bezeichnung beim Beginn |
| `unit` | Text | Einheit |
| `single` | ja/nein | Ob es ein einzelner Gegenstand ist (gefunden oder fehlt) und kein Bestand |
| `listed` | ja/nein | Ob der Gegenstand von Anfang an auf der Liste stand; „nein“ heißt, er wurde beim Zählen gefunden und ergänzt |
| `expected_quantity` | Zahl | Soll-Anzahl beim Beginn |
| `shelf_quantity` | Zahl | Soll-Anzahl eines Bestands in dem Moment, in dem er gezählt wurde (Bestand ohne ausgegebene Einheiten), sonst leer |
| `counted_quantity` | Zahl | Gezählte Anzahl, 0 heißt fehlt, leer solange nicht geprüft |
| `condition` | Text | Zustand, der beim Zählen gesehen wurde, als Schlüssel |
| `note` | Text | Bemerkung oder Maßnahme |
| `checked_at` | Zeit | Zeitpunkt der Prüfung der Zeile |
| `checked_by_id` | ID | ID des Benutzers, der die Zeile geprüft hat |
| `checked_by_name` | Text | Name dieses Benutzers |

## Ausschuss

Arbeitsmappe `ausschuss.xlsx`. Alle Tabellen beginnen mit `committee_`. Die Dokumente liegen als Dateien unter `files/<Gruppe>/ausschuss/documents/`, die PDFs verschickter Schreiben unter `files/<Gruppe>/ausschuss/letters/`, die Spalte `file` nennt ihren Pfad im Archiv (Links haben keine Datei, nur die Adresse in `url`). Vertrauliche Themen, Tagesordnungspunkte und Dokumente sind enthalten und tragen die Spalte `confidential` mit `ja`, denn der Kontoexport ist für die Besitzer des Kontos. Zeitpunkte (`created_at`, `signed_at` u. a.) stehen in der Ortszeit der Instanz, Uhrzeiten ohne Datum als Text `HH:MM`. Nicht exportiert: die Löschmerker für den Abgleich der App, die Zuordnung alter Ids in importierten Protokollen (`committee_stored_ids`, sie reist in `export.json` mit) und die Vorschaubilder der Dokumente (sie entstehen aus dem Original neu).

### committee_offices

Die Ämter des Vereins nach der Satzung, eine Zeile je Amt.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `name` | Text | Name des Amts |
| `seats_min` | Zahl | Wenigste Personen, die das Amt gleichzeitig innehaben |
| `seats_max` | Zahl | Meiste Personen, die das Amt gleichzeitig innehaben |
| `in_committee` | ja/nein | Das Amt gehört zum Ausschuss (nicht bei z. B. Kassenprüfung) |
| `appointment` | Text | Wie das Amt besetzt wird: `elected` oder `appointed` |
| `term_years` | Zahl | Dauer einer Amtszeit in Jahren |
| `is_chair` | ja/nein | Das Amt ist der Vorsitz |
| `position` | Zahl | Stelle in der Reihenfolge |
| `bylaw_ref` | Text | Fundstelle in der Satzung, wie eingegeben (`§ 8 Abs. 2`) |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_settings

Die Einstellungen des Moduls, genau eine Zeile (Standardwerte, wenn nichts gespeichert ist).

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Gruppe |
| `next_assembly_on` | Datum | Tag der nächsten Mitgliederversammlung, von Hand eingetragen |
| `hint_many_offices` | ja/nein | Hinweis anzeigen, wenn jemand viele Ämter hat |
| `hint_chair_staffing` | ja/nein | Hinweis anzeigen, wenn der Vorsitz nicht besetzt ist |
| `hint_auditor_in_committee` | ja/nein | Hinweis anzeigen, wenn Prüfende im Ausschuss sitzen |
| `sign_without_drawing` | ja/nein | Eine Unterschrift darf eine bloße Bestätigung sein |
| `sign_on_device` | ja/nein | Die Protokollführung darf die Unterschrift einer Person ohne Konto am eigenen Gerät einholen |
| `reminders_enabled` | ja/nein | Erinnerungsmail an die Zuständigen vor einer Sitzung ist eingeschaltet (Standard: aus) |
| `reminder_days_before` | Zahl | Wie viele Tage vor der Sitzung erinnert wird (1 bis 14) |
| `reminder_hour` | Zahl | Uhrzeit (Stunde, 0 bis 23, Ortszeit), zu der die Erinnerung rausgeht |
| `letter_sender` | Text | Absender über der Anschrift der Schreiben |
| `letter_footer` | Text | Fußzeile der Schreiben, eine Leerzeile beginnt die nächste Spalte |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_seats

Die Plätze des Ausschusses, eine Zeile je Person und Amtszeit; beendete Plätze bleiben als Chronik.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `office_id` | ID | ID des Amts (`committee_offices`), leer ohne Amt |
| `office_name` | Text | Name des Amts |
| `membership_id` | ID | ID der Mitgliedschaft (Person), leer bei einem Namen ohne Konto |
| `name` | Text | Name (Person): Anzeigename der Mitgliedschaft oder der eingetragene Name |
| `short_name` | Text | Spitzname, den das Protokoll verwendet |
| `function` | Text | Funktion im Ausschuss (z. B. `Kassier`) |
| `kind` | Text | Wie die Person den Platz bekam: `elected`, `appointed`, `by_election` oder `acting` |
| `elected_on` | Datum | Beginn der Amtszeit |
| `elected_until` | Datum | Ende der Amtszeit |
| `active_from` | Datum | Erster Tag im Platz |
| `active_to` | Datum | Letzter Tag im Platz, leer solange der Platz besetzt ist |
| `position` | Zahl | Stelle in der Reihenfolge |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_rubrics

Die Rubriken der Tagesordnung der Gruppe (`Vorstand`, `Finanzen`), auch archivierte.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `name` | Text | Name der Rubrik |
| `position` | Zahl | Stelle in der Reihenfolge |
| `archived` | ja/nein | Die Rubrik ist archiviert |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_rubric_responsibles

Wer für eine Rubrik zuständig ist, eine Zeile je Person. Die Zuständigen einer Rubrik gelten für alle ihre Themen.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `rubric_id` | ID | ID der Rubrik (`committee_rubrics`) |
| `rubric_name` | Text | Name der Rubrik |
| `membership_id` | ID | ID der Mitgliedschaft (Person) |
| `member_name` | Text | Name (Person): Anzeigename der Mitgliedschaft |
| `created_at` | Zeit | Zeitpunkt des Anlegens |

### committee_templates

Die Vorlagen, aus denen Sitzungen entstehen, mit den Regeln, die eine Sitzung übernimmt.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `name` | Text | Name der Vorlage |
| `title` | Text | Titel, mit dem eine Sitzung aus der Vorlage beginnt |
| `location` | Text | Ort |
| `starts_at` | Text | Beginn als `HH:MM` |
| `ends_at` | Text | Ende als `HH:MM` |
| `is_default` | ja/nein | Standardvorlage der Gruppe |
| `quorum_mode` | Text | Art der Beschlussfähigkeit: `share` (Anteil der Mitglieder) oder `any` (jeder) |
| `quorum_numerator` | Zahl | Zähler des nötigen Anteils |
| `quorum_denominator` | Zahl | Nenner des nötigen Anteils |
| `online_counts` | ja/nein | Online Teilnehmende zählen als anwesend |
| `default_majority` | Text | Mehrheit, mit der ein neuer Beschluss beginnt: `simple`, `two_thirds` oder `three_quarters` |
| `casting_vote` | ja/nein | Der Vorsitz entscheidet bei Stimmengleichheit |
| `chair_from_offices` | ja/nein | Der Vorsitz der Ämter wird als Sitzungsleitung vorgeschlagen |
| `signature_lines` | Text | Rollen der Unterschriftszeilen unter dem Protokoll (`chair`, `minutes`, `other`), durch Komma getrennt |
| `kind` | Text | `committee` (Ausschusssitzung) oder `general_assembly` (Mitgliederversammlung) |
| `notice_days` | Zahl | Tage vor der Sitzung, bis zu denen eingeladen sein muss |
| `notice_form` | Text | Form der Einladung (Freitext) |
| `motion_days` | Zahl | Tage vor der Sitzung, bis zu denen Anträge vorliegen müssen |
| `extraordinary` | ja/nein | Außerordentliche Versammlung (kürzere Fristen) |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_template_sections

Die Rubriken einer Vorlage in ihrer Reihenfolge, mit Bausteinen und Textvorgabe.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `template_id` | ID | ID der Vorlage (`committee_templates`) |
| `template_name` | Text | Name der Vorlage |
| `rubric_id` | ID | ID der Rubrik (`committee_rubrics`) |
| `rubric_name` | Text | Name der Rubrik |
| `position` | Zahl | Stelle in der Reihenfolge |
| `blocks` | Text | Bausteine der Rubrik (`appointments`, `birthdays`), durch Komma getrennt |
| `preset` | Text | Markdown, mit dem die Vorbereitung eines neuen Punktes beginnt |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_meetings

Die Sitzungen und Versammlungen mit Status, Leitung, Regeln und, nach dem Abschluss, dem Stand des Protokolls.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `title` | Text | Titel |
| `day` | Datum | Tag der Sitzung |
| `starts_at` | Text | Beginn als `HH:MM` |
| `ends_at` | Text | Ende als `HH:MM` |
| `location` | Text | Ort |
| `online_url` | Text | Adresse der Online-Teilnahme |
| `status` | Text | `planned`, `running`, `review`, `signing`, `final` oder `cancelled` |
| `chair_membership_id` | ID | ID der Mitgliedschaft (Sitzungsleitung), leer bei einem Namen ohne Konto |
| `chair_name` | Text | Name (Sitzungsleitung): Anzeigename der Mitgliedschaft oder der eingetragene Name |
| `minutes_by_membership_id` | ID | ID der Mitgliedschaft (Protokollführung), leer bei einem Namen ohne Konto |
| `minutes_by_name` | Text | Name (Protokollführung): Anzeigename der Mitgliedschaft oder der eingetragene Name |
| `template_id` | ID | ID der Vorlage (`committee_templates`), leer ohne Vorlage |
| `template_name` | Text | Name der Vorlage |
| `previous_meeting_id` | ID | ID der Sitzung davor (`committee_meetings`) |
| `previous_meeting_title` | Text | Titel der Sitzung davor |
| `imported` | ja/nein | Protokoll aus der Zeit vor Tutti übernommen |
| `published_on` | Datum | Tag, an dem die Einladung veröffentlicht wurde (Mitgliederversammlung) |
| `voters_present` | Zahl | Zahl der anwesenden Stimmberechtigten (Mitgliederversammlung) |
| `guests` | Zahl | Zahl der Gäste (Mitgliederversammlung) |
| `quorum_mode` | Text | Art der Beschlussfähigkeit: `share` (Anteil der Mitglieder) oder `any` (jeder) |
| `quorum_numerator` | Zahl | Zähler des nötigen Anteils |
| `quorum_denominator` | Zahl | Nenner des nötigen Anteils |
| `online_counts` | ja/nein | Online Teilnehmende zählen als anwesend |
| `default_majority` | Text | Mehrheit, mit der ein neuer Beschluss beginnt: `simple`, `two_thirds` oder `three_quarters` |
| `casting_vote` | ja/nein | Der Vorsitz entscheidet bei Stimmengleichheit |
| `chair_from_offices` | ja/nein | Der Vorsitz der Ämter wird als Sitzungsleitung vorgeschlagen |
| `signature_lines` | Text | Rollen der Unterschriftszeilen unter dem Protokoll (`chair`, `minutes`, `other`), durch Komma getrennt |
| `kind` | Text | `committee` (Ausschusssitzung) oder `general_assembly` (Mitgliederversammlung) |
| `notice_days` | Zahl | Tage vor der Sitzung, bis zu denen eingeladen sein muss |
| `notice_form` | Text | Form der Einladung (Freitext) |
| `motion_days` | Zahl | Tage vor der Sitzung, bis zu denen Anträge vorliegen müssen |
| `extraordinary` | ja/nein | Außerordentliche Versammlung (kürzere Fristen) |
| `finalised_at` | Zeit | Zeitpunkt des Abschlusses |
| `finalised_by_id` | ID | ID des Benutzers (Abschluss) |
| `finalised_by_name` | Text | Name des Benutzers (Abschluss) |
| `snapshot` | Text | Stand beim Abschluss (Termine, Anwesenheit, Aufgaben; Geburtstage nur in vor dem 23.12.2026 abgeschlossenen Protokollen) als JSON |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_meeting_versions

Frühere abgeschlossene Stände des Protokolls, aufbewahrt, wenn es wieder geöffnet wurde.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `meeting_id` | ID | ID der Sitzung (`committee_meetings`) |
| `meeting_title` | Text | Titel der Sitzung |
| `snapshot` | Text | Der damalige Stand als JSON |
| `snapshot_sha256` | Text | SHA-256 des Stands |
| `finalised_at` | Zeit | Zeitpunkt des damaligen Abschlusses |
| `finalised_by_id` | ID | ID des Benutzers (Abschluss) |
| `finalised_by_name` | Text | Name des Benutzers (Abschluss) |
| `reopened_at` | Zeit | Zeitpunkt des erneuten Öffnens |
| `reopened_reason` | Text | Grund des erneuten Öffnens |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_attendances

Wie eine Person an einer Sitzung teilnahm, eine Zeile je Person und Sitzung.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `meeting_id` | ID | ID der Sitzung (`committee_meetings`) |
| `meeting_title` | Text | Titel der Sitzung |
| `membership_id` | ID | ID der Mitgliedschaft (Person), leer bei einem Namen ohne Konto |
| `name` | Text | Name (Person): Anzeigename der Mitgliedschaft oder der eingetragene Name |
| `status` | Text | `expected`, `present`, `online`, `excused`, `absent` oder `guest` |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_sections

Die Rubriken in einer Sitzung, mit dem Namen, den sie beim Anlegen hatten.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `meeting_id` | ID | ID der Sitzung (`committee_meetings`) |
| `meeting_title` | Text | Titel der Sitzung |
| `rubric_id` | ID | ID der Rubrik (`committee_rubrics`), leer wenn sie gelöscht wurde |
| `name` | Text | Name der Rubrik beim Anlegen der Sitzung |
| `position` | Zahl | Stelle in der Reihenfolge |
| `blocks` | Text | Bausteine (`appointments`, `birthdays`), durch Komma getrennt |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_topics

Die Themen des Themenspeichers, die über Sitzungen hinweg leben, auch Anträge zu Mitgliederversammlungen.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `title` | Text | Titel |
| `description` | Text | Beschreibung |
| `rubric_id` | ID | ID der Rubrik (`committee_rubrics`) |
| `rubric_name` | Text | Name der Rubrik |
| `status` | Text | `requested`, `scheduled`, `deferred` oder `done` |
| `requested_by_membership_id` | ID | ID der Mitgliedschaft (angefragt von), leer bei einem Namen ohne Konto |
| `requested_by_name` | Text | Name (angefragt von): Anzeigename der Mitgliedschaft oder der eingetragene Name |
| `wanted_for` | Datum | Tag der Sitzung, für die das Thema gewünscht ist |
| `confidential` | ja/nein | Vertrauliches Thema |
| `is_motion` | ja/nein | Antrag eines Mitglieds an eine Mitgliederversammlung |
| `received_on` | Datum | Tag, an dem der Antrag einging |
| `motion_by` | Text | Wer den Antrag stellt, als Text |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_topic_responsibles

Wer für ein Thema zuständig ist, eine Zeile je Person, zusätzlich zu den Zuständigen der Rubrik. Vertrauliche Themen sind wie in `committee_topics` enthalten und stehen mit ihren Zuständigen in der Tabelle (siehe `confidential` dort).

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `topic_id` | ID | ID des Themas (`committee_topics`) |
| `topic_title` | Text | Titel des Themas |
| `membership_id` | ID | ID der Mitgliedschaft (Person) |
| `member_name` | Text | Name (Person): Anzeigename der Mitgliedschaft |
| `created_at` | Zeit | Zeitpunkt des Anlegens |

### committee_reminders_sent

Die Erinnerungsmails an die Zuständigen vor einer Sitzung, eine Zeile je Sitzung und Person. Eine Zeile ohne `sent_at` steht für eine nicht zugestellte Mail, die erneut versucht wird (höchstens 3 Versuche).

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `meeting_id` | ID | ID der Sitzung (`committee_meetings`) |
| `meeting_title` | Text | Titel der Sitzung |
| `meeting_day` | Datum | Tag der Sitzung |
| `membership_id` | ID | ID der Mitgliedschaft (Person) |
| `member_name` | Text | Name (Person): Anzeigename der Mitgliedschaft |
| `sent_at` | Zeit | Zeitpunkt des Versands, leer nach einem fehlgeschlagenen Versuch |
| `attempts` | Zahl | Zahl der Versuche, der erste eingerechnet |
| `last_attempt_at` | Zeit | Zeitpunkt des letzten Versuchs |

### committee_items

Die Punkte der Tagesordnung mit Vorbereitung und Ergebnis.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `meeting_id` | ID | ID der Sitzung (`committee_meetings`) |
| `meeting_title` | Text | Titel der Sitzung |
| `section_id` | ID | ID der Rubrik in der Sitzung (`committee_sections`) |
| `section_name` | Text | Name der Rubrik in der Sitzung |
| `topic_id` | ID | ID des Themas (`committee_topics`), leer ohne Thema |
| `topic_title` | Text | Titel des Themas |
| `title` | Text | Titel des Punktes |
| `preparation` | Text | Vor der Sitzung geschriebener Markdown-Text |
| `result` | Text | In der Sitzung ergänzter Markdown-Text |
| `outcome` | Text | `open`, `done` oder `deferred` |
| `confidential` | ja/nein | Vertraulicher Punkt (gilt auch für seine Beschlüsse, Aufgaben und Dokumente) |
| `position` | Zahl | Stelle in der Reihenfolge |
| `version` | Zahl | Zählt jede Änderung |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_decisions

Die Beschlüsse der Sitzungen, je Jahr nummeriert, mit Stimmen, Betrag und Bedingung.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `meeting_id` | ID | ID der Sitzung (`committee_meetings`) |
| `meeting_title` | Text | Titel der Sitzung |
| `item_id` | ID | ID des Tagesordnungspunkts (`committee_items`) |
| `item_title` | Text | Titel des Punktes |
| `year` | Zahl | Jahr der Sitzung |
| `number` | Zahl | Laufende Nummer im Jahr, leer bis zum Abschluss der Sitzung |
| `text` | Text | Wortlaut des Beschlusses |
| `result` | Text | `accepted` oder `rejected` |
| `votes_yes` | Zahl | Ja-Stimmen |
| `votes_no` | Zahl | Nein-Stimmen |
| `votes_abstain` | Zahl | Enthaltungen |
| `majority` | Text | Nötige Mehrheit: `simple`, `two_thirds` oder `three_quarters` |
| `casting_vote_used` | ja/nein | Der Vorsitz hat bei Stimmengleichheit entschieden |
| `casting_vote_for` | Text | Ergebnis, für das der Stichentscheid fiel (`accepted` oder `rejected`) |
| `quorate_at_decision` | ja/nein | Der Ausschuss war beschlussfähig; leer wenn unbekannt |
| `kind` | Text | `general`, `discharge` (Entlastung) oder `bylaw_change` (Satzungsänderung) |
| `discharge_body` | Text | Organ, das entlastet wird |
| `bylaw_version_id` | ID | ID des Entwurfs der neuen Fassung (`committee_bylaw_versions`) |
| `announced` | ja/nein | Die Einladung nannte die Satzungsänderung |
| `amount` | Dezimalzahl | Betrag in Euro |
| `condition` | Text | Bedingung |
| `replaced_by_id` | ID | ID des Beschlusses, der diesen ersetzt (`committee_decisions`) |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_decision_links

Objekte anderer Module (derzeit Projekte der Organisation), auf die ein Beschluss verweist.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `decision_id` | ID | ID des Beschlusses (`committee_decisions`) |
| `kind` | Text | Art des Objekts (`organisation.project`) |
| `ref_id` | ID | ID des verknüpften Objekts |
| `label` | Text | Titel des Objekts beim Verknüpfen |
| `created_by_id` | ID | ID des Benutzers (Verknüpfung) |
| `created_by_name` | Text | Name des Benutzers (Verknüpfung) |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_item_links

Objekte anderer Module (derzeit Projekte der Organisation), auf die ein Tagesordnungspunkt verweist, mit dem übernommenen Stand.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `item_id` | ID | ID des Tagesordnungspunkts (`committee_items`) |
| `item_title` | Text | Titel des Punktes |
| `kind` | Text | Art des Objekts (`organisation.project`) |
| `ref_id` | ID | ID des verknüpften Objekts |
| `label` | Text | Titel des Objekts beim Verknüpfen |
| `status_snapshot` | Text | Stand des Objekts, zum Zeitpunkt `taken_at` übernommen, als JSON |
| `taken_at` | Zeit | Zeitpunkt der Übernahme des Stands |
| `created_by_id` | ID | ID des Benutzers (Verknüpfung) |
| `created_by_name` | Text | Name des Benutzers (Verknüpfung) |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_tasks

Die Aufgaben, die aus Sitzungen entstanden sind.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `meeting_id` | ID | ID der Sitzung (`committee_meetings`) |
| `meeting_title` | Text | Titel der Sitzung |
| `item_id` | ID | ID des Tagesordnungspunkts (`committee_items`) |
| `item_title` | Text | Titel des Punktes |
| `title` | Text | Titel der Aufgabe |
| `note` | Text | Notiz |
| `due_on` | Datum | Fälligkeitstag |
| `status` | Text | `open`, `in_progress`, `done` oder `dropped` |
| `completed_at` | Zeit | Zeitpunkt der Erledigung |
| `completed_by_id` | ID | ID des Benutzers (erledigt von) |
| `completed_by_name` | Text | Name des Benutzers (erledigt von) |
| `handover_kind` | Text | Art des Objekts, an das die Aufgabe übergeben wurde (`organisation.task`) |
| `handover_id` | ID | ID des Objekts, an das die Aufgabe übergeben wurde |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_task_assignees

Wer für eine Aufgabe zuständig ist: Mitgliedschaft, Name oder Platz, eine Zeile je Zuständigem.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `task_id` | ID | ID der Aufgabe (`committee_tasks`) |
| `task_title` | Text | Titel der Aufgabe |
| `membership_id` | ID | ID der Mitgliedschaft (Person), leer bei einem Namen ohne Konto |
| `name` | Text | Name (Person): Anzeigename der Mitgliedschaft oder der eingetragene Name |
| `seat_id` | ID | ID des Platzes (`committee_seats`): die Aufgabe gehört, wer den Platz innehat |
| `seat_name` | Text | Funktion oder Name des Platzes |
| `tentative` | ja/nein | Das Fragezeichen hinter dem Namen im Protokoll |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_appointments

Die Termine und Einladungen der Gruppe, ein Datensatz für beides.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `title` | Text | Titel |
| `host` | Text | Wer einlädt, z. B. ein befreundeter Verein |
| `location` | Text | Ort |
| `starts_on` | Datum | Erster Tag |
| `ends_on` | Datum | Letzter Tag |
| `starts_at` | Text | Beginn als `HH:MM` |
| `ends_at` | Text | Ende als `HH:MM` |
| `meeting_point` | Text | Treffpunkt vor der Abfahrt |
| `meeting_at` | Text | Uhrzeit des Treffens als `HH:MM` |
| `origin` | Text | `own` (eigener Termin) oder `invitation` |
| `status` | Text | `open`, `polling`, `accepted`, `declined` oder `cancelled` |
| `reply_sent` | ja/nein | Die Antwort auf eine Einladung wurde gesendet |
| `terms` | Text | Bedingungen: Gage, Rabatt, Gegenbesuch |
| `note` | Text | Notiz |
| `link_kind` | Text | Art des Objekts eines anderen Moduls (`organisation.project`) |
| `link_id` | ID | ID dieses Objekts |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_birthdays

Die Geburtstage, um die sich der Ausschuss kümmert: Geschenk, Ständchen, Besuch.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `name` | Text | Name der Person |
| `day` | Datum | Tag des Geburtstags |
| `age` | Zahl | Alter, das erreicht wird |
| `member_kind` | Text | `active`, `supporting` oder `honorary` |
| `gift_amount` | Dezimalzahl | Wert des Geschenks in Euro |
| `serenade` | Text | `wanted`, `unwanted` oder `unknown` |
| `visitors` | Text | Wer besucht |
| `done` | ja/nein | Erledigt |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_letters

Die Schreiben des Ausschusses, etwa Einladungen an andere Vereine. Das PDF eines verschickten Schreibens liegt unter `files/`.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `subject` | Text | Betreff |
| `salutation` | Text | Anrede für Empfänger ohne eigene |
| `body` | Text | Text (Markdown) |
| `place` | Text | Ort neben dem Datum |
| `written_on` | Datum | Datum des Schreibens |
| `closing` | Text | Gruß |
| `signer` | Text | Name unter der Unterschrift |
| `signer_role` | Text | Amt unter dem Namen |
| `link_kind` | Text | Art des Objekts eines anderen Moduls (`organisation.project`) |
| `link_id` | ID | ID dieses Objekts |
| `sent_on` | Datum | Tag, an dem es als verschickt markiert wurde; leer bei einem Entwurf |
| `size_bytes` | Zahl | Größe des abgelegten PDFs in Bytes |
| `sha256` | Text | SHA-256 des abgelegten PDFs |
| `file` | Text | Pfad des PDFs im Archiv (`files/<Gruppe>/ausschuss/letters/…`), leer bei einem Entwurf |
| `created_by_id` | ID | ID des Benutzers (Ersteller) |
| `created_by_name` | Text | Name des Benutzers (Ersteller) |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_letter_recipients

Die Empfänger der Schreiben mit der Anschrift, an die das Schreiben ging.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `letter_id` | ID | ID des Schreibens (`committee_letters`) |
| `letter_subject` | Text | Betreff des Schreibens |
| `position` | Zahl | Platz in der Liste |
| `address_id` | ID | ID im Adressbuch (`addresses` im Teil „Allgemein“), leer bei eigenen Angaben |
| `name` | Text | Verein oder Name |
| `contact_person` | Text | Ansprechperson |
| `address` | Text | Straße, Postleitzahl und Ort als Zeilen |
| `email` | Text | E-Mail-Adresse |
| `salutation` | Text | Anrede als ganze Zeile |
| `page_count` | Zahl | Seiten dieses Empfängers im abgelegten PDF |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_letter_templates

Die Vorlagen der Schreiben, mit Platzhaltern wie `{projekt}`.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `name` | Text | Name |
| `subject` | Text | Betreff |
| `salutation` | Text | Anrede |
| `body` | Text | Text (Markdown) |
| `closing` | Text | Gruß |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_documents

Dokumente, Fotos und Links einer Sitzung, auch eines Punktes; Dateien liegen unter `files/`.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `meeting_id` | ID | ID der Sitzung (`committee_meetings`) |
| `meeting_title` | Text | Titel der Sitzung |
| `item_id` | ID | ID des Tagesordnungspunkts (`committee_items`), leer bei einem Dokument der Sitzung |
| `item_title` | Text | Titel des Punktes |
| `kind` | Text | `photo` oder `document` |
| `title` | Text | Titel |
| `url` | Text | Adresse eines Links; ein Link hat keine Datei |
| `filename` | Text | Ursprünglicher Dateiname |
| `content_type` | Text | MIME-Typ |
| `size_bytes` | Zahl | Größe der Datei in Bytes |
| `sha256` | Text | SHA-256 der Datei |
| `confidential` | ja/nein | Vertrauliches Dokument |
| `file` | Text | Pfad der Datei im Archiv (`files/<Gruppe>/ausschuss/…`), leer bei einem Link |
| `created_by_id` | ID | ID des Benutzers (Ersteller) |
| `created_by_name` | Text | Name des Benutzers (Ersteller) |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_signatures

Die Unterschriften unter den Protokollen, auch widerrufene. Das Bild einer gezeichneten Unterschrift steht als Pfaddaten (SVG).

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `meeting_id` | ID | ID der Sitzung (`committee_meetings`) |
| `meeting_title` | Text | Titel der Sitzung |
| `role` | Text | `chair`, `minutes` oder `other` |
| `role_label` | Text | Gedruckter Text bei der Rolle `other` (z. B. `Kassenprüfer`) |
| `membership_id` | ID | ID der Mitgliedschaft (Person), leer bei einem Namen ohne Konto |
| `name` | Text | Name (Person): Anzeigename der Mitgliedschaft oder der eingetragene Name |
| `signed_by_id` | ID | ID des Benutzers (Unterschrift mit eigenem Konto) |
| `signed_by_name` | Text | Name des Benutzers (Unterschrift mit eigenem Konto) |
| `on_device_of_id` | ID | ID des Benutzers (Konto des Geräts) |
| `on_device_of_name` | Text | Name des Benutzers (Konto des Geräts) |
| `on_device_name` | Text | Name der Person, an deren Gerät unterschrieben wurde |
| `kind` | Text | `drawn` (gezeichnet) oder `confirmed` (bestätigt) |
| `drawing` | Text | Pfaddaten der gezeichneten Unterschrift |
| `snapshot_sha256` | Text | SHA-256 des Protokollstands, der unterschrieben wurde |
| `signer_name` | Text | Name der Person beim Unterschreiben, bleibt nach einem Austritt |
| `signer_membership_ref` | Text | ID der Mitgliedschaft beim Unterschreiben, bleibt nach einem Austritt |
| `signer_account_ref` | Text | ID des Kontos beim Unterschreiben, leer bei einer Unterschrift am Gerät |
| `device_account_ref` | Text | ID des Kontos, an dessen Gerät unterschrieben wurde |
| `fields_sha256` | Text | SHA-256 über die unveränderlichen Felder der Unterschrift |
| `signed_at` | Zeit | Zeitpunkt der Unterschrift |
| `revoked_at` | Zeit | Zeitpunkt des Widerrufs, leer solange gültig |
| `revoked_reason` | Text | Grund des Widerrufs |
| `meeting_version_id` | ID | ID des früheren Stands (`committee_meeting_versions`), zu dem eine widerrufene Unterschrift gehört |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_bylaws

Die Regelwerke des Vereins (Satzung, Geschäftsordnung, Jugend- und Beitragsordnung); der Text steht in den Fassungen.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `kind` | Text | `statute`, `procedure`, `youth`, `fees` oder `other` |
| `title` | Text | Titel |
| `sort` | Zahl | Stelle in der Reihenfolge |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_bylaw_versions

Die Fassungen eines Regelwerks: Entwurf, beschlossen, in Kraft oder abgelöst.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `bylaw_id` | ID | ID des Regelwerks (`committee_bylaws`) |
| `bylaw_title` | Text | Titel des Regelwerks |
| `status` | Text | `draft`, `adopted`, `in_force` oder `superseded` |
| `label` | Text | Name der Fassung (z. B. `Fassung 2026`) |
| `adopted_on` | Datum | Tag des Beschlusses |
| `adopted_by` | Text | Organ, das beschlossen hat (Freitext) |
| `in_force_from` | Datum | Tag des Inkrafttretens |
| `decision_id` | ID | ID des Beschlusses, der die Fassung beschloss (`committee_decisions`) |
| `based_on_id` | ID | ID der Fassung, aus der diese kopiert wurde (`committee_bylaw_versions`) |
| `created_by_id` | ID | ID des Benutzers (Ersteller) |
| `created_by_name` | Text | Name des Benutzers (Ersteller) |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_bylaw_sections

Die Paragrafen einer Fassung mit Nummer (`8`, `8a`) und Überschrift.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `version_id` | ID | ID der Fassung (`committee_bylaw_versions`) |
| `version_label` | Text | Bezeichnung der Fassung |
| `sort` | Zahl | Stelle in der Reihenfolge |
| `number` | Text | Nummer als Text (`8`, `8a`) |
| `heading` | Text | Überschrift |

### committee_bylaw_paragraphs

Die Absätze eines Paragrafen als eingeschränktes Markdown.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `section_id` | ID | ID des Paragrafen (`committee_bylaw_sections`) |
| `section_number` | Text | Nummer des Paragrafen |
| `sort` | Zahl | Stelle in der Reihenfolge |
| `number` | Text | Nummer des Absatzes |
| `text` | Text | Text als Markdown |

### committee_elections

Das Ergebnis je Wahl einer Mitgliederversammlung: ein Platz eines Amts.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `meeting_id` | ID | ID der Versammlung (`committee_meetings`) |
| `meeting_title` | Text | Titel der Versammlung |
| `office_id` | ID | ID des Amts (`committee_offices`) |
| `office_name` | Text | Name des Amts, wie das Protokoll ihn zeigt |
| `seat_id` | ID | ID des Platzes des Vorgängers (`committee_seats`) |
| `position` | Zahl | Stelle in der Reihenfolge |
| `by_election` | ja/nein | Wahl zur vorzeitigen Besetzung |
| `term_starts_on` | Datum | Beginn der Amtszeit, leer ist der Tag der Versammlung |
| `accepted` | ja/nein | Die gewählte Person nimmt die Wahl an; leer solange offen |
| `adopted_seat_id` | ID | ID des neuen Platzes, der aus dem Ergebnis entstand (`committee_seats`) |
| `adopted_at` | Zeit | Zeitpunkt der Übernahme des Ergebnisses |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### committee_election_candidates

Die Kandidatinnen und Kandidaten einer Wahl mit ihren Stimmen.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `election_id` | ID | ID der Wahl (`committee_elections`) |
| `office_name` | Text | Name des Amts der Wahl |
| `membership_id` | ID | ID der Mitgliedschaft (Person), leer bei einem Namen ohne Konto |
| `name` | Text | Name (Person): Anzeigename der Mitgliedschaft oder der eingetragene Name |
| `votes` | Zahl | Stimmen |
| `elected` | ja/nein | Gewählt |
| `position` | Zahl | Stelle in der Reihenfolge |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

## Organisation

Arbeitsmappe `organisation.xlsx`.

Alle Tabellen beginnen mit `org_`. Die Dateien der Dokumente und Bilder liegen unter `files/<Gruppe>/organisation/`, Spalten, die auf eine Datei verweisen, nennen ihren Pfad im Archiv. Uhrzeiten ohne Datum (`start_time`, `starts_at`) stehen als Text `HH:MM`. Nicht exportiert: die Löschmerker für den Abgleich der App und die Vorschaubilder.

### org_projects

Die Projekte und Veranstaltungen der Gruppe, eine Zeile je Projekt.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Projekts |
| `name` | Text | Name des Projekts |
| `kind` | Text | Art: `event` (mit Veranstaltungstag) oder `project` |
| `description` | Text | Beschreibung |
| `location` | Text | Ort |
| `starts_on` | Datum | Erster Tag der Planung |
| `ends_on` | Datum | Letzter Tag der Planung (Nachbereitung) |
| `event_starts_on` | Datum | Erster Tag der Veranstaltung |
| `event_ends_on` | Datum | Letzter Tag der Veranstaltung |
| `status` | Text | `draft`, `planning`, `running`, `done` oder `cancelled` |
| `closed_on` | Datum | Tag, an dem das Projekt beendet oder abgesagt wurde |
| `lead_membership_id` | ID | ID der Mitgliedschaft der Projektleitung, leer bei einem eingetippten Namen |
| `lead_name` | Text | Name der Projektleitung |
| `lead_role` | Text | Funktion der Leitung, wie die Vorlage sie nennt |
| `origin_project_id` | ID | ID des Vorgängerprojekts, aus dem es kopiert wurde |
| `origin_project_name` | Text | Name des Vorgängerprojekts, aus dem es kopiert wurde |
| `origin_template_id` | ID | ID der Vorlage, aus der es entstand |
| `origin_template_name` | Text | Name der Vorlage, aus der es entstand |
| `review` | Text | Rückblick nach der Veranstaltung |
| `review_updated_at` | Zeit | Zeitpunkt der letzten Änderung des Rückblicks |
| `review_updated_by_id` | ID | ID des Benutzers, der den Rückblick zuletzt geändert hat |
| `review_updated_by_name` | Text | Name des Benutzers, der den Rückblick zuletzt geändert hat |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_packages

Die Arbeitspakete der Projekte.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Arbeitspakets |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `name` | Text | Name des Arbeitspakets |
| `description` | Text | Beschreibung |
| `position` | Zahl | Platz in der Reihenfolge |
| `assignee_membership_id` | ID | ID der Mitgliedschaft der zuständigen Person, leer bei einem eingetippten Namen |
| `assignee_name` | Text | Name der zuständigen Person (Mitglied oder eingetippt) |
| `assignee_role` | Text | Funktion, wie sie die Vorlage nennt (`Kasse`) |
| `starts_on` | Datum | Erster Tag |
| `ends_on` | Datum | Letzter Tag |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_tasks

Die Aufgaben der Projekte.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Aufgabe |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `package_id` | ID | ID des Arbeitspakets |
| `package_name` | Text | Name des Arbeitspakets |
| `title` | Text | Titel der Aufgabe |
| `description` | Text | Beschreibung |
| `position` | Zahl | Platz in der Reihenfolge |
| `assignee_membership_id` | ID | ID der Mitgliedschaft der zuständigen Person, leer bei einem eingetippten Namen |
| `assignee_name` | Text | Name der zuständigen Person (Mitglied oder eingetippt) |
| `assignee_role` | Text | Funktion, wie sie die Vorlage nennt (`Kasse`) |
| `starts_on` | Datum | Erster Tag |
| `start_time` | Text | Uhrzeit des Beginns (`HH:MM`) |
| `due_on` | Datum | Tag, bis zu dem die Aufgabe fertig sein soll |
| `due_time` | Text | Uhrzeit der Frist (`HH:MM`) |
| `status` | Text | `open`, `in_progress`, `done` oder `dropped` |
| `priority` | Text | `low`, `normal` oder `high` |
| `completed_at` | Zeit | Zeitpunkt, an dem die Aufgabe erledigt wurde |
| `completed_by_id` | ID | ID des Benutzers, der sie erledigt hat |
| `completed_by_name` | Text | Name des Benutzers, der sie erledigt hat |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_milestones

Die Meilensteine der Projekte.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Meilensteins |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `package_id` | ID | ID des Arbeitspakets |
| `package_name` | Text | Name des Arbeitspakets |
| `name` | Text | Name des Meilensteins |
| `due_on` | Datum | Tag des Meilensteins |
| `due_time` | Text | Uhrzeit (`HH:MM`) |
| `reached_on` | Datum | Tag, an dem er erreicht wurde |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_dependencies

Abhängigkeiten zwischen Aufgaben und Meilensteinen: Das wartende Ende ist eine Aufgabe oder ein Meilenstein, ebenso der Vorgänger.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Abhängigkeit |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `task_id` | ID | ID der wartenden Aufgabe |
| `task_title` | Text | Name der wartenden Aufgabe |
| `milestone_id` | ID | ID des wartenden Meilensteins |
| `milestone_name` | Text | Name des wartenden Meilensteins |
| `predecessor_task_id` | ID | ID der Aufgabe, auf die gewartet wird |
| `predecessor_task_title` | Text | Name der Aufgabe, auf die gewartet wird |
| `predecessor_milestone_id` | ID | ID des Meilensteins, auf den gewartet wird |
| `predecessor_milestone_name` | Text | Name des Meilensteins, auf den gewartet wird |
| `created_at` | Zeit | Zeitpunkt des Anlegens |

### org_checklists

Die Checklisten der Projekte.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Checkliste |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `package_id` | ID | ID des Arbeitspakets |
| `package_name` | Text | Name des Arbeitspakets |
| `name` | Text | Name der Checkliste |
| `position` | Zahl | Platz in der Reihenfolge |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_checklist_items

Die Punkte der Checklisten.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Punkts |
| `checklist_id` | ID | ID der Checkliste |
| `checklist_name` | Text | Name der Checkliste |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `title` | Text | Text des Punkts |
| `position` | Zahl | Platz in der Reihenfolge |
| `assignee_membership_id` | ID | ID der Mitgliedschaft der zuständigen Person, leer bei einem eingetippten Namen |
| `assignee_name` | Text | Name der zuständigen Person (Mitglied oder eingetippt) |
| `assignee_role` | Text | Funktion, wie sie die Vorlage nennt (`Kasse`) |
| `at_time` | Text | Uhrzeit des Punkts (`HH:MM`) |
| `checked_at` | Zeit | Zeitpunkt des Abhakens, leer für offen |
| `checked_by_id` | ID | ID des Benutzers, der abgehakt hat |
| `checked_by_name` | Text | Name des Benutzers, der abgehakt hat |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_notes

Die Notizen der Projekte.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Notiz |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `package_id` | ID | ID des Arbeitspakets |
| `package_name` | Text | Name des Arbeitspakets |
| `title` | Text | Titel der Notiz |
| `body` | Text | Text der Notiz (bei sehr langem Text gekürzt) |
| `noted_on` | Datum | Tag der Notiz |
| `author_id` | ID | ID des Verfassers |
| `author_name` | Text | Name des Verfassers |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_attachments

Dokumente und Fotos der Projekte. Die Dateien liegen im Archiv, die Spalte `file` nennt den Pfad. Die Vorschaubilder werden nicht exportiert, sie entstehen aus dem Original neu. Fotos zu einer Rückmeldung (`feedback_id`) sind so vertraulich wie die Rückmeldung, Belege und Abrechnungen einer Kasse (`cash_register_id`) gehören zur Kasse.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Dokuments |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `task_id` | ID | ID der Aufgabe, zu der es gehört |
| `task_title` | Text | Name der Aufgabe, zu der es gehört |
| `feedback_id` | ID | ID der Rückmeldung, zu der das Foto gehört |
| `cash_register_id` | ID | ID der Kasse, zu der der Beleg oder die Abrechnung gehört |
| `kind` | Text | Art: `document` (Dokument) oder `photo` (Foto) |
| `title` | Text | Titel |
| `filename` | Text | Name der hochgeladenen Datei |
| `content_type` | Text | Dateityp (MIME) |
| `size_bytes` | Zahl | Größe der Datei in Byte |
| `sha256` | Text | SHA-256 der Datei |
| `file` | Text | Pfad der Datei im Archiv (`files/<Gruppe>/organisation/documents/<id>-<name>`) |
| `created_by_id` | ID | ID des Benutzers, der die Datei hochgeladen hat |
| `created_by_name` | Text | Name des Benutzers, der die Datei hochgeladen hat |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_contacts

Die Kontakte der Gruppe (Lieferanten, Ämter, Vermieter).

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Kontakts |
| `name` | Text | Name des Kontakts |
| `company` | Text | Firma oder Stelle |
| `phone` | Text | Telefonnummer |
| `email` | Text | E-Mail-Adresse |
| `note` | Text | Notiz |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_contact_links

Welcher Kontakt zu welchem Projekt gehört und in welcher Rolle.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Verknüpfung |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `contact_id` | ID | ID des Kontakts |
| `contact_name` | Text | Name des Kontakts |
| `role` | Text | Rolle des Kontakts im Projekt (`Vermieter`) |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_templates

Die Vorlagen für neue Projekte.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Vorlage |
| `name` | Text | Name der Vorlage |
| `kind` | Text | Art: `event` oder `project` |
| `description` | Text | Beschreibung |
| `location` | Text | Ort |
| `event_days` | Zahl | Zahl der Tage der Veranstaltung |
| `starts_offset` | Zahl | Beginn der Planung in Tagen vor (negativ) oder nach dem ersten Veranstaltungstag |
| `ends_offset` | Zahl | Ende der Planung in Tagen vor oder nach dem ersten Veranstaltungstag |
| `lead_role` | Text | Funktion der Projektleitung |
| `source_project_id` | ID | ID des Projekts, aus dem die Vorlage gemacht wurde |
| `source_project_name` | Text | Name des Projekts, aus dem die Vorlage gemacht wurde |
| `extras` | Text | Weitere Teile der Vorlage (Dienstplan, Info-Blatt, Mitbringliste) als JSON |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_template_packages

Die Arbeitspakete der Vorlagen.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Arbeitspakets |
| `template_id` | ID | ID der Vorlage |
| `template_name` | Text | Name der Vorlage |
| `name` | Text | Name |
| `description` | Text | Beschreibung |
| `position` | Zahl | Platz in der Reihenfolge |
| `assignee_role` | Text | Funktion der zuständigen Person |
| `starts_offset` | Zahl | Beginn in Tagen vor oder nach dem Stichtag der Vorlage |
| `ends_offset` | Zahl | Ende in Tagen vor oder nach dem Stichtag |

### org_template_tasks

Die Aufgaben der Vorlagen.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Aufgabe |
| `template_id` | ID | ID der Vorlage |
| `template_name` | Text | Name der Vorlage |
| `package_id` | ID | ID des Arbeitspakets |
| `package_name` | Text | Name des Arbeitspakets |
| `title` | Text | Titel der Aufgabe |
| `description` | Text | Beschreibung |
| `position` | Zahl | Platz in der Reihenfolge |
| `assignee_role` | Text | Funktion der zuständigen Person |
| `starts_offset` | Zahl | Beginn in Tagen vor oder nach dem Stichtag |
| `start_time` | Text | Uhrzeit des Beginns (`HH:MM`) |
| `ends_offset` | Zahl | Frist in Tagen vor oder nach dem Stichtag |
| `due_time` | Text | Uhrzeit der Frist (`HH:MM`) |
| `priority` | Text | `low`, `normal` oder `high` |
| `origin` | Text | Woher der Eintrag stammt (Rückmeldung), leer bei einem eigenen |

### org_template_milestones

Die Meilensteine der Vorlagen.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Meilensteins |
| `template_id` | ID | ID der Vorlage |
| `template_name` | Text | Name der Vorlage |
| `package_id` | ID | ID des Arbeitspakets |
| `package_name` | Text | Name des Arbeitspakets |
| `name` | Text | Name |
| `due_offset` | Zahl | Tag in Tagen vor oder nach dem Stichtag |
| `due_time` | Text | Uhrzeit (`HH:MM`) |

### org_template_dependencies

Die Abhängigkeiten der Vorlagen, aufgebaut wie `org_dependencies`.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Abhängigkeit |
| `template_id` | ID | ID der Vorlage |
| `template_name` | Text | Name der Vorlage |
| `task_id` | ID | ID der wartenden Aufgabe |
| `task_title` | Text | Name der wartenden Aufgabe |
| `milestone_id` | ID | ID des wartenden Meilensteins |
| `milestone_name` | Text | Name des wartenden Meilensteins |
| `predecessor_task_id` | ID | ID der Aufgabe, auf die gewartet wird |
| `predecessor_task_title` | Text | Name der Aufgabe, auf die gewartet wird |
| `predecessor_milestone_id` | ID | ID des Meilensteins, auf den gewartet wird |
| `predecessor_milestone_name` | Text | Name des Meilensteins, auf den gewartet wird |

### org_template_checklists

Die Checklisten der Vorlagen.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Checkliste |
| `template_id` | ID | ID der Vorlage |
| `template_name` | Text | Name der Vorlage |
| `package_id` | ID | ID des Arbeitspakets |
| `package_name` | Text | Name des Arbeitspakets |
| `name` | Text | Name |
| `position` | Zahl | Platz in der Reihenfolge |

### org_template_checklist_items

Die Punkte der Checklisten der Vorlagen.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Punkts |
| `checklist_id` | ID | ID der Checkliste |
| `checklist_name` | Text | Name der Checkliste |
| `template_id` | ID | ID der Vorlage |
| `template_name` | Text | Name der Vorlage |
| `title` | Text | Text des Punkts |
| `position` | Zahl | Platz in der Reihenfolge |
| `assignee_role` | Text | Funktion der zuständigen Person |
| `at_time` | Text | Uhrzeit des Punkts (`HH:MM`) |
| `origin` | Text | Woher der Eintrag stammt (Rückmeldung), leer bei einem eigenen |

### org_people

Die Helferkartei: Personen, die bei Veranstaltungen helfen, Mitglieder oder Externe. Enthält personenbezogene Daten (Telefon, E-Mail).

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Person |
| `first_name` | Text | Vorname |
| `last_name` | Text | Nachname |
| `phone` | Text | Telefonnummer |
| `email` | Text | E-Mail-Adresse |
| `circle` | Text | Kreis, zu dem die Person gehört (`Eltern`, `Freunde`) |
| `affiliation` | Text | Zugehörigkeit (Verein, Firma) |
| `note` | Text | Notiz |
| `membership_id` | ID | ID der Mitgliedschaft, wenn die Person Mitglied ist |
| `membership_name` | Text | Name der Mitgliedschaft, wenn die Person Mitglied ist |
| `register_person_id` | ID | ID der Person in der Mitgliederkartei (`register_people`), wenn die Helferin oder der Helfer dort verknüpft ist (#721) |
| `former_register_person_id` | ID | ID der Person in der Mitgliederkartei, zu der die Karte gehörte, als ihre Mitgliedschaft endete oder ihr Konto gelöst wurde (#1152) |
| `archived` | ja/nein | Die Person ist archiviert |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_requests

Anfragen an Personen der Helferkartei, bei einem Projekt zu helfen.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Anfrage |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `person_id` | ID | ID der angefragten Person |
| `person_name` | Text | Name der angefragten Person |
| `status` | Text | `open` (noch niemand gefragt), `asked`, `yes` oder `no` |
| `requested_by_membership_id` | ID | ID der Mitgliedschaft, die angefragt hat |
| `requested_by_name` | Text | Name der Mitgliedschaft, die angefragt hat |
| `requested_on` | Datum | Tag der Anfrage |
| `note` | Text | Notiz |
| `shifts` | Zahl | Zahl der Schichten, um die gebeten wurde |
| `wishes` | Text | Wünsche der Person |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_settings

Die Einstellungen des Moduls, genau eine Zeile (Standardwerte, wenn nichts gespeichert ist).

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Gruppe |
| `helper_retention_years` | Zahl | Jahre ohne Anfrage und Einsatz, nach denen die Kartei das Löschen einer Person vorschlägt |
| `print_texts` | Text | Standardtexte der Druckblätter je Art als JSON |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_shift_days

Die Tage des Dienstplans: Aufbau, Veranstaltung oder Abbau.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Tages |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `day` | Datum | Der Tag |
| `kind` | Text | `setup`, `event` oder `teardown` |
| `title` | Text | Titel des Tages |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_shift_areas

Die Bereiche des Dienstplans (Ausschank, Küche).

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Bereichs |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `name` | Text | Name des Bereichs |
| `position` | Zahl | Platz in der Reihenfolge |
| `color` | Text | Farbe (`#rrggbb`) |
| `location` | Text | Ort des Bereichs |
| `hint` | Text | Hinweis für die Helfer |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_shifts

Die Schichten des Dienstplans.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Schicht |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `area_id` | ID | ID des Bereichs |
| `area_name` | Text | Name des Bereichs |
| `day_id` | ID | ID des Tages in `org_shift_days` |
| `day` | Datum | Der Tag der Schicht |
| `starts_at` | Text | Beginn der Schicht (`HH:MM`) |
| `ends_at` | Text | Ende der Schicht, leer bei `until_close` (`HH:MM`) |
| `until_close` | ja/nein | Die Schicht dauert bis zum Ende |
| `needed` | Zahl | Zahl der benötigten Helfer |
| `label` | Text | Bezeichnung der Schicht |
| `version` | Zahl | Zähler der Änderungen (Schutz vor gleichzeitigem Bearbeiten) |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_shift_assignments

Wer in welcher Schicht eingeteilt ist: eine Person der Kartei oder ein Platzhalter (z. B. ein befreundeter Verein).

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Einteilung |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `shift_id` | ID | ID der Schicht |
| `shift_label` | Text | Name der Schicht |
| `person_id` | ID | ID der eingeteilten Person, leer bei einem Platzhalter oder einer anonymisierten Zeile |
| `person_name` | Text | Name der eingeteilten Person, leer bei einem Platzhalter oder einer anonymisierten Zeile |
| `placeholder` | Text | Name der Gruppe, die Plätze ohne Namen füllt |
| `places` | Zahl | Zahl der Plätze, die die Zeile füllt |
| `starts_at` | Text | Abweichender Beginn, leer für den der Schicht (`HH:MM`) |
| `ends_at` | Text | Abweichendes Ende, leer für das der Schicht (`HH:MM`) |
| `tentative` | ja/nein | Die Zusage ist vorläufig |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_shift_roles

Dienste neben den Schichten: Verantwortliche eines Bereichs, wer als Erster kommt und als Letzter geht.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Dienstes |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `day_id` | ID | ID des Tages in `org_shift_days` |
| `day` | Datum | Der Tag des Dienstes |
| `area_id` | ID | ID des Bereichs, leer für die ganze Veranstaltung |
| `area_name` | Text | Name des Bereichs, leer für die ganze Veranstaltung |
| `kind` | Text | `lead`, `first` oder `last` |
| `person_id` | ID | ID der Person der Kartei |
| `person_name` | Text | Name der Person der Kartei |
| `membership_id` | ID | ID der Mitgliedschaft, wenn ein Mitglied den Dienst hat |
| `membership_name` | Text | Name der Mitgliedschaft, wenn ein Mitglied den Dienst hat |
| `role` | Text | Bezeichnung des Dienstes |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_info_sheets

Das Info-Blatt der Projekte für die Helfer, eine Zeile je Projekt mit eigenem Blatt. Die Zeile hat die ID des Projekts.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `intro` | Text | Einleitung auf der Vorderseite |
| `plan_note` | Text | Hinweis zum Einteilungsplan |
| `work_note` | Text | Hinweise zu Aufbau, Abbau und Essen |
| `closing` | Text | Dank und Absender am Ende der Vorderseite |
| `contact_name` | Text | Name der Ansprechperson für Fragen |
| `contact_phone` | Text | Telefonnummer der Ansprechperson |
| `image_id` | ID | ID des Dokuments mit dem Bild (`org_attachments`) |
| `image_title` | Text | Name des Dokuments mit dem Bild (`org_attachments`) |
| `show_setup_days` | ja/nein | Auf- und Abbautage zeigen |
| `show_team` | ja/nein | Team zeigen |
| `show_pledges` | ja/nein | Zugesagtes Mitbringen zeigen |
| `show_tentative` | ja/nein | Vorläufige Zusagen zeigen |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_info_sheet_prints

Was das Info-Blatt einer Person beim letzten Druck zeigte (für „seit dem letzten Druck geändert“).

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Eintrags |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `person_key` | Text | `p:<ID>` für eine Person der Kartei, `m:<ID>` für ein Mitglied |
| `fingerprint` | Text | Prüfsumme des gedruckten Inhalts |
| `printed_at` | Zeit | Zeitpunkt des Drucks |

### org_bring_slip_templates

Die Vorlagen der Mitbringzettel (z. B. „Kuchenspende“).

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Vorlage |
| `name` | Text | Name in den Listen |
| `title` | Text | Überschrift des Zettels |
| `body` | Text | Text des Zettels |
| `image_file` | Text | Pfad des Bildes im Archiv (`files/<Gruppe>/organisation/slip-templates/<id>-<name>`) |
| `ingredients` | Text | Zutaten als JSON |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_bring_categories

Die Kategorien der Liste zum Mitbringen eines Tages (Kuchen, Salat).

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Kategorie |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `day_id` | ID | ID des Tages in `org_shift_days` |
| `day` | Datum | Der Tag |
| `name` | Text | Name der Kategorie |
| `needed` | Zahl | Gewünschte Menge |
| `position` | Zahl | Platz in der Reihenfolge |
| `slip_template_id` | ID | ID der Vorlage des Zettels |
| `slip_template_name` | Text | Name der Vorlage des Zettels |
| `drop_off_place` | Text | Wo abgegeben wird |
| `drop_off_from` | Text | Ab wann abgegeben werden kann (`HH:MM`) |
| `next_slip_number` | Zahl | Nächste Nummer eines Zettels |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_bring_pledges

Wer was mitbringt.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zusage |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `category_id` | ID | ID der Kategorie |
| `category_name` | Text | Name der Kategorie |
| `person_id` | ID | ID der Person der Kartei |
| `person_name` | Text | Name der Person der Kartei |
| `name` | Text | Eingetippter Name, wenn keine Person der Kartei gewählt ist |
| `variety` | Text | Sorte (`Marmorkuchen`) |
| `quantity` | Zahl | Zugesagte Menge |
| `hint` | Text | Hinweis |
| `tentative` | ja/nein | Die Zusage ist vorläufig |
| `slip_numbers` | Text | Nummern der gedruckten Zettel, durch Komma getrennt |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_reservations

Vorgemerkte Gegenstände anderer Module (z. B. Inventar) für ein Projekt.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Vormerkung |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `kind` | Text | Art des Objekts (`inventar.item`) |
| `object_id` | ID | ID des vorgemerkten Objekts |
| `object_label` | Text | Name des Objekts, leer wenn es nicht mehr da ist |
| `quantity` | Zahl | Vorgemerkte Menge |
| `starts_on` | Datum | Erster Tag |
| `ends_on` | Datum | Letzter Tag |
| `note` | Text | Notiz |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_references

Verknüpfungen eines Projekts mit Objekten anderer Module (z. B. einer Setlist).

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Verknüpfung |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `kind` | Text | Art des Objekts (`noten.setlist`) |
| `object_id` | ID | ID des verknüpften Objekts |
| `object_label` | Text | Name des Objekts, leer wenn es nicht mehr da ist |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_feedback

Rückmeldungen zu einem Projekt (was lief gut, was ändern wir). Die Zeilen können vertraulich sein.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Rückmeldung |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `client_id` | ID | ID, unter der die App den Eintrag angelegt hat |
| `body` | Text | Text der Rückmeldung (bei sehr langem Text gekürzt) |
| `category` | Text | `setup`, `technology`, `catering`, `staff`, `process` oder `other` |
| `importance` | Text | `low`, `normal` oder `high` |
| `status` | Text | `new`, `adopt`, `later`, `rejected` oder `done` |
| `phase` | Text | `before`, `during` oder `after`: Phase, in der der Eintrag entstand |
| `package_id` | ID | ID des Arbeitspakets |
| `package_name` | Text | Name des Arbeitspakets |
| `task_id` | ID | ID der Aufgabe |
| `task_title` | Text | Name der Aufgabe |
| `shift_id` | ID | ID der Schicht |
| `shift_label` | Text | Name der Schicht |
| `merged_into_id` | ID | ID des Eintrags, in den dieser zusammengeführt wurde |
| `author_id` | ID | ID des Verfassers |
| `author_name` | Text | Name des Verfassers |
| `noted_at` | Zeit | Zeitpunkt der Beobachtung |
| `applied_template_id` | ID | ID der Vorlage, die geändert wurde |
| `applied_template_name` | Text | Name der Vorlage, die geändert wurde |
| `applied_at` | Zeit | Zeitpunkt, an dem die Änderung der Vorlage angewendet wurde |
| `applied_by_id` | ID | ID des Benutzers, der sie angewendet hat |
| `applied_by_name` | Text | Name des Benutzers, der sie angewendet hat |
| `applied_change` | Text | Was an der Vorlage geändert wurde, als JSON |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_cash_registers

Kassen von Veranstaltungen mit ihrem Ergebnis: Einnahmen = Gezählt − Wechselgeld + Ausgaben.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Kasse |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `name` | Text | Name der Kasse |
| `position` | Zahl | Reihenfolge im Projekt |
| `area_id` | ID | ID des Bereichs im Schichtplan |
| `area_name` | Text | Name des Bereichs |
| `money_account_id` | ID | ID des Geldkontos der Buchhaltung, auf das die Einnahmen gehen |
| `money_account_name` | Text | Name des Geldkontos |
| `status` | Text | `open` (offen) oder `closed` (abgeschlossen) |
| `start_amount` | Dezimalzahl | Wechselgeld am Anfang in Euro |
| `counted_amount` | Dezimalzahl | Abschöpfungen und Endstand zusammen in Euro |
| `expenses_amount` | Dezimalzahl | Aus der Kasse bezahlte Ausgaben in Euro |
| `income_amount` | Dezimalzahl | Einnahmen in Euro |
| `split_basis` | Text | Grundlage der Aufteilung auf mehrere Zeilen |
| `closed_at` | Zeit | Zeitpunkt des Abschlusses |
| `protocol_id` | ID | ID der gespeicherten Abrechnung in `org_attachments` |
| `version` | Zahl | Zähler, steigt mit jeder Änderung |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_cash_lines

Einnahmen-Zeilen der Kassen, etwa Speisen und Getränke.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `register_id` | ID | ID der Kasse |
| `register_name` | Text | Name der Kasse |
| `position` | Zahl | Reihenfolge in der Kasse |
| `text` | Text | Bezeichnung |
| `ledger_account_id` | ID | ID des Sachkontos |
| `ledger_account_name` | Text | Nummer und Name des Sachkontos |
| `sphere` | Text | Bereich des Vereins: `ideal`, `asset_management`, `purpose_business`, `commercial`, leer wo keiner gilt |
| `tax_key` | Text | Steuerschlüssel: `not_taxable`, `exempt`, `exempt_counting`, `small_business`, `output_reduced`, `output_standard`, `input_reduced`, `input_standard`, `reverse_charge`, `no_input_tax` |
| `amount` | Dezimalzahl | Anteil an den Einnahmen in Euro, leer vor dem Aufteilen |

### org_cash_counts

Zählungen der Kassen: Wechselgeld, Abschöpfungen und Endstand.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zählung |
| `register_id` | ID | ID der Kasse |
| `register_name` | Text | Name der Kasse |
| `kind` | Text | `float` (Wechselgeld), `skim` (Abschöpfung) oder `final` (Endstand) |
| `pieces` | Text | Anzahl je Schein und Münze als JSON, Schlüssel ist der Wert in Cent |
| `amount` | Dezimalzahl | Summe in Euro |
| `counted_at` | Zeit | Zeitpunkt der Zählung |
| `note` | Text | Notiz |
| `client_id` | ID | ID, unter der die App sie angelegt hat, leer für eine Eingabe im Web |
| `created_by_id` | ID | ID des Benutzers, der sie eingetragen hat |
| `created_by_name` | Text | Name des Benutzers, der sie eingetragen hat |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_cash_expenses

Ausgaben, die bar aus einer Kasse bezahlt wurden.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Ausgabe |
| `register_id` | ID | ID der Kasse |
| `register_name` | Text | Name der Kasse |
| `text` | Text | Bezeichnung |
| `amount` | Dezimalzahl | Betrag in Euro |
| `receipt_id` | ID | ID des Belegs in `org_attachments` |
| `client_id` | ID | ID, unter der die App sie angelegt hat, leer für eine Eingabe im Web |
| `created_by_id` | ID | ID des Benutzers, der sie eingetragen hat |
| `created_by_name` | Text | Name des Benutzers, der sie eingetragen hat |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_cash_people

Wer für eine Kasse zuständig ist (ohne `count_id`) oder eine Zählung gemacht hat.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `register_id` | ID | ID der Kasse |
| `register_name` | Text | Name der Kasse |
| `count_id` | ID | ID der Zählung, leer bei Zuständigen |
| `position` | Zahl | Reihenfolge |
| `membership_id` | ID | ID der Mitgliedschaft, leer bei einem frei eingetragenen Namen |
| `name` | Text | Name der Person |

### org_cash_confirmations

Wer die Abrechnung einer Kasse bestätigt hat.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Bestätigung |
| `register_id` | ID | ID der Kasse |
| `register_name` | Text | Name der Kasse |
| `user_id` | ID | ID des Benutzers |
| `name` | Text | Name zum Zeitpunkt der Bestätigung |
| `counted` | ja/nein | Ob die Person an der Zählung beteiligt war: gezählt oder eine Zählung eingetragen oder geändert hat |
| `confirmed_at` | Zeit | Zeitpunkt der Bestätigung |

### org_drink_articles

Getränke von Veranstaltungen mit Mengen, Verbrauch und Soll-Einnahmen.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Artikels |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `name` | Text | Name des Artikels |
| `position` | Zahl | Reihenfolge im Projekt |
| `container` | Text | Gebinde: `keg` (Fass), `crate` (Kiste) oder `bottle` (Flasche) |
| `portions` | Dezimalzahl | Portionen je Gebinde |
| `price` | Dezimalzahl | Verkaufspreis je Portion in Euro |
| `purchase_price` | Dezimalzahl | Einkaufspreis je Gebinde ohne Pfand in Euro |
| `deposit` | Dezimalzahl | Pfand je Gebinde in Euro |
| `register_id` | ID | ID der Kasse, mit der verglichen wird |
| `register_name` | Text | Name der Kasse |
| `line_id` | ID | ID der Einnahmenzeile der Kasse, wenn nur sie zählt |
| `line_text` | Text | Bezeichnung der Zeile |
| `area_id` | ID | ID des Bereichs im Schichtplan statt einer Kasse |
| `area_name` | Text | Name des Bereichs |
| `delivered` | Zahl | Gelieferte Gebinde aus allen Lieferungen |
| `returned` | Zahl | Voll zurückgegebene Gebinde |
| `leftover` | Dezimalzahl | Angebrochener Rest in Portionen |
| `free` | Dezimalzahl | Freigetränke in Portionen |
| `broken` | Dezimalzahl | Bruch in Portionen |
| `used` | Dezimalzahl | Verbrauch in Portionen: geliefert ohne voll zurück und Rest |
| `expected_amount` | Dezimalzahl | Soll-Einnahmen in Euro, ohne Freigetränke und Bruch |
| `cost_amount` | Dezimalzahl | Wareneinsatz in Euro, leer ohne Einkaufspreis |
| `version` | Zahl | Zähler, steigt mit jeder Änderung |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_drink_deliveries

Lieferungen von Getränken.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Lieferung |
| `project_id` | ID | ID des Projekts |
| `project_name` | Text | Name des Projekts |
| `delivered_on` | Datum | Tag der Lieferung |
| `note` | Text | Lieferant oder Nummer des Lieferscheins |
| `version` | Zahl | Zähler, steigt mit jeder Änderung |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### org_drink_delivery_items

Was mit einer Lieferung kam.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `delivery_id` | ID | ID der Lieferung |
| `delivered_on` | Datum | Tag der Lieferung |
| `article_id` | ID | ID des Artikels |
| `article_name` | Text | Name des Artikels |
| `quantity` | Zahl | Gelieferte Gebinde |

## Mitgliederverwaltung

Arbeitsmappe `mitglieder.xlsx`.

Alle Tabellen beginnen mit `register_`. Die Kartei gehört dem Verein (dem Konto), nicht der Gruppe: Der Export einer Gruppe mit eingeschaltetem Modul enthält die ganze Kartei des Kontos, alle Personen und alle Wertelisten. Im Kontoexport steht sie deshalb in jedem Gruppenordner mit dem Modul, mit denselben Daten. Das Geburtsdatum gehört dazu. Die Notiz (`memo`) steht im Kontoexport immer drin, im Export des Moduls nur mit dem Recht „Mitglieder bearbeiten“ (`mitglieder.bearbeiten`). Die Dateien (Fotos, Urkunden der Ehrungen, Nachweise der Qualifikationen) liegen im Archiv unter `files/<Gruppenordner>/mitglieder/`, die Spalten `photo_file`, `certificate_file` und `proof_file` nennen den Pfad (#726). Im Export des Moduls gibt es sie nur mit dem Recht „Mitglieder bearbeiten“. Nicht exportiert sind nur die internen Schlüssel im Dateispeicher.

### register_values

Die Wertelisten des Vereins: Status, Bereiche und Funktionen, je Eintrag eine Zeile.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Eintrags |
| `kind` | Text | Liste: `status`, `area`, `function`, `qualification` oder `relation` |
| `name` | Text | Name des Eintrags |
| `meaning` | Text | Nur bei Status: Bedeutung unabhängig vom Namen, `active`, `supporting`, `honorary`, `external`, `helper`, `guest`, `left` oder `deceased`; leer für eine Mitgliedschaft ohne besondere Regel |
| `other_club` | ja/nein | Nur bei Status: ob er für die Zeit in einem anderen Verein steht (#1440) |
| `position` | Zahl | Stelle in der Liste, ab 0; der erste laufende Status ist der Hauptstatus |
| `group_id` | ID | Nur bei Bereichen: ID der Gruppe, für die der Bereich steht |
| `group_name` | Text | Name dieser Gruppe |
| `role_id` | ID | Nur bei Funktionen: ID der Rolle, die der Inhaber hat, solange die Funktion läuft |
| `role_name` | Text | Name dieser Rolle |
| `archived` | ja/nein | Ob der Eintrag nicht mehr angeboten wird |
| `reverse_name` | Text | Nur bei Beziehungsarten: der Name von der anderen Seite, leer wenn beide Seiten gleich heißen |
| `guardian` | ja/nein | Nur bei Beziehungsarten: Person A ist erziehungsberechtigt für Person B |
| `association_name` | Text | Nur bei Funktionen: wie der Verband sie nennt, leer wenn er denselben Namen benutzt |

### register_people

Die Stammblätter, je Person eine Zeile.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Person |
| `member_number` | Text | Mitgliedsnummer |
| `salutation` | Text | Anrede |
| `first_name` | Text | Vorname |
| `last_name` | Text | Nachname |
| `birth_name` | Text | Geburtsname |
| `birth_date` | Datum | Geburtsdatum |
| `birth_place` | Text | Geburtsort |
| `marital_status` | Text | Familienstand |
| `wedding_date` | Datum | Hochzeitstag |
| `occupation` | Text | Beruf |
| `street` | Text | Straße und Hausnummer |
| `postal_code` | Text | Postleitzahl |
| `city` | Text | Ort |
| `district` | Text | Ortsteil |
| `country` | Text | Land |
| `remark` | Text | Kurze Bemerkung, die in Listen steht |
| `memo` | Text | Notiz, der lange Text nur für Bearbeiter (im Modulexport nur mit „bearbeiten“) |
| `gema_free` | ja/nein | Ob die Person von der GEMA-Gebühr des Vereins befreit ist |
| `no_honours` | ja/nein | Ob die Person keine weiteren Ehrungen möchte (#1410) |
| `user_id` | ID | ID des Benutzers, wenn die Person sich anmelden kann |
| `user_name` | Text | Name dieses Benutzers |
| `has_photo` | ja/nein | Ob ein Foto gespeichert ist |
| `photo_file` | Text | Pfad des Fotos im Archiv (`files/<Gruppenordner>/mitglieder/photos/…`), leer ohne Foto; im Export des Moduls nur mit `mitglieder.bearbeiten` |
| `erased_on` | Datum | Tag, an dem die persönlichen Daten nach der Aufbewahrungsfrist gelöscht wurden (#724), sonst leer |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### register_contacts

Telefonnummern und E-Mail-Adressen der Personen.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Kontakts |
| `person_id` | ID | ID der Person |
| `person_name` | Text | Name der Person |
| `kind` | Text | Art: `phone`, `mobile`, `fax` oder `email` |
| `scope` | Text | `private` oder `business` |
| `value` | Text | Nummer oder Adresse |
| `remark` | Text | Bemerkung |
| `sharing` | Text | Bis zu welcher Stufe der Wert weitergegeben werden darf: `intern` (nur Vorstand), `verein` (eigener Verein), `verband` (Verband) |
| `position` | Zahl | Stelle in der Liste der Person |

### register_status_periods

Die Status der Personen mit Zeitraum, mehrere gleichzeitig möglich.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Eintrags |
| `person_id` | ID | ID der Person |
| `person_name` | Text | Name der Person |
| `value_id` | ID | ID des Status in `register_values` |
| `value_name` | Text | Name des Status |
| `valid_from` | Datum | Erster Tag, leer wenn unbekannt |
| `valid_to` | Datum | Letzter Tag, leer solange er läuft |
| `remark` | Text | Bemerkung |
| `counts_for_honours` | ja/nein | Ob die Zeit für die Jahre der Mitgliedschaft bei Ehrungen zählt |

### register_area_periods

Die Bereiche (Registergruppen, Jugend, Förderer), zu denen eine Person gehört.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Eintrags |
| `person_id` | ID | ID der Person |
| `person_name` | Text | Name der Person |
| `value_id` | ID | ID des Bereichs in `register_values` |
| `value_name` | Text | Name des Bereichs |
| `valid_from` | Datum | Erster Tag, leer wenn unbekannt |
| `valid_to` | Datum | Letzter Tag, leer solange er läuft |
| `remark` | Text | Bemerkung |

### register_function_periods

Die Funktionen (Vorsitz, Kassier, Dirigent), die eine Person für eine Zeit innehat.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Eintrags |
| `person_id` | ID | ID der Person |
| `person_name` | Text | Name der Person |
| `value_id` | ID | ID der Funktion in `register_values` |
| `value_name` | Text | Name der Funktion |
| `valid_from` | Datum | Erster Tag, leer wenn unbekannt |
| `valid_to` | Datum | Letzter Tag, leer solange sie läuft |
| `remark` | Text | Bemerkung |

### register_instruments

Die Instrumente, die eine Person spielt.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Eintrags |
| `person_id` | ID | ID der Person |
| `person_name` | Text | Name der Person |
| `instrument_id` | ID | ID des Instruments |
| `instrument_name` | Text | Name des Instruments |
| `rank` | Zahl | Rang, 1 ist das Hauptinstrument |
| `valid_from` | Datum | Erster Tag, leer wenn unbekannt |
| `valid_to` | Datum | Letzter Tag, leer solange es gespielt wird |
| `remark` | Text | Bemerkung |

### register_access_links

Die persönlichen Zugangslinks der Personen (#713), auch benutzte, abgelaufene und widerrufene. Das Token und sein Hash sind nie dabei, nur wer den Link wann angelegt hat und was daraus wurde.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Links |
| `person_id` | ID | ID der Person |
| `person_name` | Text | Name der Person |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `created_by_id` | ID | ID des Benutzers, der den Link angelegt hat, leer nach dessen Löschung |
| `created_by_name` | Text | Name dieses Benutzers |
| `expires_at` | Zeit | Bis wann der Link gilt |
| `used_at` | Zeit | Wann die Person den Link bestätigt hat, leer solange er unbenutzt ist |
| `used_by_id` | ID | ID des Benutzers, der ihn bestätigt hat |
| `used_by_name` | Text | Name dieses Benutzers |
| `revoked_at` | Zeit | Wann der Link widerrufen oder durch einen neuen ersetzt wurde |

### register_consents

Die Einwilligungen der Personen (#715): „Foto auf der Website“, „Foto in Tutti“, „Weitergabe an Verband“ und „Geburtstag in Listen“. Eine Zeile gibt es erst, wenn eine Einwilligung einmal gesetzt wurde; ein widerrufener Eintrag bleibt mit dem Datum des Widerrufs stehen. Der Verlauf jeder Änderung steht im Verlauf der Person.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Einwilligung |
| `person_id` | ID | ID der Person |
| `person_name` | Text | Name der Person |
| `kind` | Text | Welche Einwilligung: `photo_web`, `photo_tutti`, `association` oder `birthday` |
| `granted` | ja/nein | Ob die Einwilligung jetzt erteilt ist |
| `changed_at` | Zeit | Wann sie zuletzt erteilt oder widerrufen wurde |
| `changed_by_id` | ID | ID des Benutzers, der sie zuletzt gesetzt hat (die Person selbst oder der Mitgliederwart auf Papier), leer nach dessen Löschung |
| `changed_by_name` | Text | Name dieses Benutzers |

### register_change_notices

Die Hinweise „Geänderte Daten“ (#715): was ein Mitglied an der eigenen Anschrift, den Kontakten, der Weitergabe oder den Einwilligungen geändert hat. Ein Hinweis nennt nie die Werte, nur den Teil.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Hinweises |
| `person_id` | ID | ID der Person |
| `person_name` | Text | Name der Person |
| `part` | Text | Was sich geändert hat: `address`, `contact`, `sharing`, `consent` oder `photo` |
| `changed_at` | Zeit | Zeitpunkt der letzten Änderung dieses Teils |
| `changed_by_id` | ID | ID des Benutzers, der geändert hat |
| `changed_by_name` | Text | Name dieses Benutzers |
| `done_at` | Zeit | Wann der Mitgliederwart den Hinweis erledigt hat, leer solange er offen ist |
| `done_by_id` | ID | ID des Benutzers, der ihn erledigt hat |
| `done_by_name` | Text | Name dieses Benutzers |

### register_fields

Die eigenen Felder des Vereins (#716), also die Definitionen, nicht die Werte. Der Name ist im Verein eindeutig.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Feldes |
| `name` | Text | Name des Feldes |
| `kind` | Text | Art der Werte: `text`, `number`, `date`, `bool` oder `choice` |
| `choices` | Text | Die Optionen eines Auswahlfeldes, durch „; “ getrennt, sonst leer |
| `visibility` | Text | Wer die Werte sieht: `lesen` (alle, die die Kartei lesen) oder `bearbeiten` (nur wer Mitglieder bearbeiten darf) |
| `position` | Zahl | Stelle in der Liste, die erste ist 0 |
| `created_at` | Zeit | Zeitpunkt des Anlegens |

### register_field_values

Die Werte der eigenen Felder (#716), die alle sehen, die die Kartei lesen (Sichtbarkeit `lesen`). Zahlen stehen mit Punkt, Daten als `JJJJ-MM-TT`, Ja/Nein als `1` oder `0`, eine Auswahl mit ihrem Namen. Eine Zeile gibt es nur, wo die Person einen Wert hat.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Wertes |
| `person_id` | ID | ID der Person |
| `person_name` | Text | Name der Person |
| `field_id` | ID | ID des Feldes |
| `field_name` | Text | Name des Feldes |
| `value` | Text | Der Wert |

### register_field_values_restricted

Wie `register_field_values`, aber für die Felder mit der Sichtbarkeit `bearbeiten` (#716). Diese Tabelle steht im Export des Moduls nur mit dem Recht „Mitglieder bearbeiten“ (`mitglieder.bearbeiten`), im Kontoexport immer.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Wertes |
| `person_id` | ID | ID der Person |
| `person_name` | Text | Name der Person |
| `field_id` | ID | ID des Feldes |
| `field_name` | Text | Name des Feldes |
| `value` | Text | Der Wert |

### register_own_lists

Die Listen, die der Verein selbst zusammengestellt hat (#1439), je Liste eine Zeile: Filter, Reihenfolge und Papier. Personen stehen nicht darin, eine Liste sucht sie bei jedem Öffnen neu.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Liste |
| `name` | Text | Name der Liste, im Verein eindeutig |
| `description` | Text | Beschreibung, leer ohne |
| `query` | Text | Suchwörter des Filters, leer ohne |
| `status_id` | ID | ID des Status in `register_values`, nach dem die Liste filtert, leer ohne |
| `status_name` | Text | Name dieses Status. Steht hier ein Name ohne ID, wurde der Wert gelöscht (gilt für alle Filter mit ID und Name) |
| `area_id` | ID | ID des Bereichs in `register_values` |
| `area_name` | Text | Name dieses Bereichs |
| `function_id` | ID | ID der Funktion in `register_values` |
| `function_name` | Text | Name dieser Funktion |
| `instrument_id` | ID | ID des Instruments |
| `instrument_name` | Text | Name dieses Instruments |
| `field_id` | ID | ID des eigenen Feldes in `register_fields` |
| `field_name` | Text | Name dieses Feldes |
| `field_value` | Text | Wert, den das eigene Feld haben muss, geschrieben wie in `register_field_values`. Nur mit `mitglieder.bearbeiten` |
| `age_from` | Zahl | Mindestalter, leer ohne |
| `age_to` | Zahl | Höchstalter, leer ohne |
| `birth_month` | Zahl | Geburtsmonat von 1 bis 12, leer ohne |
| `unguarded` | Ja/Nein | Nur Minderjährige ohne Erziehungsberechtigte |
| `incomplete` | Text | Nur Personen, denen etwas fehlt: `any`, `contacts` oder `mandate`, leer ohne |
| `former` | Ja/Nein | Auch Ausgetretene und Verstorbene |
| `sort` | Text | Sortierung: `name`, `number`, `city`, `status`, `age` oder `birthday`, mit `-` davor umgekehrt |
| `group_by` | Text | Gruppierung: `area`, `status`, `function`, `instrument` oder `city`, leer ohne |
| `landscape` | Ja/Nein | PDF im Querformat |
| `created_at` | Zeit | Zeitpunkt des Anlegens |

### register_own_list_columns

Die Spalten dieser Listen (#1439), je Spalte eine Zeile.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Spalte |
| `list_id` | ID | ID der Liste in `register_own_lists` |
| `list_name` | Text | Name der Liste |
| `position` | Zahl | Stelle von links, die erste ist 0 |
| `kind` | Text | Was die Spalte zeigt, etwa `name`, `city` oder `birthday`, `field` für ein eigenes Feld und `blank` für eine leere Spalte (alle Werte in der [API-Doku](api/modelle.md#listcolumnkind)) |
| `field_id` | ID | ID des eigenen Feldes in `register_fields`, nur bei `field` |
| `field_name` | Text | Name dieses Feldes, auch nach dem Löschen |
| `label` | Text | Überschrift einer leeren Spalte |

### register_relations

Die Beziehungen zwischen Personen (#716), je Beziehung eine Zeile: „Person A ist <Beziehungsart> von Person B“. Die Beziehungsarten stehen in `register_values` (Liste `relation`).

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Beziehung |
| `person_a_id` | ID | ID von Person A |
| `person_a_name` | Text | Name von Person A |
| `kind_value_id` | ID | ID der Beziehungsart in `register_values` |
| `kind_name` | Text | Name der Beziehungsart (was A für B ist) |
| `person_b_id` | ID | ID von Person B |
| `person_b_name` | Text | Name von Person B |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `created_by_id` | ID | ID des Benutzers, der sie angelegt hat |
| `created_by_name` | Text | Name dieses Benutzers |

### register_honours

Der Ehrungskatalog des Vereins (#717), je Ehrung eine Zeile. Der Name ist im Verein eindeutig.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Ehrung |
| `name` | Text | Name der Ehrung |
| `issuer` | Text | Wer sie verleiht: `verband`, `verein` oder `kreis` |
| `basis` | Text | Was die Jahre zählen: `active_years` (aktive Jahre), `member_years` (Mitgliedsjahre), `function_years` (Funktionsjahre), `supporting_years` (fördernde Jahre), `total_years` (Gesamtmitgliedschaft), `conditions` (eine von mehreren Voraussetzungen, siehe `register_honour_conditions`) oder `none` (ohne Regel, wird nie fällig) |
| `years` | Zahl | Volle Jahre, die erreicht sein müssen, leer ohne Regel und bei `conditions` |
| `function_id` | ID | ID der Funktion in `register_values`, nur bei `function_years` mit genau einer Funktion (leer: jede Funktion oder mehrere, siehe `register_honour_offices`) |
| `function_name` | Text | Name dieser Funktion |
| `min_active_years` | Zahl | Aktive Jahre, die `total_years` mindestens verlangt, 0 ohne Mindestzahl |
| `max_years_after_end` | Zahl | Wie viele Jahre das Ende der gezählten Zeit am Stichtag höchstens zurückliegen darf, leer ohne Frist |
| `own_club_only` | Ja/Nein | Ob nur die Zeit im eigenen Verein zählt, ohne die Status mit `other_club` (#1440) |
| `grants_honorary` | Ja/Nein | Ob die Ehrung die Ehrenmitgliedschaft ist (#1441) |
| `position` | Zahl | Stelle im Katalog, die erste ist 0 |
| `archived` | Ja/Nein | Ob die Ehrung archiviert ist (wird nicht mehr angeboten und nicht berechnet) |
| `created_at` | Zeit | Zeitpunkt des Anlegens |

### register_honour_conditions

Die Voraussetzungen der Ehrungen mit der Grundlage `conditions` (#1441), je Voraussetzung eine Zeile. Eine davon genügt.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Voraussetzung |
| `honour_id` | ID | ID der Ehrung in `register_honours` |
| `honour_name` | Text | Name der Ehrung |
| `position` | Zahl | Stelle in der Ehrung, die erste ist 0 |
| `member_years` | Zahl | Mitgliedsjahre, die erreicht sein müssen |
| `office_years` | Zahl | Amtsjahre, die dazu erreicht sein müssen, 0 ohne |

### register_honour_offices

Die Funktionen, deren Zeit bei einer Ehrung zählt, je Ehrung und Funktion eine Zeile: bei `function_years` die ausgewählten (#1454, ohne Zeile zählt jede), bei `conditions` die für die Amtsjahre (#1441).

| Spalte | Typ | Bedeutung |
|---|---|---|
| `honour_id` | ID | ID der Ehrung in `register_honours` |
| `honour_name` | Text | Name der Ehrung |
| `function_id` | ID | ID der Funktion in `register_values` |
| `function_name` | Text | Name der Funktion |

### register_person_honours

Die Ehrungen der Personen (#717), je Ehrung einer Person eine Zeile: vorgesehen für ein Jahr oder verliehen an einem Tag. Eine Person hat jede Ehrung des Katalogs höchstens einmal. Die Urkunde selbst liegt als Datei im Archiv, `certificate_file` nennt den Pfad, `has_certificate` sagt, ob eine gespeichert ist.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Eintrags |
| `person_id` | ID | ID der Person |
| `person_name` | Text | Name der Person |
| `honour_id` | ID | ID der Ehrung in `register_honours` |
| `honour_name` | Text | Name der Ehrung |
| `state` | Text | `planned` (vorgesehen) oder `awarded` (verliehen) |
| `year` | Zahl | Jahr der Ehrung, bei vorgesehenen Ehrungen das geplante Jahr |
| `awarded_on` | Datum | Tag der Verleihung, nur bei verliehenen Ehrungen |
| `occasion` | Text | Anlass (Jahreskonzert, Generalversammlung, frei) |
| `remark` | Text | Bemerkung |
| `has_certificate` | Ja/Nein | Ob eine Urkunde gespeichert ist |
| `certificate_name` | Text | Dateiname der Urkunde |
| `certificate_file` | Text | Pfad der Urkunde im Archiv, leer ohne Urkunde; im Export des Moduls nur mit `mitglieder.bearbeiten` |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `created_by_id` | ID | ID des Benutzers, der sie angelegt hat |
| `created_by_name` | Text | Name dieses Benutzers |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### register_qualifications

Die Qualifikationen der Personen (#718), je Eintrag eine Zeile: ein Abzeichen, ein Kurs oder eine Karte mit Erwerbstag und optionalem Ablauf. Eine Person kann dieselbe Qualifikation mehrfach haben (ein erneuerter Erste-Hilfe-Kurs). Der Nachweis selbst liegt als Datei im Archiv, `proof_file` nennt den Pfad, `has_proof` sagt, ob einer gespeichert ist.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Eintrags |
| `person_id` | ID | ID der Person |
| `person_name` | Text | Name der Person |
| `kind_value_id` | ID | ID der Qualifikation in `register_values` (Liste `qualification`) |
| `kind_name` | Text | Name der Qualifikation |
| `obtained_on` | Datum | Tag, an dem sie erworben oder (beim Führungszeugnis) eingesehen wurde, leer wenn unbekannt |
| `valid_to` | Datum | Letzter Tag, an dem sie gilt, leer wenn sie nie abläuft |
| `remark` | Text | Bemerkung |
| `has_proof` | Ja/Nein | Ob ein Nachweis gespeichert ist |
| `proof_name` | Text | Dateiname des Nachweises |
| `proof_file` | Text | Pfad des Nachweises im Archiv, leer ohne Nachweis; im Export des Moduls nur mit `mitglieder.bearbeiten` |
| `created_at` | Zeit | Zeitpunkt des Anlegens |
| `created_by_id` | ID | ID des Benutzers, der sie angelegt hat |
| `created_by_name` | Text | Name dieses Benutzers |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### register_teachers

Die Ausbilder-Angaben der Personen (#718), eine Zeile je Person, die unterrichtet. Der Stundensatz gehört zu den Beiträgen und steht nicht in dieser Tabelle.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `person_id` | ID | ID der Person |
| `person_name` | Text | Name der Person |
| `instruments` | Text | Unterrichtete Instrumente, freier Text |
| `students` | Zahl | Anzahl der Schüler, leer wenn nicht angegeben |
| `weekly_hours` | Text | Wochenstunden als Dezimalzahl, leer wenn nicht angegeben |
| `remark` | Text | Bemerkung |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### register_fee_kinds

Die Beitragsarten des Vereins (#719), eine Zeile je Beitragsart. Die Tabellen zu Beiträgen und Bankdaten (bis einschließlich `register_fee_debit_charges`) enthält der Export nur für Mitglieder mit dem Recht „Beiträge und Bankdaten“.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Beitragsart |
| `name` | Text | Name |
| `books_id` | ID | ID der Bücher des Rechtsträgers, an den der Beitrag geht, für den Verein selbst die ID des Kontos (#1391) |
| `legal_entity` | Text | Name dieses Rechtsträgers |
| `amount` | Text | Betrag in Euro mit zwei Nachkommastellen |
| `rhythm` | Text | `yearly`, `half_yearly`, `quarterly` oder `monthly` |
| `due_month` | Zahl | Fällig im Monat (1 bis 12) |
| `due_day` | Zahl | Fällig am Tag (1 bis 28) |
| `suggest_max_age` | Zahl | Wird bis zu diesem Alter vorgeschlagen, leer ohne Vorschlag |
| `suggest_status_id` | ID | ID des Status, für den die Art vorgeschlagen wird |
| `suggest_status_name` | Text | Name dieses Status |
| `family` | Ja/Nein | Familienbeitrag: eine Person zahlt für mehrere |
| `archived` | Ja/Nein | Archiviert, wird nicht mehr angeboten |
| `position` | Zahl | Reihenfolge in der Liste |
| `created_at` | Zeit | Zeitpunkt der Anlage |

### register_person_fees

Die Beiträge der Personen (#719), eine Zeile je Zuordnung einer Beitragsart zu einer Person mit Zeitraum.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zuordnung |
| `person_id` | ID | ID der Person |
| `person_name` | Text | Name der Person |
| `fee_kind_id` | ID | ID der Beitragsart |
| `fee_kind_name` | Text | Name der Beitragsart |
| `valid_from` | Datum | Erster Tag, an dem der Beitrag gilt |
| `valid_to` | Datum | Letzter Tag, leer wenn offen |
| `amount` | Text | Eigener Betrag in Euro, leer wenn der Betrag der Beitragsart gilt |
| `exempt` | Ja/Nein | Beitragsfrei |
| `payer_person_id` | ID | ID der Person, die beim Familienbeitrag zahlt |
| `payer_name` | Text | Name dieser Person |
| `remark` | Text | Bemerkung |

### register_bank_accounts

Die Bankdaten der Personen (#719), eine Zeile je Person mit Bankdaten. Das Mandat ist das für den Verein selbst, weitere stehen in `register_mandates`. Die IBAN steht nie im Export: Sie ist in der Datenbank verschlüsselt, der Export enthält nur die verkürzte Fassung (`DE•• •••• 3000`).

| Spalte | Typ | Bedeutung |
|---|---|---|
| `person_id` | ID | ID der Person |
| `person_name` | Text | Name der Person |
| `payment_method` | Text | `direct_debit`, `transfer` oder `cash` |
| `has_iban` | Ja/Nein | Ob eine IBAN gespeichert ist |
| `iban_hint` | Text | Land und letzte vier Stellen der IBAN |
| `bic` | Text | BIC |
| `holder_name` | Text | Kontoinhaber |
| `holder_person_id` | ID | ID der Person, die Kontoinhaber ist, leer wenn nur Text |
| `mandate_reference` | Text | Mandatsreferenz |
| `mandate_date` | Datum | Tag der Unterschrift unter das SEPA-Mandat |
| `mandate_first_used` | Datum | Tag der ersten Lastschrift |
| `mandate_last_used` | Datum | Tag der letzten Lastschrift |
| `mandate_outdated` | Ja/Nein | Ob sich die IBAN seit dem Mandat geändert hat, eingezogen wird dann erst mit einem neuen |
| `last_mandate_reference` | Text | Referenz des zuletzt vollständig eingetragenen Mandats, bleibt stehen, wenn der Tag der Unterschrift geleert wird |
| `last_mandate_date` | Datum | Tag der Unterschrift dieses Mandats |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### register_settings

Die Einstellungen der Kartei (#719, #720), eine Zeile, sobald die Gläubiger-ID oder das Konto des Vereins gesetzt ist, Ehrenmitglieder beitragsfrei sind oder die Beitrittserklärung eigene Texte hat. Die weiterer Rechtsträger stehen in `register_creditors`.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `creditor_id` | Text | Gläubiger-Identifikationsnummer des Vereins für SEPA-Lastschriften |
| `iban_hint` | Text | Land und letzte vier Stellen der IBAN, auf die die Bank eingezogene Beiträge gutschreibt |
| `account_holder` | Text | Inhaber dieses Kontos, leer für den Namen des Vereins |
| `honorary_exempt` | Ja/Nein | Ob Ehrenmitglieder dem Verein keinen Beitrag zahlen (#1409) |
| `joining_form` | Text | Eigene Texte der Beitrittserklärung (#1429) als JSON, leer ohne |

### register_mandates

Die SEPA-Mandate für weitere Rechtsträger des Kontos, etwa einen Förderverein (#1391), eine Zeile je Person und Rechtsträger. Das Mandat für den Verein selbst steht in `register_bank_accounts`, ebenso das Konto, für das alle Mandate gelten.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `person_id` | ID | ID der Person |
| `person_name` | Text | Name der Person |
| `books_id` | ID | ID der Bücher des Rechtsträgers |
| `legal_entity` | Text | Name dieses Rechtsträgers |
| `mandate_reference` | Text | Mandatsreferenz |
| `mandate_date` | Datum | Tag der Unterschrift unter das SEPA-Mandat |
| `mandate_first_used` | Datum | Tag der ersten Lastschrift |
| `mandate_last_used` | Datum | Tag der letzten Lastschrift |
| `mandate_outdated` | Ja/Nein | Ob sich die IBAN seit dem Mandat geändert hat |
| `last_mandate_reference` | Text | Referenz des zuletzt vollständig eingetragenen Mandats |
| `last_mandate_date` | Datum | Tag der Unterschrift dieses Mandats |
| `updated_at` | Zeit | Zeitpunkt der letzten Änderung |

### register_creditors

Womit weitere Rechtsträger des Kontos Beiträge einziehen (#1391), eine Zeile je Rechtsträger mit solchen Angaben. Die des Vereins selbst stehen in `register_settings`.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `books_id` | ID | ID der Bücher des Rechtsträgers |
| `legal_entity` | Text | Name dieses Rechtsträgers |
| `creditor_id` | Text | Seine Gläubiger-Identifikationsnummer für SEPA-Lastschriften |
| `iban_hint` | Text | Land und letzte vier Stellen der IBAN, auf die die Bank eingezogene Beiträge gutschreibt |
| `account_holder` | Text | Inhaber dieses Kontos, leer für den Namen des Rechtsträgers |
| `honorary_exempt` | Ja/Nein | Ob Ehrenmitglieder ihm keinen Beitrag zahlen (#1409) |
| `joining_form` | Text | Eigene Texte der Beitrittserklärung (#1429) als JSON, leer ohne |

### register_fee_runs

Die Beitragsläufe (#720), eine Zeile je Lauf, auch Entwürfe. Die Datei für die Bank steht nicht im Export, weil sie die IBANs der Zahler enthält.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID des Laufs |
| `title` | Text | Name des Laufs |
| `books_id` | ID | ID der Bücher des Rechtsträgers, für den er einzieht, für den Verein selbst die ID des Kontos (#1391) |
| `legal_entity` | Text | Name dieses Rechtsträgers |
| `group_id` | ID | ID der Gruppe, in der er angelegt wurde |
| `group_name` | Text | Name dieser Gruppe |
| `status` | Text | `draft`, `closed` oder `cancelled` (zurückgenommen) |
| `fee_kind_names` | Text | Namen der Beitragsarten, mit `; ` getrennt |
| `due_from` | Datum | Erste Fälligkeit |
| `due_to` | Datum | Letzte Fälligkeit |
| `collect_on` | Datum | Tag des Einzugs |
| `reference` | Text | Kennung der Datei, leer bei einem Entwurf |
| `creditor_id` | Text | Gläubiger-ID in der Datei, leer ohne Lastschrift |
| `charge_count` | Zahl | Zahl der Forderungen |
| `charge_total` | Text | Summe der Forderungen in Euro |
| `debit_count` | Zahl | Zahl der Lastschriften |
| `debit_total` | Text | Summe der Lastschriften in Euro |
| `created_at` | Zeit | Angelegt |
| `closed_at` | Zeit | Abgeschlossen, leer bei einem Entwurf |
| `cancelled_at` | Zeit | Zurückgenommen, leer ohne |

### register_fee_run_exclusions

Welche Zahler von Hand aus einem Lauf genommen wurden (#720).

| Spalte | Typ | Bedeutung |
|---|---|---|
| `run_id` | ID | ID des Laufs |
| `person_id` | ID | ID der Person, die in diesem Lauf nicht zahlt |
| `person_name` | Text | Name dieser Person |

### register_fee_charges

Was die Mitglieder schulden, bezahlt haben oder nicht mehr zahlen müssen (#720), eine Zeile je Beitrag und Zeitraum.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Forderung |
| `run_id` | ID | ID des Laufs, der sie berechnet hat |
| `books_id` | ID | ID der Bücher des Rechtsträgers, dem das Geld zusteht, für den Verein selbst die ID des Kontos (#1391) |
| `legal_entity` | Text | Name dieses Rechtsträgers |
| `payer_person_id` | ID | ID der Person, die zahlt, leer nach deren Löschung |
| `payer_name` | Text | Name dieser Person beim Berechnen |
| `payer_number` | Text | Mitgliedsnummer dieser Person |
| `person_id` | ID | ID der Person, für die der Beitrag ist, leer nach deren Löschung |
| `person_name` | Text | Name dieser Person |
| `person_number` | Text | Mitgliedsnummer dieser Person |
| `fee_kind_id` | ID | ID der Beitragsart, leer bei der Gebühr einer Rücklastschrift |
| `title` | Text | Name der Beitragsart beim Berechnen |
| `period_from` | Datum | Erster Tag des Zeitraums |
| `period_to` | Datum | Letzter Tag des Zeitraums |
| `due_on` | Datum | Fällig am |
| `amount` | Text | Betrag in Euro |
| `status` | Text | `open`, `paid` oder `waived` (erlassen) |
| `to_collect` | ja/nein | Ob der nächste Lauf sie per Lastschrift einzieht |
| `paid_on` | Datum | Bezahlt am |
| `paid_via` | Text | `direct_debit`, `transfer` oder `cash` |
| `waived_on` | Datum | Erlassen am (#1225) |
| `waive_reason` | Text | Grund des Erlasses, leer nach dem Löschen der Personendaten |
| `created_at` | Zeit | Angelegt |

### register_fee_coverage

Für wen welcher Zeitraum einer Beitragsart berechnet ist (#720), bei einem Familienbeitrag eine Zeile je Person der Familie. Ein Zeitraum, der hier steht, wird nicht noch einmal berechnet.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `person_id` | ID | ID der Person, für die der Beitrag gilt |
| `person_name` | Text | Name dieser Person |
| `fee_kind_id` | ID | ID der Beitragsart |
| `period_from` | Datum | Erster Tag des Zeitraums |
| `period_to` | Datum | Letzter Tag des Zeitraums |
| `charge_id` | ID | ID der Forderung, die ihn berechnet |

### register_fee_debits

Die Lastschriften der abgeschlossenen Läufe (#720), eine Zeile je Zahler und Lauf, ohne IBAN.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Lastschrift |
| `run_id` | ID | ID des Laufs |
| `payer_person_id` | ID | ID der Person, die zahlt, leer nach deren Löschung |
| `payer_name` | Text | Name dieser Person beim Abschließen |
| `payer_number` | Text | Mitgliedsnummer dieser Person |
| `holder_name` | Text | Kontoinhaber |
| `mandate_reference` | Text | Mandatsreferenz |
| `mandate_date` | Datum | Tag der Unterschrift unter das Mandat |
| `sequence` | Text | `first` (Erstlastschrift) oder `recurring` (Folgelastschrift) |
| `amount` | Text | Betrag in Euro |
| `end_to_end_id` | Text | Referenz auf dem Kontoauszug |
| `purpose` | Text | Verwendungszweck |
| `returned_on` | Datum | Tag der Rücklastschrift, leer ohne |
| `return_reason` | Text | Grund laut Bank |
| `return_fee` | Text | Gebühr der Bank in Euro |

### register_fee_debit_charges

Welche Forderungen eine Lastschrift eingezogen hat (#720).

| Spalte | Typ | Bedeutung |
|---|---|---|
| `debit_id` | ID | ID der Lastschrift |
| `charge_id` | ID | ID der Forderung |
| `active` | ja/nein | Nein nach einer Rücklastschrift, die Forderung lässt sich dann wieder einziehen |

### register_retention

Die Aufbewahrungsfristen der Kartei (#724), eine Zeile, sobald sie gespeichert wurden.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `left_months` | Zahl | Monate nach dem Austritt, bis die Daten gelöscht werden dürfen |
| `deceased_months` | Zahl | Monate nach dem Tod, leer: Verstorbene bleiben für die Chronik |
| `keep_chronicle` | ja/nein | Ob nach dem Löschen Name, Nummer, Ehrungen und Zeiträume als Chronik bleiben |

### register_honour_settings

Die Regeln für alle Ehrungen (#1440, #1442), eine Zeile, sobald der Verein sie einmal gespeichert hat.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `active_covers_supporting` | ja/nein | Ob eine verliehene Ehrung für aktive Jahre die Stufen für fördernde Jahre und die Gesamtmitgliedschaft desselben Herausgebers bis zur gleichen Zahl von Jahren ersetzt |
| `honorary_ends_club_honours` | ja/nein | Ob Ehrenmitglieder keine weiteren Ehrungen des Vereins bekommen |

### register_bank_access

Wer Bankdaten angesehen, geändert, gelöscht, in eine Auskunft übernommen oder mit der Datei eines Beitragslaufs heruntergeladen hat (#724, #720), nur mit `mitglieder.protokoll`. Die Bankdaten selbst stehen nicht darin.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `at` | Zeit | Zeitpunkt |
| `action` | Text | `view`, `change`, `delete`, `information` oder `collect` (Datei eines Beitragslaufs) |
| `person_id` | ID | ID der Person, leer wenn sie gelöscht wurde |
| `member_number` | Text | Mitgliedsnummer der Person |
| `user_id` | ID | ID des Benutzers, leer wenn er gelöscht wurde |
| `user_name` | Text | Name des Benutzers |

### register_import_matches

Was beim Import von Mitgliederlisten zugeordnet wurde (#722), damit der nächste Import es wieder vorschlägt.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `kind` | Text | `column` (Spalte), `status`, `area`, `function`, `qualification`, `instrument`, `honour`, `relation`, `fee`, `salutation` oder `person` |
| `source` | Text | Name in der Liste, bei einer Person nur eine Prüfsumme der Zeile |
| `target` | Text | Rolle der Spalte, gewählte Anrede, ID der Ehrung, Beziehungsart (mit Seite) oder Beitragsart, oder `skip` für „nicht übernehmen“ |
| `person_id` | ID | ID der Person |
| `value_id` | ID | ID des Eintrags der Werteliste |
| `instrument_id` | ID | ID des Instruments |

## Buchhaltung

Arbeitsmappe `buchhaltung.xlsx`.

Alle Tabellen beginnen mit `accounting_`. Die Bücher gehören dem Verein und stehen deshalb einmal im Export, im Ordner der führenden Gruppe. Führt das Konto weitere Bücher, z. B. die des Fördervereins, stehen diese getrennt davon im Ordner der Gruppe, die sie führt. Die Belege liegen unter `files/<Gruppe>/buchhaltung/documents/`, auch die, deren Datei in einem anderen Modul liegt. Nicht exportiert werden die IBAN der Geldkonten und Mitglieder (nur Land und letzte vier Stellen) und die internen Schlüssel im Dateispeicher.

### accounting_settings

Die Einstellungen der Buchhaltung, eine Zeile.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `fiscal_year_start_month` | Zahl | Monat, in dem das Geschäftsjahr beginnt (1 bis 12) |
| `nonprofit` | ja/nein | Ob der Verein gemeinnützig ist |
| `tax_number` | Text | Steuernummer des Vereins |
| `tax_office` | Text | Zuständiges Finanzamt |
| `datev_consultant_number` | Text | Beraternummer der Steuerberatung bei DATEV |
| `datev_client_number` | Text | Mandantennummer des Vereins bei DATEV |
| `account_number_length` | Zahl | Wie viele Ziffern eine Kontonummer hat |
| `chart` | Text | Kontenrahmen, mit dem der Kontenplan begann (`skr42` oder leer) |
| `locked_until` | Datum | Letzter festgeschriebener Tag, leer, solange nichts festgeschrieben ist |
| `integrity_checked_at` | Zeit | Wann Protokoll und festgeschriebene Buchungen zuletzt geprüft wurden |
| `integrity_findings` | Text | Was diese Prüfung fand, als JSON; leer, wenn alles unverändert ist |
| `second_approval_from` | Dezimalzahl | Betrag, ab dem eine Auslage eine zweite Freigabe braucht, leer für nie |
| `expense_sheet_note` | Text | Hinweis auf dem Vordruck für Auslagen (#1429), leer für den vorgegebenen |
| `expense_sheet_footer` | Text | Fußzeile dieses Vordrucks |
| `expenses_told_on` | Datum | Wann der Kassier zuletzt eine E-Mail zu Auslagen bekam |
| `last_claim_number` | Zahl | Zuletzt vergebene Nummer einer Auslage, auch einer gelöschten |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_vat_periods

Der Umsatzsteuerstatus mit dem Tag, ab dem er gilt. Vor der ersten Zeile gilt der Verein als Kleinunternehmer.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `valid_from` | Datum | Erster Tag, an dem der Status gilt |
| `status` | Text | `small_business` (Kleinunternehmer, § 19 UStG) oder `standard` (Regelbesteuerung) |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_fiscal_years

Die Geschäftsjahre.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `name` | Text | Name, z. B. `2026` oder `2026-27` |
| `starts_on` | Datum | Erster Tag |
| `ends_on` | Datum | Letzter Tag |
| `status` | Text | `open` oder `closed` (abgeschlossen) |
| `closed_at` | Zeit | Wann das Jahr abgeschlossen wurde |
| `closed_by_id` | ID | ID der Person, die es abgeschlossen hat |
| `closed_by_name` | Text | Name dieser Person |
| `last_number` | Zahl | Zuletzt vergebene laufende Nummer |
| `retain_until` | Datum | Letzter Tag, an dem die Daten aufbewahrt werden müssen |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_ledger_groups

Die Kontengruppen für Budget und Berichte.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `direction` | Text | `in` (Einnahmen) oder `out` (Ausgaben) |
| `position` | Zahl | Platz unter den Gruppen derselben Richtung, ab 1 |
| `name` | Text | Name |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_ledger_accounts

Der Kontenplan: wofür Geld kommt und geht.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `number` | Text | Kontonummer |
| `name` | Text | Name des Kontos |
| `kind` | Text | `income` (Einnahme), `expense` (Ausgabe), `asset` (Anschaffung), `money` (Finanzkonto), `transit` (durchlaufend) oder `tax` (Umsatzsteuer mit dem Finanzamt) |
| `sphere` | Text | Bereich des Vereins: `ideal`, `asset_management`, `purpose_business`, `commercial`, leer wo keiner gilt |
| `default_tax_key` | Text | Steuerschlüssel, den eine Zeile mit diesem Konto zuerst bekommt |
| `ledger_group_id` | ID | ID der Kontengruppe |
| `ledger_group_name` | Text | Name der Kontengruppe, leer für keine |
| `from_chart` | ja/nein | Ob das Konto aus dem mitgelieferten Kontenrahmen stammt |
| `archived` | ja/nein | Ob der Eintrag nicht mehr angeboten wird |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_proposal_accounts

Welches Sachkonto ein Vorschlag eines anderen Moduls bekommt, je Anlass eine Zeile.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `topic` | Text | Anlass: `score_purchase` (Notenkauf), `item_purchase` (Anschaffung im Inventar), `repair` (Reparatur und Wartung), `cash_desk` (Einnahmen einer Kasse), `expense` (Auslage eines Mitglieds) oder `membership_fee` (Mitgliedsbeiträge) |
| `ledger_account_id` | ID | ID des Sachkontos |
| `ledger_account_number` | Text | Nummer des Sachkontos |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_money_accounts

Die Geldkonten: Bankkonten, Kassen und PayPal. Die IBAN selbst steht nicht im Export.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `name` | Text | Name des Geldkontos |
| `kind` | Text | `bank`, `cash` (Bargeld), `paypal` oder `other` |
| `ledger_account_id` | ID | ID des Sachkontos |
| `ledger_account_number` | Text | Nummer des Sachkontos |
| `has_iban` | ja/nein | Ob eine IBAN hinterlegt ist |
| `iban_hint` | Text | Land und letzte vier Stellen der IBAN |
| `csv_mapping` | Text | Welche Spalten die CSV-Dateien der Bank haben, als JSON; leer, solange nur die bekannten Formate gelesen werden |
| `archived` | ja/nein | Ob der Eintrag nicht mehr angeboten wird |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_opening_balances

Die Anfangsbestände, je Geschäftsjahr und Geldkonto eine Zeile.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `fiscal_year_id` | ID | ID des Geschäftsjahrs |
| `fiscal_year_name` | Text | Name des Geschäftsjahrs |
| `money_account_id` | ID | ID des Geldkontos |
| `money_account_name` | Text | Name des Geldkontos |
| `amount` | Dezimalzahl | Bestand am ersten Tag in Euro, negativ bei einem Minus |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_cost_centers

Die Kostenstellen: Gruppen, Projekte und eigene.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `code` | Text | Kürzel, höchstens 36 Zeichen |
| `name` | Text | Name |
| `kind` | Text | `group`, `project` oder `custom` (eigene) |
| `group_id` | ID | ID der Gruppe, für die sie steht |
| `group_name` | Text | Name der Gruppe |
| `planning_project_id` | ID | ID des Projekts aus dem Modul Organisation |
| `planning_project_name` | Text | Name dieses Projekts |
| `archived` | ja/nein | Ob der Eintrag nicht mehr angeboten wird |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_budget_lines

Das Budget: ein geplanter Betrag je Geschäftsjahr, Kostenstelle und Sachkonto oder Kontengruppe.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `fiscal_year_id` | ID | ID des Geschäftsjahrs |
| `fiscal_year_name` | Text | Name des Geschäftsjahrs |
| `ledger_account_id` | ID | ID des Sachkontos, leer bei einem Plan für eine Gruppe |
| `ledger_account_number` | Text | Kontonummer |
| `ledger_group_id` | ID | ID der Kontengruppe |
| `ledger_group_name` | Text | Name der Kontengruppe, leer für keine |
| `cost_center_id` | ID | ID der Kostenstelle, leer für Buchungen ohne eine |
| `cost_center_code` | Text | Kürzel der Kostenstelle |
| `amount` | Dezimalzahl | Geplanter Betrag in Euro, immer positiv; ob Einnahme oder Ausgabe, folgt aus Konto oder Gruppe |
| `note` | Text | Notiz |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_documents

Die Belege.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `filename` | Text | Dateiname beim Hochladen |
| `file` | Text | Pfad der Datei im Archiv |
| `content_type` | Text | Dateityp |
| `size` | Zahl | Größe in Byte |
| `sha256` | Text | Prüfsumme der Datei, zum Vergleich mit dem Archiv |
| `file_error_at` | Zeit | Wann eine Prüfung die Datei vermisst oder verändert fand, leer, wenn alles stimmt |
| `from_other_module` | ja/nein | Ob die Datei in einem anderen Modul liegt, z. B. bei einem Notensatz |
| `kind` | Text | `invoice` (Rechnung), `receipt` (Quittung), `bank_statement` (Kontoauszug), `cash_count` (Zählprotokoll), `donation` (Spende) oder `other` |
| `document_date` | Datum | Datum auf dem Beleg |
| `amount` | Dezimalzahl | Betrag auf dem Beleg in Euro |
| `issuer` | Text | Wer den Beleg ausgestellt hat |
| `datev_guid` | ID | Kennung, unter der DATEV den Beleg wiederfindet |
| `uploaded_by_id` | ID | ID der Person, die ihn hochgeladen hat |
| `uploaded_by_name` | Text | Name dieser Person |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_entries

Die Buchungen mit ihrem Kopf, auch Entwürfe und Stornos. Wofür das Geld war, steht in `accounting_entry_lines`.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `display_number` | Text | Belegnummer aus Geschäftsjahr und laufender Nummer, z. B. `2026-0001`, leer bei einem Entwurf |
| `status` | Text | `draft` (Entwurf) oder `booked` (gebucht) |
| `fiscal_year_id` | ID | ID des Geschäftsjahrs |
| `fiscal_year_name` | Text | Name des Geschäftsjahrs |
| `number` | Zahl | Laufende Nummer im Geschäftsjahr, ohne Lücken |
| `booked_on` | Datum | Tag, an dem das Geld geflossen ist |
| `document_date` | Datum | Datum auf dem Beleg |
| `service_date` | Datum | Tag der Leistung, wenn er vom Belegdatum abweicht |
| `document_number` | Text | Eigene Belegnummer des Vereins |
| `external_reference` | Text | Rechnungsnummer des Zahlungspartners |
| `counterparty` | Text | Wer gezahlt oder das Geld bekommen hat |
| `text` | Text | Buchungstext |
| `no_document_reason` | Text | Warum es keinen Beleg gibt, leer mit Beleg |
| `direction` | Text | `in` (Einnahme), `out` (Ausgabe) oder `transfer` (Umbuchung zwischen zwei Geldkonten) |
| `amount` | Dezimalzahl | Betrag in Euro, brutto; negativ nur bei einem Storno |
| `money_account_id` | ID | ID des Geldkontos |
| `money_account_name` | Text | Name des Geldkontos |
| `transfer_money_account_id` | ID | Nur bei Umbuchungen: ID des Geldkontos, auf das das Geld ging |
| `transfer_money_account_name` | Text | Name dieses Geldkontos |
| `reversal_of_id` | ID | Nur bei einem Storno: ID der aufgehobenen Buchung |
| `reversal_of_number` | Text | Nur bei einem Storno: Belegnummer dieser Buchung |
| `recurring_entry_id` | ID | ID der wiederkehrenden Buchung, aus der sie entstanden ist |
| `recurring_entry_name` | Text | Name dieser wiederkehrenden Buchung |
| `recurring_on` | Datum | Termin, für den sie entstanden ist |
| `booked_at` | Zeit | Wann gebucht wurde |
| `booked_by_id` | ID | ID der Person, die gebucht hat |
| `booked_by_name` | Text | Name dieser Person |
| `locked_at` | Zeit | Wann die Buchung festgeschrieben wurde |
| `exported_at` | Zeit | Wann sie an DATEV übergeben wurde |
| `version` | Zahl | Zählt mit jeder Änderung hoch |
| `created_by_id` | ID | ID der Person, die sie angelegt hat |
| `created_by_name` | Text | Name dieser Person |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_entry_lines

Die Aufteilung der Buchungen, je Sachkonto eine Zeile. Die Beträge der Zeilen ergeben den Betrag der Buchung, eine Umbuchung hat keine Zeilen.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `entry_id` | ID | ID der Buchung |
| `entry_number` | Text | Belegnummer der Buchung, leer bei einem Entwurf |
| `position` | Zahl | Reihenfolge, ab 1 |
| `ledger_account_id` | ID | ID des Sachkontos |
| `ledger_account_number` | Text | Nummer des Sachkontos |
| `ledger_account_name` | Text | Name des Sachkontos |
| `cost_center_id` | ID | ID der Kostenstelle, leer ohne |
| `cost_center_code` | Text | Kürzel der Kostenstelle |
| `sphere` | Text | Bereich des Vereins: `ideal`, `asset_management`, `purpose_business`, `commercial`, leer wo keiner gilt |
| `tax_key` | Text | Steuerschlüssel: `not_taxable`, `exempt`, `exempt_counting`, `small_business`, `output_reduced`, `output_standard`, `input_reduced`, `input_standard`, `reverse_charge`, `no_input_tax` |
| `tax_rate` | Dezimalzahl | Steuersatz in Prozent am Tag der Buchung |
| `amount` | Dezimalzahl | Betrag in Euro, brutto |
| `net_amount` | Dezimalzahl | Netto in Euro |
| `tax_amount` | Dezimalzahl | Steuer in Euro, bei `reverse_charge` zusätzlich zum Betrag |
| `text` | Text | Text der Zeile |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_entry_documents

Welcher Beleg zu welcher Buchung gehört. Ein Beleg kann zu mehreren Buchungen gehören.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `entry_id` | ID | ID der Buchung |
| `entry_number` | Text | Belegnummer der Buchung, leer bei einem Entwurf |
| `document_id` | ID | ID des Belegs |
| `document_name` | Text | Dateiname des Belegs |
| `created_at` | Zeit | Angelegt |

### accounting_proposals

Buchungsvorschläge aus anderen Modulen.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `status` | Text | `open` (offen), `accepted` (übernommen), `rejected` (abgelehnt) oder `changed` (Quelle nach der Übernahme geändert) |
| `source_kind` | Text | Art des Objekts, aus dem der Vorschlag stammt |
| `source_id` | ID | ID dieses Objekts |
| `group_id` | ID | ID der Gruppe |
| `group_name` | Text | Name der Gruppe |
| `direction` | Text | `in` (Einnahme), `out` (Ausgabe) oder `transfer` (Umbuchung zwischen zwei Geldkonten) |
| `amount` | Dezimalzahl | Betrag in Euro, brutto |
| `occurred_on` | Datum | Tag des Kaufs |
| `text` | Text | Vorgeschlagener Buchungstext |
| `counterparty` | Text | Wer gezahlt oder das Geld bekommen hat |
| `external_reference` | Text | Rechnungsnummer |
| `money_account_id` | ID | ID des vorgeschlagenen Geldkontos |
| `money_account_name` | Text | Name des vorgeschlagenen Geldkontos |
| `document_id` | ID | ID des Belegs |
| `document_name` | Text | Dateiname des Belegs |
| `entry_id` | ID | ID der Buchung, die daraus entstand |
| `entry_number` | Text | Belegnummer dieser Buchung |
| `reason` | Text | Grund der Ablehnung |
| `withdrawn` | ja/nein | Ob es das Objekt nicht mehr gibt oder es keinen Betrag mehr hat |
| `decided_at` | Zeit | Wann zuletzt entschieden wurde |
| `decided_by_id` | ID | ID der Person, die entschieden hat |
| `decided_by_name` | Text | Ihr Name |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_proposal_lines

Die vorgeschlagene Aufteilung, etwa einer Festkasse in Speisen und Getränke.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `proposal_id` | ID | ID des Vorschlags |
| `position` | Zahl | Reihenfolge, ab 1 |
| `text` | Text | Text der Zeile |
| `ledger_account_id` | ID | ID des Sachkontos |
| `ledger_account_number` | Text | Nummer des Sachkontos |
| `cost_center_id` | ID | ID der Kostenstelle, leer ohne |
| `cost_center_code` | Text | Kürzel der Kostenstelle |
| `sphere` | Text | Bereich des Vereins: `ideal`, `asset_management`, `purpose_business`, `commercial`, leer wo keiner gilt |
| `tax_key` | Text | Steuerschlüssel: `not_taxable`, `exempt`, `exempt_counting`, `small_business`, `output_reduced`, `output_standard`, `input_reduced`, `input_standard`, `reverse_charge`, `no_input_tax` |
| `amount` | Dezimalzahl | Betrag in Euro, brutto |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_recurring_entries

Wiederkehrende Buchungen (#1004), aus denen an jedem Termin ein Entwurf entsteht.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der wiederkehrenden Buchung |
| `name` | Text | Name |
| `rhythm` | Text | Wie oft: `monthly`, `quarterly`, `half_yearly`, `yearly` |
| `next_on` | Datum | Nächster Termin |
| `due_day` | Zahl | Tag im Monat, nach dem die Termine gerechnet werden; kürzere Monate nehmen ihren letzten Tag |
| `ends_on` | Datum | Letzter Tag, für den ein Entwurf entsteht, leer ohne Ende |
| `paused` | Ja/Nein | Ob gerade keine Entwürfe entstehen |
| `direction` | Text | `in`, `out`, `transfer` |
| `amount` | Dezimalzahl | Betrag in Euro, brutto |
| `money_account_id` | ID | ID des Geldkontos |
| `money_account_name` | Text | Name des Geldkontos |
| `transfer_money_account_id` | ID | Nur bei einer Umbuchung: ID des Ziels |
| `transfer_money_account_name` | Text | Nur bei einer Umbuchung: Name des Ziels |
| `counterparty` | Text | Zahlungspartner |
| `text` | Text | Buchungstext |
| `no_document_reason` | Text | Begründung, wenn nie ein Beleg kommt |
| `created_by_id` | ID | ID der Person, die sie angelegt hat |
| `created_by_name` | Text | Name dieser Person |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_recurring_lines

Die Aufteilung, die jeder Entwurf bekommt.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `recurring_entry_id` | ID | ID der wiederkehrenden Buchung |
| `position` | Zahl | Reihenfolge, ab 1 |
| `ledger_account_id` | ID | ID des Sachkontos |
| `ledger_account_number` | Text | Nummer des Sachkontos |
| `cost_center_id` | ID | ID der Kostenstelle, leer ohne |
| `cost_center_code` | Text | Kürzel der Kostenstelle |
| `sphere` | Text | Bereich des Vereins: `ideal`, `asset_management`, `purpose_business`, `commercial`; leer für den üblichen des Sachkontos |
| `tax_key` | Text | Steuerschlüssel: `not_taxable`, `exempt`, `exempt_counting`, `small_business`, `output_reduced`, `output_standard`, `input_reduced`, `input_standard`, `reverse_charge`, `no_input_tax`; leer für den üblichen des Sachkontos |
| `amount` | Dezimalzahl | Betrag in Euro, brutto |
| `text` | Text | Text der Zeile |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_bank_imports

Die eingelesenen Kontoauszüge (#696). Die Datei selbst steht unter `accounting_documents`.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `money_account_id` | ID | ID des Geldkontos |
| `money_account_name` | Text | Name des Geldkontos |
| `document_id` | ID | ID des Belegs mit der Datei |
| `document_name` | Text | Dateiname |
| `file_format` | Text | `camt` oder `csv` |
| `starts_on` | Datum | Erster Tag |
| `ends_on` | Datum | Letzter Tag |
| `opening_balance` | Dezimalzahl | Anfangssaldo, leer, wenn die Datei keinen nennt |
| `closing_balance` | Dezimalzahl | Endsaldo, leer, wenn die Datei keinen nennt |
| `turnover` | Dezimalzahl | Summe aller Umsätze der Datei |
| `transaction_count` | Zahl | Umsätze in der Datei |
| `duplicate_count` | Zahl | Wie viele davon schon da waren |
| `ignored_count` | Zahl | Ausgelassene Zeilen |
| `created_by_id` | ID | ID der Person, die ihn eingelesen hat |
| `created_by_name` | Text | Name dieser Person |
| `created_at` | Zeit | Eingelesen |

### accounting_bank_transactions

Die Umsätze aus den Kontoauszügen. Die IBAN der Gegenseite steht nur verkürzt da.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `import_id` | ID | ID des Kontoauszugs, mit dem er zuerst kam |
| `money_account_id` | ID | ID des Geldkontos |
| `money_account_name` | Text | Name des Geldkontos |
| `position` | Zahl | Reihenfolge in der Datei, ab 0 |
| `booked_on` | Datum | Buchungstag |
| `value_date` | Datum | Wertstellung |
| `amount` | Dezimalzahl | Betrag in Euro, negativ, wenn Geld abging |
| `fee` | Dezimalzahl | Gebühr, die im Betrag steckt, leer ohne |
| `counterparty` | Text | Name der Gegenseite |
| `has_iban` | ja/nein | Ob eine IBAN gespeichert ist |
| `iban_hint` | Text | Land und letzte vier Stellen der IBAN |
| `purpose` | Text | Verwendungszweck |
| `booking_text` | Text | Art des Umsatzes laut Bank |
| `reference` | Text | Referenz der Bank |
| `payment_reference` | Text | Kennung der Zahlungsdatei (#699), leer ohne |
| `status` | Text | `open` (offen), `matched` (einer Buchung zugeordnet) oder `booked` (Buchung daraus entstanden) |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_bank_links

Welcher Umsatz zu welcher Buchung gehört.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `transaction_id` | ID | ID des Umsatzes |
| `entry_id` | ID | ID der Buchung |
| `entry_number` | Text | Belegnummer, leer bei einem Entwurf |
| `created_by_id` | ID | ID der Person, die zugeordnet hat |
| `created_by_name` | Text | Name dieser Person |
| `created_at` | Zeit | Zugeordnet |

### accounting_bank_rules

Die Bankregeln: wohin Umsätze einer IBAN oder mit einem Text gehören.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `direction` | Text | `in` (Einnahme) oder `out` (Ausgabe) |
| `has_iban` | ja/nein | Ob eine IBAN gespeichert ist |
| `iban_hint` | Text | Land und letzte vier Stellen der IBAN |
| `counterparty` | Text | Name zur IBAN |
| `search_text` | Text | Text in Name, Verwendungszweck oder Art |
| `ledger_account_id` | ID | ID des Sachkontos |
| `ledger_account_number` | Text | Nummer des Sachkontos |
| `cost_center_id` | ID | ID der Kostenstelle, leer ohne |
| `cost_center_code` | Text | Kürzel der Kostenstelle |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_expense_claims

Die Auslagen der Mitglieder (#699). Die Belege liegen unter `files/<Gruppe>/buchhaltung/expenses/`.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `number` | Zahl | Laufende Nummer im Verein |
| `label` | Text | Nummer, wie sie angezeigt wird (`AL-00017`) |
| `user_id` | ID | ID des Mitglieds, leer, wenn der Benutzer gelöscht wurde |
| `member_name` | Text | Name des Mitglieds |
| `status` | Text | `submitted` (eingereicht), `question` (Rückfrage), `second_approval` (wartet auf die zweite Freigabe), `approved` (freigegeben), `handed_over` (in einer Zahlungsdatei), `reimbursed` (erstattet), `rejected` (abgelehnt) oder `donated` (gespendet) |
| `amount` | Dezimalzahl | Betrag in Euro |
| `spent_on` | Datum | Tag auf dem Beleg |
| `purpose` | Text | Wofür das Geld war |
| `cost_center_id` | ID | ID der Kostenstelle, leer ohne |
| `cost_center_code` | Text | Kürzel der Kostenstelle |
| `has_iban` | ja/nein | Ob noch eine IBAN gespeichert ist |
| `iban_hint` | Text | Land und letzte vier Stellen der IBAN |
| `account_holder` | Text | Kontoinhaber |
| `donate` | ja/nein | Ob das Mitglied auf das Geld verzichtet |
| `filename` | Text | Dateiname des Belegs |
| `content_type` | Text | Dateityp des Belegs |
| `size` | Zahl | Größe des Belegs in Byte |
| `file` | Text | Pfad des Belegs im Archiv |
| `client_id` | ID | ID, unter der die App sie angelegt hat, leer für eine Eingabe im Web |
| `question` | Text | Letzte Rückfrage des Kassiers |
| `answer` | Text | Antwort des Mitglieds |
| `reason` | Text | Grund der Ablehnung |
| `ledger_account_id` | ID | ID des Sachkontos, leer vor der Freigabe |
| `ledger_account_number` | Text | Nummer des Sachkontos |
| `approved_at` | Zeit | Wann sie freigegeben wurde |
| `approved_by_id` | ID | ID der Person, die freigegeben hat |
| `approved_by_name` | Text | Name der Person |
| `second_approved_at` | Zeit | Wann die zweite Freigabe kam |
| `second_approved_by_id` | ID | ID der zweiten Person |
| `second_approved_by_name` | Text | Name der zweiten Person |
| `payment_id` | ID | ID der Zahlungsdatei |
| `payment_reference` | Text | Kennung der Zahlungsdatei |
| `done_at` | Zeit | Wann sie erstattet, abgelehnt oder gespendet wurde |
| `told_at` | Zeit | Wann der Kassier zuletzt dazu eine E-Mail bekam |
| `notice` | Text | Welche E-Mail an das Mitglied noch aussteht, sonst leer |
| `notice_tries` | Zahl | Wie oft Tutti diese E-Mail schon versucht hat |
| `created_by_id` | ID | ID der Person, die sie eingetragen hat |
| `created_by_name` | Text | Name der Person |
| `created_at` | Zeit | Eingereicht |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_expense_payments

Die Zahlungsdateien für Auslagen. Die Datei selbst wird nirgends gespeichert.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `reference` | Text | Kennung der Datei, steht auch bei der Bank. Nach dem Herausnehmen einer Auslage zählt sie weiter (`…-2`) |
| `money_account_id` | ID | ID des Geldkontos |
| `money_account_name` | Text | Name des Geldkontos |
| `execute_on` | Datum | Tag der Ausführung |
| `debtor_name` | Text | Name des Vereins, wie er in der Datei steht, leer bei älteren Übernahmen |
| `has_iban` | ja/nein | Ob die IBAN gespeichert ist, von der die Datei überweist |
| `iban_hint` | Text | Land und letzte vier Stellen dieser IBAN |
| `created_by_id` | ID | ID der Person, die sie erstellt hat |
| `created_by_name` | Text | Name der Person |
| `created_at` | Zeit | Erstellt oder zuletzt eine Auslage herausgenommen |

### accounting_payout_details

Bankverbindungen, die Mitglieder für die nächste Auslage gemerkt haben.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `user_id` | ID | ID des Mitglieds |
| `user_name` | Text | Name des Mitglieds |
| `iban_hint` | Text | Land und letzte vier Stellen der IBAN |
| `account_holder` | Text | Kontoinhaber |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_donation_settings

Was auf den Zuwendungsbestätigungen über den Verein steht (#700), eine Zeile. Das Bild der Unterschrift wird nicht exportiert.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `club_name` | Text | Name des Vereins laut Satzung |
| `street` | Text | Straße und Hausnummer |
| `postal_code` | Text | Postleitzahl |
| `city` | Text | Ort |
| `notice_kind` | Text | `exemption` (Freistellungsbescheid), `assessment` (Anlage zum Körperschaftsteuerbescheid) oder `statutes` (Feststellung nach § 60a AO), leer ohne |
| `notice_date` | Datum | Datum des Bescheids |
| `notice_period` | Text | Letzter Veranlagungszeitraum |
| `purposes` | Text | Geförderte Zwecke |
| `fees_deductible` | ja/nein | Ob Mitgliedsbeiträge abziehbar sind |
| `machine_reported_on` | Datum | Wann dem Finanzamt das maschinelle Verfahren angezeigt wurde |
| `signer` | Text | Name und Amt der Person, die unterschreibt |
| `has_signature` | ja/nein | Ob ein Bild der Unterschrift gespeichert ist |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_donors

Wer dem Verein etwas gespendet hat.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `person_id` | ID | ID der Person in der Kartei, leer ohne Verknüpfung |
| `user_id` | ID | ID des Mitglieds, das auf die Erstattung einer Auslage verzichtet hat, sonst leer |
| `name` | Text | Name der Person oder Firma |
| `street` | Text | Straße und Hausnummer |
| `postal_code` | Text | Postleitzahl |
| `city` | Text | Ort |
| `country` | Text | Land, leer für Deutschland |
| `email` | Text | E-Mail-Adresse |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_donations

Die Spenden an den Verein. Die Spalten von `description` bis `document_name` gibt es nur bei einer Sachspende.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `donor_id` | ID | ID des Spenders |
| `donor_name` | Text | Name des Spenders |
| `kind` | Text | `money` (Geld), `in_kind` (Sache) oder `expense_waiver` (Verzicht auf Erstattung) |
| `amount` | Dezimalzahl | Betrag oder Wert der Sache in Euro |
| `donated_on` | Datum | Tag der Spende |
| `purpose` | Text | Notiz, wofür die Spende ist |
| `entry_id` | ID | ID der Buchung mit dem Geld |
| `entry_number` | Text | Nummer der Buchung |
| `claim_id` | ID | ID der Auslage, auf deren Erstattung verzichtet wurde |
| `claim_number` | Text | Nummer der Auslage |
| `description` | Text | Genaue Bezeichnung der Sache |
| `age` | Text | Alter der Sache |
| `condition` | Text | Zustand der Sache |
| `purchase_price` | Dezimalzahl | Früherer Kaufpreis in Euro |
| `origin` | Text | `business` (aus einem Betrieb), `private` (aus dem Privatvermögen) oder `unknown` (keine Angabe) |
| `valuation` | Text | Wie der Wert ermittelt wurde |
| `document_id` | ID | ID der Unterlage zum Wert |
| `document_name` | Text | Dateiname der Unterlage |
| `created_by_id` | ID | ID der Person, die sie eingetragen hat |
| `created_by_name` | Text | Name der Person |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_donation_receipts

Die Zuwendungsbestätigungen, auch die stornierten. Die PDFs liegen unter `files/<Gruppe>/buchhaltung/donation-receipts/`.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `year` | Zahl | Jahr der Spenden |
| `number` | Zahl | Laufende Nummer im Jahr |
| `label` | Text | Nummer, wie sie auf der Bestätigung steht (`ZB-2026-0001`) |
| `kind` | Text | Amtliches Muster: `money` (Geld), `in_kind` (Sache) oder `collective` (Sammelbestätigung) |
| `donor_id` | ID | ID des Spenders |
| `donor_name` | Text | Name am Tag der Ausstellung |
| `donor_street` | Text | Straße am Tag der Ausstellung |
| `donor_postal_code` | Text | Postleitzahl am Tag der Ausstellung |
| `donor_city` | Text | Ort am Tag der Ausstellung |
| `donor_country` | Text | Land, leer für Deutschland |
| `amount` | Dezimalzahl | Bestätigter Betrag in Euro |
| `period_start` | Datum | Erster Tag des Zeitraums |
| `period_end` | Datum | Letzter Tag des Zeitraums |
| `issued_on` | Datum | Tag der Ausstellung |
| `issued_by_id` | ID | ID der Person, die sie ausgestellt hat |
| `issued_by_name` | Text | Name der Person zu diesem Zeitpunkt |
| `machine_made` | ja/nein | Ob sie ohne eigenhändige Unterschrift gilt |
| `size` | Zahl | Größe der PDF in Byte |
| `sha256` | Text | Prüfsumme der PDF |
| `file` | Text | Pfad der PDF im Archiv |
| `replaces_id` | ID | ID der stornierten Bestätigung, die sie ersetzt |
| `replaces_number` | Text | Nummer der ersetzten Bestätigung |
| `cancelled_at` | Zeit | Wann sie storniert wurde |
| `cancelled_by_id` | ID | ID der Person, die storniert hat |
| `cancelled_by_name` | Text | Name der Person |
| `cancel_reason` | Text | Grund der Stornierung |
| `mail_state` | Text | `none` (nicht verschickt), `queued` (wird verschickt), `sent` (verschickt) oder `failed` (fehlgeschlagen) |
| `mail_to` | Text | E-Mail-Adresse, an die sie ging oder geht |
| `mail_tries` | Zahl | Wie oft Tutti die E-Mail versucht hat |
| `mailed_at` | Zeit | Wann sie verschickt wurde |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_donation_receipt_items

Welche Spenden eine Bestätigung bestätigt.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `receipt_id` | ID | ID der Bestätigung |
| `receipt_number` | Text | Nummer der Bestätigung |
| `donation_id` | ID | ID der Spende |

### accounting_audits

Die Kassenprüfungen (#704), auch die laufenden. Die Prüfberichte liegen unter `files/<Gruppe>/buchhaltung/audits/`.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `label` | Text | Name des Geschäftsjahrs oder die Tage, wenn nur ein Teil geprüft wird |
| `fiscal_year_id` | ID | ID des Geschäftsjahrs |
| `fiscal_year_name` | Text | Name des Geschäftsjahrs |
| `starts_on` | Datum | Erster Tag des Prüfzeitraums |
| `ends_on` | Datum | Letzter Tag des Prüfzeitraums |
| `first_auditor_id` | ID | ID der Person, die prüft, leer, wenn ihr Konto gelöscht ist |
| `first_auditor_name` | Text | Name der Person beim Anlegen |
| `second_auditor_id` | ID | ID der zweiten Person |
| `second_auditor_name` | Text | Name der zweiten Person, leer, wenn nur eine prüft |
| `advice` | Text | Empfehlung an die Mitgliederversammlung: `discharge` (entlasten) oder `no_discharge` (nicht entlasten), leer, solange die Prüfung läuft |
| `findings` | Text | Was die Kassenprüfer selbst geschrieben haben |
| `closed_at` | Zeit | Wann die Prüfung abgeschlossen wurde |
| `closed_by_id` | ID | ID der Person, die abgeschlossen hat |
| `closed_by_name` | Text | Name der Person |
| `size` | Zahl | Größe des Prüfberichts in Byte |
| `sha256` | Text | Prüfsumme des Prüfberichts |
| `file` | Text | Pfad des Prüfberichts im Archiv |
| `created_by_id` | ID | ID der Person, die sie angelegt hat |
| `created_by_name` | Text | Name der Person |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_audit_samples

Die Stichproben der Kassenprüfungen. Eine zufällige lässt sich nachrechnen: Gezogen sind die Buchungen mit der kleinsten SHA-256-Prüfsumme über `<Startwert>:<laufende Nummer>`.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `audit_id` | ID | ID der Kassenprüfung |
| `audit_label` | Text | Name der Kassenprüfung |
| `kind` | Text | `random` (zufällig) oder `amount` (alle ab einem Betrag) |
| `seed` | Zahl | Startwert der zufälligen Auswahl |
| `size` | Zahl | Gewünschte Anzahl bei einer zufälligen Auswahl |
| `min_amount` | Dezimalzahl | Betrag in Euro, ab dem alle gezogen wurden |
| `population` | Zahl | Gebuchte Buchungen des Zeitraums in diesem Moment |
| `drawn` | Zahl | Gezogene Buchungen |
| `created_at` | Zeit | Gezogen |

### accounting_audit_marks

Was die Kassenprüfer zu einer Buchung vermerkt haben, mit Rückfrage und Antwort.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `audit_id` | ID | ID der Kassenprüfung |
| `audit_label` | Text | Name der Kassenprüfung |
| `entry_id` | ID | ID der Buchung |
| `entry_number` | Text | Belegnummer der Buchung |
| `sampled` | ja/nein | Ob die Buchung zu einer Stichprobe gehört |
| `state` | Text | `open` (gezogen, noch nicht angesehen), `checked` (geprüft), `question` (Rückfrage offen), `answered` (beantwortet) oder `finding` (beanstandet) |
| `notes` | Text | Verlauf als JSON, der älteste Vermerk zuerst: Art, Zeit, Person und Text |
| `entry_digest` | Text | Prüfsumme der Buchung, als ein Kassenprüfer sie zuletzt angesehen hat |
| `created_at` | Zeit | Angelegt |
| `updated_at` | Zeit | Zuletzt geändert |

### accounting_audit_log

Das Protokoll der Bücher (#695): wer was gebucht, geändert, storniert, festgeschrieben oder abgeschlossen hat. Jede Zeile trägt eine Prüfsumme über sich und die Zeile davor, so fällt jede nachträgliche Änderung auf.

| Spalte | Typ | Bedeutung |
|---|---|---|
| `id` | ID | ID der Zeile |
| `seq` | Zahl | Nummer der Zeile, ohne Lücken |
| `occurred_at` | Zeit | Wann |
| `actor_id` | ID | ID der Person, leer für Tutti selbst |
| `actor_name` | Text | Name der Person zu diesem Zeitpunkt |
| `action` | Text | `booked`, `updated`, `reversed`, `locked`, `period_locked`, `year_closed`, `year_deleted`, `retention_lifted`, `retention_restored`, `bank_matched`, `bank_released`, `second_approval_changed`, `vat_status_changed`, `donation_setup_changed`, `donation_signature_stored`, `donation_signature_removed`, `receipt_issued`, `receipt_cancelled`, `audit_started`, `audit_closed`, `audit_deleted`, `books_renamed` (Rechtsträger umbenannt), `books_imported` (Buchungen eines anderen Programms übernommen) oder `imported` (aus einem Kontoexport übernommen) |
| `object_kind` | Text | `buchhaltung.entry` (Buchung), `buchhaltung.document` (Beleg), `buchhaltung.fiscal_year` (Geschäftsjahr), `buchhaltung.donation_receipt` (Zuwendungsbestätigung), `buchhaltung.audit` (Kassenprüfung) oder `buchhaltung.books` (die Bücher) |
| `object_id` | ID | ID des Objekts, leer bei einem Zeitraum |
| `label` | Text | Woran man es erkennt, z. B. die Belegnummer |
| `data` | Text | Einzelheiten als JSON, bei einer Änderung alter und neuer Wert |
| `prev_hash` | Text | Prüfsumme der Zeile davor |
| `hash` | Text | Prüfsumme der Zeile (SHA-256) |
| `origin_account_id` | ID | ID des Kontos, mit der die Prüfsumme gerechnet ist: das Konto, in dem die Zeile entstand. Nach einem Umzug ist das für alte Zeilen das frühere Konto |
