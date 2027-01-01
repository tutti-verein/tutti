# Datenschutz für Betreiber

Wer Tutti für die Daten eines Vereins betreibt (selbst oder für andere), soll gegenüber einem Datenschutzbeauftragten, der Mitgliederversammlung oder einer Aufsichtsbehörde belegen können, welche Maßnahmen es gibt. Diese Seite fasst zusammen, was Tutti tut und was der Betreiber tun muss, und liefert Vorlagen für die Unterlagen, die dabei gefragt werden.

> **Kein Rechtsrat.** Die Seite beschreibt das Verhalten von Tutti und gibt Hinweise aus der Praxis. Ob eine Maßnahme ausreicht, eine Frist passt oder eine Meldung nötig ist, entscheidet der Verein mit seinem Datenschutzbeauftragten oder einer Rechtsberatung. Fristen und Zahlen in den Tabellen sind Vorschläge zum Prüfen, keine Auskunft über das Gesetz.

Die Seite ergänzt [Betrieb mit Docker](betrieb.md), [Sicherung und Updates](sicherung-und-updates.md) und [Rollen und Rechte](rollen-und-rechte.md), sie ersetzt sie nicht. Löschfristen und Auskunft in der App selbst (Mitgliederverwaltung) stehen in [Funktionen](funktionen.md).

## Was verschlüsselt ist und was nicht

| Daten | Wie gespeichert |
|---|---|
| IBAN der Mitglieder, auch für Auslagen (#699), der Geldkonten der Buchhaltung (auch an jeder Zahlungsdatei, die von ihnen abgeht) und der Zahlungspartner in Kontoauszügen (#696) | **verschlüsselt** in der Datenbank (Fernet: AES-128-CBC mit HMAC, Schlüssel `DATA_ENCRYPTION_KEY`). Die App zeigt nur Land und die letzten vier Stellen, die IBAN steht nie in API, Verlauf oder Protokoll und in keiner Tabelle des Exports. **Ausnahmen:** Die IBAN einer Auslage sehen das Mitglied selbst und wer sie überweist (`buchhaltung.buchen`), auch über die API, nie ein KI-Assistent, und die Zahlungsdatei für die Bank enthält sie. Ebenso enthält die Lastschriftdatei eines Beitragslaufs (#720) die IBANs der Zahler; sie liegt verschlüsselt in der Datenbank, herunterladen kann sie nur ein Mensch mit `mitglieder.beitraege`, und jeder Abruf wird protokolliert. Die Datei eines eingelesenen Kontoauszugs ist ein Beleg und bleibt unverändert, also mit Namen und vollständigen IBANs, im Dateispeicher und im Export. Herunterladen kann sie, wer `buchhaltung.lesen` hat. Der Kontoexport, den nur Besitzer des Kontos bekommen, enthält die IBANs der Buchhaltung (`buchhaltung.json`) und der Mitglieder (`mitglieder.json`) im Klartext, weil der Schlüssel die Installation nicht verlässt; der Import verschlüsselt sie mit dem Schlüssel der neuen (#706, #1042). Die ZIP-Datei gehört deshalb an einen geschützten Ort |
| Alles Übrige (Namen, Anschriften, Geburtsdaten, Kontakte, Bemerkung und Notiz, Qualifikationen, Ausleihen, Protokolle, Helferdaten) | **Klartext** in der Datenbank |
| Dateien (Noten, Importe, Exporte, Profilbilder, Nachweise, Dokumente) | Klartext im Dateispeicher (`TUTTI_DATA_DIR` oder S3-Bucket) |
| Sicherungen | so, wie der Betreiber sie ablegt (siehe [Dumps und Backups verschlüsseln](#dumps-und-backups-verschlüsseln)) |

Tutti verschlüsselt also nur die IBAN selbst. Postgres hat keine eingebaute Verschlüsselung der Datenbankdateien. Wer eine Kopie der Datenbank oder einer Sicherung hat, liest alles außer der IBAN. Darum gehört die Verschlüsselung des Datenträgers zu den Voraussetzungen an den Host, siehe unten.

Empfehlung für den Betrieb: Datenträgerverschlüsselung, TLS zwischen Browser und Reverse-Proxy, enge Zugriffsrechte auf Server, Dump- und Sicherungsdateien.

**Besondere Kategorien (Art. 9 DSGVO).** Angaben zur Gesundheit, Religion, Gewerkschaftszugehörigkeit und Ähnliches gehören nicht in die Bemerkung oder Notiz einer Person, nicht in eigene Felder und nicht in Protokolle. Dafür ist die App nicht ausgelegt, die Felder sind nicht verschlüsselt.

Weitere Felder zu verschlüsseln oder auf AES-256 zu wechseln ist nicht Teil von Tutti. Das wäre eine eigene Änderung mit Datenmigration.

## Voraussetzungen an den Host

Ein Compose-Volume lässt sich nicht selbst verschlüsseln. Als Voraussetzung gilt deshalb: **Datenträgerverschlüsselung unter allem, was Tutti speichert.** Das schließt die Datenbank und das Verzeichnis der Dateien (Noten, Importe, Exporte) ein.

| Betrieb | Verschlüsselung |
|---|---|
| Docker Compose auf eigenem Server | LUKS oder ZFS-Verschlüsselung auf dem Pool, der `TUTTI_DB_DIR` und `TUTTI_DATA_DIR` trägt |
| Docker Compose bei einem Cloud-Anbieter | verschlüsselte Disk des Anbieters, auch für zusätzlich eingehängte Volumes |
| Kubernetes | StorageClass mit Verschlüsselung (Cloud-Anbieter, Longhorn, Ceph RBD) oder verschlüsselte Platten der Knoten |
| Kubernetes mit CloudNativePG | die Verschlüsselung kommt aus der StorageClass der PVCs des Clusters |
| S3-Speicher für Dateien | Verschlüsselung im Ruhezustand beim Anbieter oder am Speicher einschalten, Zugriff nur mit dem Schlüssel von Tutti |

Eine Verschlüsselung des Datenträgers schützt vor Diebstahl der Platte und vor weggeworfenen Datenträgern. Sie schützt nicht vor jemandem, der auf dem laufenden Server angemeldet ist. Dafür sind Zugriffsrechte, Updates und ein eigener Benutzer für Tutti da.

## Schlüssel `DATA_ENCRYPTION_KEY` vor dem ersten Start erzeugen

Der Schlüssel muss vor dem ersten Start einer Installation mit Mitgliederverwaltung bereitstehen. Er ist ein Fernet-Schlüssel: 32 zufällige Bytes, URL-sicher mit Base64 geschrieben (44 Zeichen). Ohne laufenden Container:

```bash
# aus dem Image, es genügt ein einmaliger Lauf
docker run --rm ghcr.io/tutti-verein/tutti:<version> python -m tutti.data_crypto new

# oder ohne Docker
openssl rand -base64 32 | tr '+/' '-_'
```

Die Ausgabe gehört in die `.env.local` (`DATA_ENCRYPTION_KEY=…`) und in den Passwortmanager, nie in die `.env`, in Git oder ins Log.

**Nicht passend:** `openssl rand -hex 32`. Das Ergebnis ist kein gültiger Fernet-Schlüssel. Der Befehl ist nur für `SECRET_KEY` und `METRICS_TOKEN` richtig. Ist `DATA_ENCRYPTION_KEY` gesetzt, aber ungültig, startet Tutti trotzdem, schreibt aber beim Start eine Warnung ins Log (`DATA_ENCRYPTION_KEY is set but is no valid key`), und die Bankdaten bleiben gesperrt, bis ein gültiger Schlüssel gesetzt ist.

Der Schlüssel darf nicht verloren gehen: Eine Sicherung der Datenbank ist für die IBANs ohne ihn wertlos. Er liegt getrennt von der Sicherung der Datenbank, und das Passwort des Sicherungs-Repositorys liegt getrennt von beiden. Wechsel und Rückweg stehen unter [Secrets rotieren](betrieb.md#secrets-rotieren).

## Technische und organisatorische Maßnahmen (Art. 32)

Vorlage zum Übernehmen. Die Spalte „Stand in Tutti“ beschreibt, was die Software tut, die Spalte „Betreiber“, was der Betreiber ergänzen muss.

| Bereich | Stand in Tutti | Betreiber |
|---|---|---|
| Verschlüsselung | IBAN verschlüsselt gespeichert (siehe oben), Verbindungen über HTTPS (Cookies mit `Secure` bei `https://` als `BASE_URL`) | Datenträgerverschlüsselung, TLS am Reverse-Proxy, Schlüssel im Passwortmanager |
| Anmeldung | Nur über den OIDC-Anbieter, Tutti speichert keine Passwörter. Benutzer werden an ihrer Kennung beim Anbieter erkannt, nicht an E-Mail oder Namen | Anbieter absichern (Passkeys oder zweiter Faktor), Konten ausgeschiedener Personen sperren, siehe [Anmeldung einrichten](anmeldung.md) |
| Sitzung | Signiertes Cookie (`SECRET_KEY`), `SameSite=Lax`, Gültigkeit 30 Tage. Abmelden beendet auch die Sitzung beim Anbieter, wenn dieser das unterstützt | `SECRET_KEY` rotieren, wenn Sitzungen ungültig werden sollen ([Secrets rotieren](betrieb.md#secrets-rotieren)) |
| Rechte | Rollen und Berechtigungen je Gruppe in der App, geprüft bei jedem Aufruf, ein entzogenes Recht gilt sofort. Das Recht auf Bankdaten (`mitglieder.beitraege`) ist von der übrigen Kartei getrennt. Ein Mitglied sieht unter „Meine Daten“ die eigenen, die IBAN nur verkürzt; auf dem Blatt Minderjähriger stehen nie welche. Wer die Kartei pflegt, aber keine Bankdaten sehen darf, kann sein eigenes Konto nicht mit einer Person verbinden, die welche hat. Mit einem zweiten Konto beim Anmeldedienst und einem Zugangslink ließe sich das umgehen, das Verbinden steht aber im Verlauf der Person | Rollen sparsam vergeben, regelmäßig prüfen ([Rollen und Rechte](rollen-und-rechte.md)) |
| Mandantentrennung | Eine Installation gehört zu einem Verein. Innerhalb davon trennen Konten und Gruppen die Daten. Fremde Gruppen und Nicht-Mitglieder bekommen `404`, nicht `403`. Automatische Tests prüfen jede Route auf Mandantentrennung und Rechte | Bei Betrieb für mehrere Vereine eine eigene Installation je Verein |
| Nachvollziehbarkeit | Änderungen an Personen, Noten und Inventar stehen im Verlauf (wer, wann, welche Felder). Der Verlauf nennt bei Bankdaten nur „Bankdaten geändert“ | Logs und Zugriffslog an einem geschützten Ort aufbewahren ([Metriken und Logs](metriken-und-logs.md)), `ACCESS_LOG_CLIENT_IPS=false`, wenn Adressen nicht gespeichert werden sollen |
| Daten auf dem Handy | Die nativen Apps halten Daten für die Arbeit ohne Netz auf dem Gerät. Der Abgleich liefert nur, was das Mitglied sehen darf, und nie Bankdaten. Verliert es das Recht, bekommt die App keine Daten mehr und löscht, was sie hat, sobald sie den Server wieder erreicht | Geräte mit Sperre und Verschlüsselung verlangen, bei Verlust das Konto beim Anbieter sperren |
| Weitergabe | Nichts verlässt den Server, solange die optionalen Komponenten aus sind (siehe unten) | Optionale Komponenten nur mit Prüfung einschalten |
| Backups | Anleitung zu Sicherung und Zurückspielen in [Sicherung und Updates](sicherung-und-updates.md) | Täglich sichern, verschlüsseln, Probe-Zurückspielen |
| Updates | Releases mit Hinweisen („Was ist neu“, GitHub-Release), feste Image-Tags, Migrationen laufen beim Start. Tutti ist eine Beta | Tag bewusst anheben, vorher sichern. Host, Docker, Postgres und Anmeldedienst zeitnah aktualisieren |
| Zugriff auf den Server | Der Container läuft nicht als root (`PUID`/`PGID`), die Compose veröffentlicht keinen Port | SSH-Zugang nur mit Schlüssel, Rechte auf `.env.local`, Dumps und Datenverzeichnis nur für den Besitzer, Docker-Socket nie in Container einhängen |
| Wiederherstellung | Dump und Dateien lassen sich auf einem neuen Server zurückspielen | Probe-Zurückspielen vierteljährlich, Zeit bis zum Wiederanlauf festlegen |

## Verzeichnis der Verarbeitungstätigkeiten

Vorlage, je Modul eine Zeile. Zweck, Rechtsgrundlage und Empfänger legt der Verein fest. Die Spalten nennen, was Tutti speichert und wer es sehen darf. Die Module sind je Gruppe ein- und ausschaltbar, ein ausgeschaltetes Modul speichert nichts Neues.

| Modul | Betroffene | Daten | Wer sieht es | Löschung |
|---|---|---|---|---|
| Anmeldung | alle, die sich anmelden | Kennung beim Anbieter, Anzeigename, E-Mail-Adresse, Profilbild, letzter Login, Mitgliedschaften und Rollen | Vorstand der Gruppe, App-Admin | mit dem Löschen des Kontos, Benutzer bleiben darüber hinaus bestehen |
| Noten | Mitglieder, Stimmen | Notensätze, Stimmen, Zuordnung von Stimmen zu Mitgliedern, Ausleihen, Notizen, Notenanfragen mit Grund und Bemerkung (wer welche Stimme auf Papier braucht, auch Personen ohne Konto, #1467) | Mitglieder der Gruppe, Rechte nach Rolle; Notenanfragen nur die Person selbst und wer `noten.schreiben` hat | mit der Gruppe oder dem Konto, Notenanfragen früher (siehe Löschfristen) |
| Inventar | Mitglieder | Gegenstände, Ausgaben an Personen, Verlauf | `inventar.lesen`, eigene Ausrüstung mit `inventar.eigene` | mit der Gruppe oder dem Konto |
| Organisation | Mitglieder, Helfer | Projekte, Aufgaben, Helferkartei (Name, Telefon, E-Mail), Schichtpläne, Mitbringlisten, Feedback, Kassen von Veranstaltungen (wer gezählt und bestätigt hat, #698) | `organisation.*` nach Recht, Helfer ohne Mitglied nur die Organisation | Helfer nach der Frist der Helferkartei (siehe Löschfristen), sonst mit der Gruppe |
| Ausschuss | Ausschussmitglieder, Mitglieder bei Versammlungen | Sitzungen, Protokolle, Beschlüsse, Anwesenheit, Wahlen, Ämter; von Hand eingetragene Geburtstage Dritter (werden ein Jahr nach dem Tag gelöscht und stehen in keinem Protokoll, das seit dem 23.12.2026 abgeschlossen wurde); Schreiben mit Ansprechpersonen anderer Vereine (von Hand gelöscht) | `ausschuss.*`, vertrauliche Teile nur mit Recht | mit der Gruppe oder dem Konto |
| Adressbuch (Ausschuss, Buchhaltung) | Ansprechpersonen anderer Vereine und Firmen | Name, Anschrift, E-Mail-Adresse, Anrede, Notiz | `ausschuss.lesen` oder `buchhaltung.buchen` | von Hand, sonst mit der Gruppe oder dem Konto |
| Mitgliederverwaltung | Mitglieder, Angehörige | Stammdaten, Anschrift, Geburtstag, Kontakte, Status, Bereiche, Funktionen, Instrumente, Ehrungen, Qualifikationen mit Nachweisen, Einwilligungen, Beziehungen, eigene Felder; mit `mitglieder.beitraege` Beiträge, Bankdaten (IBAN verschlüsselt), SEPA-Mandate, Beitragsläufe mit Forderungen und Lastschriften (#720) | `mitglieder.*` nach Recht | Löschfrist nach Austritt (siehe Löschfristen), Auskunft als PDF und JSON |
| Buchhaltung | Mitglieder mit Auslagen, Zahlungspartner, Spender, Personen auf Belegen | Buchungen, Belege, Kontoauszüge, Auslagen (Betrag, Zweck, Beleg, IBAN verschlüsselt, #699), Spenden mit Name, Anschrift und E-Mail-Adresse der Spender, Zuwendungsbestätigungen, Bild der Unterschrift (#700) | `buchhaltung.*` nach Recht, eigene Auslagen mit `buchhaltung.auslagen` | Aufbewahrungsfrist der Bücher, IBAN früher (siehe Löschfristen) |
| Import | Mitglieder, die Noten hochladen | Hochgeladene Dateien, Importaufträge | `import.verwenden` | Dateien nach dem Import je nach Einstellung |

**Mehrere Rechtsträger in einem Konto (#1390).** Verein und Förderverein sind zwei Rechtsträger und damit in der Regel zwei Verantwortliche, auch wenn sie dasselbe Konto nutzen. Ihre Bücher sind getrennt: Zugriff geben nur die Rollen der jeweils führenden Gruppe. Die Mitgliederkartei ist dagegen gemeinsam, wer sie lesen darf, sieht die Personen beider, und wer Beiträge verwaltet, die Mandate für beide (#1391). Zu klären ist deshalb, ob beide gemeinsam verantwortlich sind (Art. 26, Vereinbarung) oder einer die Daten im Auftrag des anderen verarbeitet (Art. 28), und das Verzeichnis nennt die Verarbeitungen bei beiden. Wer keine gemeinsame Kartei will, legt für den zweiten Rechtsträger ein eigenes Konto an.

Die Tabelle ist ein Gerüst. Wer sie übernimmt, ergänzt Zweck, Rechtsgrundlage, Empfänger, Drittlandübermittlung und Löschfrist des Vereins.

## Löschfristen je Datenart

Vorschläge zum Prüfen. Die Spalte „In Tutti“ nennt, was die App einstellbar macht oder von selbst tut.

| Datenart | In Tutti | Vorschlag zum Prüfen |
|---|---|---|
| Ausgetretene Mitglieder | Frist nach dem Austritt in *Mitgliederverwaltung → Verwaltung → Datenschutz*, Vorgabe 24 Monate. Danach weist die App auf die Löschung hin, gelöscht wird per Klick | Frist zur Satzung und zur Praxis des Vereins passend einstellen |
| Verstorbene | Frist einstellbar oder leer, Verstorbene bleiben dann für die Chronik. Sie geht der Frist nach dem Austritt vor | Mit Angehörigen und Satzung klären |
| Chronik nach dem Löschen | einstellbar: Name, Nummer, Ehrungen und Zeiträume bleiben. Wer danach neue Daten bekommt, wird wieder zum Löschen fällig. Im Verlauf bleiben nur die Werte dieser Angaben. | Nur, was für die Vereinsgeschichte nötig ist |
| Qualifikationen und Nachweise | werden mit „Daten löschen“ der Person entfernt, samt Nachweisen | Nachweise nur so lange, wie der Zweck besteht (etwa Gültigkeit einer Qualifikation) |
| Bankdaten | werden mit „Daten löschen“ entfernt | Nach dem Austritt und dem letzten Einzug nicht länger als nötig |
| SEPA-Mandate | gelten als verfallen, wenn sie 36 Monate nicht benutzt wurden, und werden mit „Daten löschen“ entfernt | Aufbewahrungsfrist nach dem letzten Einzug mit dem Kreditinstitut und dem Steuerberater klären |
| Beitragsbuchungen | bleiben in der Buchhaltung | gesetzliche Aufbewahrungsfristen für Buchungen und Belege gelten dort |
| Beitragsläufe, berechnete Beiträge und Lastschriften (#720) | bleiben mit Name, Mitgliedsnummer, Kontoinhaber, Betrag und Mandatsreferenz stehen, auch wenn die Person gelöscht wird; eine IBAN steht nicht darin. Der Grund eines Erlasses (#1225) wird mit den Daten der Person gelöscht. Die Datei für die Bank enthält die IBANs aller Zahler und liegt verschlüsselt in der Datenbank, jeder Abruf steht im Zugriffsprotokoll. Eine Frist zum Löschen gibt es in Tutti noch nicht | Rechtsgrundlage ist die gesetzliche Aufbewahrungspflicht für Buchungsunterlagen (§ 147 AO, Art. 17 Abs. 3 lit. b DSGVO). Die Dauer mit dem Steuerberater klären |
| Buchungen, Belege, Kontoauszüge und Protokoll der Bücher (#695, #696) | zehn Jahre nach dem Ende des Kalenderjahrs, in dem das Geschäftsjahr endet. Danach weist die App darauf hin, gelöscht wird per Klick. Namen in Buchungen und im Protokoll bleiben so lange stehen, auch wenn das Benutzerkonto gelöscht ist. Die Rechnung eines gebuchten Kaufs bleibt so lange, auch wenn sie beim Notensatz oder Gegenstand gelöscht wird (#697). Dasselbe gilt für die Kassenabrechnung einer Veranstaltung mit den Namen der Zählenden und Bestätigenden (#698) und für Kassenprüfungen mit Prüfbericht, den Namen der Kassenprüfer, Rückfragen und Antworten (#704) | Rechtsgrundlage ist die gesetzliche Aufbewahrungspflicht (§ 147 AO, Art. 17 Abs. 3 lit. b DSGVO). Kürzere Fristen für Belege mit dem Steuerberater klären |
| Auslagen der Mitglieder (#699) | Die IBAN löscht Tutti bei Ablehnung oder Spende sofort, samt Kontoinhaber, sonst 90 Tage nach der Erstattung. Die Auslage mit Name, Zweck, Beleg, Kontoinhaber und den letzten vier Stellen der IBAN geht mit dem Geschäftsjahr nach zehn Jahren. Bis zur Freigabe und nach einer Ablehnung löscht das Mitglied sie selbst. Die gemerkte Bankverbindung löscht es jederzeit, spätestens geht sie mit dem Benutzerkonto. Entwürfe (#707) sieht nur das Mitglied, sie enthalten keine Bankdaten, und Tutti löscht sie samt Beleg ein Jahr nach der letzten Änderung | Der Beleg gehört zur Buchung, für ihn gilt die gesetzliche Aufbewahrungspflicht |
| Spender und Zuwendungsbestätigungen (#700) | Eine Bestätigung bleibt mit PDF, Name und Anschrift zehn Jahre nach dem Ende des Jahres, in dem sie ausgestellt wurde, auch eine stornierte. Spende und Spender gehen mit dem Geschäftsjahr, sobald keine Bestätigung sie mehr braucht. Ein Spender ohne Spenden lässt sich jederzeit löschen. Ist er mit der Mitgliederkartei verknüpft, behält er seine Kopie von Name und Anschrift auch nach „Daten löschen“ der Person. Das Bild der Unterschrift löscht der Verein jederzeit in der Einrichtung, auf ausgestellten Bestätigungen bleibt es | Rechtsgrundlage ist die Pflicht, ein Doppel aufzubewahren (§ 50 Abs. 7 EStDV, Art. 17 Abs. 3 lit. b DSGVO). Wer die Kartei nicht lesen darf, sieht mit `buchhaltung.lesen` trotzdem die Anschrift verknüpfter Spender |
| Daten in anderen Modulen | gehen mit, wenn eine Person der Kartei gelöscht oder ihre Daten entfernt werden (#1152), in allen Gruppen des Vereins und auch bei ausgeschaltetem Modul: Auf der Helferkarte werden Telefon, E-Mail und Notiz geleert, auf Wunsch wird die ganze Karte gelöscht. Das gilt auch für Karten früherer Mitglieder. Name und Zuordnung bleiben, ebenso Notiz und Wünsche an Anfragen. Bei zurückgegebenen Ausleihen steht statt des Namens „Gelöschte Person“, der Kontakt wird geleert, auch im Verlauf des Gegenstands, selbst wenn dieser inzwischen gelöscht ist. Nur bei Gegenständen, die vor diesem Stand gelöscht wurden, bleibt der Name eines Mitglieds im Verlauf stehen. Notenanfragen (#1467) werden gelöscht, solche mit nur gleichem Namen nennt der Dialog als Hinweis. Ein Geburtstag beim Ausschuss wird gelöscht, wenn Name und Tag genau passen. Solange etwas ausgeliehen ist, geht das Löschen nicht. Der Dialog nennt vorher, was gefunden wurde, ohne Recht im anderen Modul nur die Anzahl. Ausleihen ohne Verbindung zur Kartei (nur ein Name eingetragen) ändert Tutti nicht automatisch: Bei genau gleichem Namen nennt der Dialog sie als Hinweis, prüfen muss sie der Verein selbst. Bemerkungen an Ausleihen und in Verläufen bleiben. Endete eine Mitgliedschaft vor diesem Stand, fehlt die Verbindung: Eine solche Helferkarte findet Tutti nicht, für sie gilt die Frist der Helferkartei. Ausleihen und Helferkarten eines Kontos zählen auch nach dem Lösen der Verknüpfung zur bisherigen Person, außer beim Lösen ist „Die Verknüpfung war falsch“ gewählt. Was seit dem Ende einer Mitgliedschaft bei der Person vermerkt ist, ändert der Haken nicht. Endet mit dem Lösen eine Mitgliedschaft aus der Kartei, haben ihre Ausleihen und Helferkarten mit dem Haken keine Verbindung mehr, auch nicht, wenn das Konto danach mit der richtigen Person verknüpft wird: Ausleihen nennt der Dialog dann nur als Hinweis bei gleichem Namen, Helferkarten findet Tutti nicht. Der Haken steht im Verlauf der Person und im Änderungsprotokoll der Rollen. Bekommt das Konto eine andere Person, zählen die Sachen seiner laufenden Mitgliedschaften zu dieser, auch bei einem gemeinsamen Familienkonto. Beim Kontoumzug (Export und Import) verlieren Ausleihen, ihr Verlauf und Helferkarten die Verbindung zur Kartei, beim Umzug einer Gruppe in einen anderen Verein verlieren sie Ausleihen und Helferkarten | Keine Namen oder Kontakte in Bemerkungen schreiben. Fällige Löschungen vor einem Umzug und vor dem Umhängen eines Familienkontos erledigen |
| Notenanfragen (#1467) | Übergebene und abgelehnte löscht Tutti von selbst nach einem Jahr, alle eines Mitglieds mit dem Ende seiner Mitgliedschaft. Offene für Personen ohne Konto bleiben, bis der Notenwart sie erledigt oder löscht | keine Einstellung nötig |
| Helfer ohne Mitgliedschaft | Frist in der Helferkartei, Personen ohne Anfrage und Einsatz werden zum Löschen vorgeschlagen | Frist je nach Veranstaltungsrhythmus |
| Konten und Gruppen | endgültiges Löschen durch den App-Admin ist nicht umkehrbar, entfernt Gruppen, Daten und Dateien | Vorher exportieren, wenn der Verein die Daten braucht |
| Antworten der API auf Anfragen mit `Idempotency-Key` (#1061) | 7 Tage, damit eine App nach einem Funkloch nichts doppelt anlegt. Sie können personenbezogene Daten enthalten, auch solche, die inzwischen gelöscht sind, und liegen verschlüsselt mit einem aus `SECRET_KEY` abgeleiteten Schlüssel | keine Einstellung nötig |
| Zugriffslog | Logs rotieren nach den Einstellungen von Docker und Reverse-Proxy | Aufbewahrung festlegen, Adressen mit `ACCESS_LOG_CLIENT_IPS=false` weglassen |
| Sicherungen | behalten gelöschte Daten, bis sie ablaufen | Aufbewahrung so kurz wählen, dass die Löschfrist des Vereins nicht ausgehebelt wird (zum Beispiel 7 tägliche, 4 wöchentliche, 12 monatliche Stände, siehe [Sicherung und Updates](sicherung-und-updates.md#ablauf-und-aufbewahrung)). Wird eine Sicherung zurückgespielt, die Löschungen danach erneut ausführen |

Auskunft nach Art. 15 liefert die App aus dem Stammblatt einer Person („Auskunft (PDF)“ und „Auskunft (JSON)“, Recht `mitglieder.bearbeiten`). Sie umfasst auch, was Buchhaltung, Ausschuss und Organisation über die Person führen. Was nicht darin steht, nennt ihr letzter Abschnitt „Nicht enthalten“ mit dem Grund. Vor der Herausgabe diesen Abschnitt durchgehen: Fehlt etwas wegen eines Rechts, ruft jemand mit diesem Recht die Auskunft ab, und Protokolle des Ausschusses müssen von Hand nach dem Namen durchsucht werden. Der Kontoexport liefert die Daten eines Kontos zur Mitnahme, siehe [Tabellenexport](export.md).

## Dumps und Backups verschlüsseln

Ein Datenbank-Dump (`pg_dump`, `pg_dumpall`) enthält alle Stammdaten im Klartext, nur die IBAN bleibt verschlüsselt. Ein Dump gehört deshalb nie unverschlüsselt auf einen fremden oder gemeinsam genutzten Speicher.

- Ein Dump liegt nur mit `chmod 600` (`umask 077` beim Erzeugen) und nur auf verschlüsseltem Speicher, bis er weggeräumt ist.
- Ein einmaliger Dump vor einem Update (etwa einem Postgres-Major-Update) wird nach der Prüfung gelöscht, nicht dauerhaft behalten.
- Sicherungen gehören in ein **verschlüsseltes Repository**, zum Beispiel mit restic oder Borg (Beispiel in [Sicherung und Updates](sicherung-und-updates.md#ablauf-und-aufbewahrung)). Das Passwort des Repositorys liegt im Passwortmanager, getrennt vom Backup und getrennt von `DATA_ENCRYPTION_KEY`.
- Ein Backup außer Haus ist nur dann eines, wenn es zurückgespielt werden kann: Das Passwort des Repositorys und `DATA_ENCRYPTION_KEY` müssen auch dann verfügbar sein, wenn der Server selbst weg ist.
- Die Dateien (`TUTTI_DATA_DIR`) und der S3-Bucket gehören in dieselbe Sicherung und denselben Schutz.

## Optionale Komponenten und Dritte

Tutti schickt von sich aus keine Daten an Dritte. Diese Komponenten sind aus und ändern das:

| Komponente | Was an wen geht | Vorsorge |
|---|---|---|
| Gravatar-Fallback (`GRAVATAR_FALLBACK=true`) | Hash der E-Mail-Adresse und Adresse des Servers an Gravatar, bei jedem Login | in der Datenschutzerklärung nennen, siehe [Profilbilder](profilbilder.md) |
| KI-Bilderkennung beim Import (`IMPORT_VISION_ENDPOINT`) | oberer Seitenbereich nicht erkannter Seiten an den eingetragenen Endpunkt | möglichst ein eigener Endpunkt, sonst Auftragsverarbeitung mit dem Anbieter, siehe [Komponenten](komponenten.md#ki-bilderkennung-beim-import) |
| E-Mail-Versand (`SMTP_HOST`) | Empfängeradresse und Inhalt der Mitteilungen an den Relay | Relay des Vereins oder Anbieter mit Vertrag |
| Anmeldeanbieter (OIDC) | Kennung, Name und E-Mail der Anmeldenden liegen dort | bei Entra ID oder einem fremden Anbieter Verträge des Anbieters prüfen |
| S3-Speicher | alle Dateien liegen beim Anbieter des Speichers | Vertrag, Standort, Verschlüsselung am Speicher |
| Metriken (`METRICS_ENABLED=true`) | Zähler ohne Personenbezug, nur lesbar mit `METRICS_TOKEN` | Token geheim halten |
| MCP-Server | Inhalte, die ein KI-Assistent in Tutti abruft, gehen an dessen Anbieter | pro Mitglied per OAuth, Rechte des Mitglieds gelten, Anbieter des Assistenten prüfen ([MCP-Server](mcp.md)) |

## Auftragsverarbeitung beim Betrieb für andere

Betreibt jemand Tutti für einen anderen Verein (Hosting für Dritte), verarbeitet er dessen Daten im Auftrag. Dann braucht es einen Vertrag zur Auftragsverarbeitung (Art. 28) zwischen dem Verein (Verantwortlicher) und dem Betreiber (Auftragsverarbeiter). Der Vertrag regelt unter anderem:

- Gegenstand, Dauer, Art und Zweck der Verarbeitung und die Arten der Daten (siehe die Tabelle oben),
- Weisungen des Vereins, Verschwiegenheit der Personen, die Zugriff haben,
- die Maßnahmen aus Art. 32 (die Tabelle oben ist die Anlage),
- Unterauftragsverarbeiter, etwa das Rechenzentrum, den Anbieter des S3-Speichers oder des Sicherungsspeichers,
- Hilfe bei Auskunft, Löschung und Meldung von Datenpannen,
- Rückgabe oder Löschung aller Daten, auch aus Sicherungen, am Ende des Vertrags.

Pro Verein eine eigene Installation mit eigenem Schlüssel `DATA_ENCRYPTION_KEY`, eigener Datenbank und eigenem Backup-Repository erleichtert es, alle Daten eines Vereins am Ende zurückzugeben oder zu löschen. Betreibt ein Verein Tutti selbst, ist kein solcher Vertrag nötig, außer mit den Anbietern der Komponenten oben.

## Meldeweg bei Datenpannen

Eine Datenpanne ist jede Verletzung, bei der Daten verloren gehen, offengelegt oder verändert werden, etwa ein gestohlener Server, eine abhandengekommene Sicherung, ein falsch freigegebener Link oder ein übernommenes Konto. Vorlage für den Ablauf:

1. **Erkennen und festhalten.** Wer eine Panne bemerkt, meldet sie sofort an die im Verein genannte Stelle (Vorstand, Datenschutzbeauftragter), mit Zeitpunkt und Beobachtung. Hinweise liefern das Log der App (`X-Request-Id`, siehe [Metriken und Logs](metriken-und-logs.md)) und das Log des Reverse-Proxys.
2. **Eindämmen.** Betroffene Zugänge sperren, Secrets des Betroffenen rotieren (Reihenfolge und Rückweg in [Secrets rotieren](betrieb.md#secrets-rotieren)): `SECRET_KEY` (alle Sitzungen enden), Client-Secret des Anbieters, Datenbankpasswort, bei einem gestohlenen Server auch `DATA_ENCRYPTION_KEY` mit `rekey`. Bei einem übernommenen Konto die Rollen entziehen, im Anbieter das Konto sperren.
3. **Bewerten.** Welche Daten, wie viele Personen, wie hoch ist das Risiko? Waren die Daten verschlüsselt (die IBAN ja, alles andere nur mit Datenträgerverschlüsselung bei einem Diebstahl der Platte)?
4. **Melden.** Eine Verletzung, die ein Risiko für Betroffene darstellt, ist an die zuständige Aufsichtsbehörde zu melden, in der Regel innerhalb von 72 Stunden nach Bekanntwerden (Art. 33). Bei hohem Risiko werden auch die Betroffenen benachrichtigt (Art. 34). Beim Betrieb für andere meldet der Betreiber unverzüglich dem Verein, der Verein meldet weiter.
5. **Dokumentieren.** Jede Panne wird festgehalten, auch wenn sie nicht gemeldet wird: was, wann, Folgen, Maßnahmen. Danach prüfen, was künftig dagegen hilft, und die Maßnahmen oben anpassen.

Kontaktdaten der Aufsichtsbehörde, des Datenschutzbeauftragten und der Ansprechpartner trägt der Verein hier ein, die Seite enthält bewusst keine.
