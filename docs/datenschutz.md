# Datenschutz für Betreiber

Wer Tutti für die Daten eines Vereins betreibt (selbst oder für andere), soll gegenüber einem Datenschutzbeauftragten, der Mitgliederversammlung oder einer Aufsichtsbehörde belegen können, welche Maßnahmen es gibt. Diese Seite fasst zusammen, was Tutti tut und was der Betreiber tun muss, und liefert Vorlagen für die Unterlagen, die dabei gefragt werden.

> **Kein Rechtsrat.** Die Seite beschreibt das Verhalten von Tutti und gibt Hinweise aus der Praxis. Ob eine Maßnahme ausreicht, eine Frist passt oder eine Meldung nötig ist, entscheidet der Verein mit seinem Datenschutzbeauftragten oder einer Rechtsberatung. Fristen und Zahlen in den Tabellen sind Vorschläge zum Prüfen, keine Auskunft über das Gesetz.

Die Seite ergänzt [Betrieb mit Docker](betrieb.md), [Sicherung und Updates](sicherung-und-updates.md) und [Rollen und Rechte](rollen-und-rechte.md), sie ersetzt sie nicht. Löschfristen und Auskunft in der App selbst (Mitgliederverwaltung) stehen in [Funktionen](funktionen.md).

## Was verschlüsselt ist und was nicht

| Daten | Wie gespeichert |
|---|---|
| IBAN der Mitglieder | **verschlüsselt** in der Datenbank (Fernet: AES-128-CBC mit HMAC, Schlüssel `DATA_ENCRYPTION_KEY`). Die App zeigt nur Land und die letzten vier Stellen, die IBAN steht nie in API, Export, Verlauf oder Protokoll |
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
| Rechte | Rollen und Berechtigungen je Gruppe in der App, geprüft bei jedem Aufruf, ein entzogenes Recht gilt sofort. Das Recht auf Bankdaten (`mitglieder.beitraege`) ist von der übrigen Kartei getrennt | Rollen sparsam vergeben, regelmäßig prüfen ([Rollen und Rechte](rollen-und-rechte.md)) |
| Mandantentrennung | Eine Installation gehört zu einem Verein. Innerhalb davon trennen Konten und Gruppen die Daten. Fremde Gruppen und Nicht-Mitglieder bekommen `404`, nicht `403`. Automatische Tests prüfen jede Route auf Mandantentrennung und Rechte | Bei Betrieb für mehrere Vereine eine eigene Installation je Verein |
| Nachvollziehbarkeit | Änderungen an Personen, Noten und Inventar stehen im Verlauf (wer, wann, welche Felder). Der Verlauf nennt bei Bankdaten nur „Bankdaten geändert“ | Logs und Zugriffslog an einem geschützten Ort aufbewahren ([Metriken und Logs](metriken-und-logs.md)), `ACCESS_LOG_CLIENT_IPS=false`, wenn Adressen nicht gespeichert werden sollen |
| Weitergabe | Nichts verlässt den Server, solange die optionalen Komponenten aus sind (siehe unten) | Optionale Komponenten nur mit Prüfung einschalten |
| Backups | Anleitung zu Sicherung und Zurückspielen in [Sicherung und Updates](sicherung-und-updates.md) | Täglich sichern, verschlüsseln, Probe-Zurückspielen |
| Updates | Releases mit Hinweisen („Was ist neu“, GitHub-Release), feste Image-Tags, Migrationen laufen beim Start. Tutti ist noch Alpha | Tag bewusst anheben, vorher sichern. Host, Docker, Postgres und Anmeldedienst zeitnah aktualisieren |
| Zugriff auf den Server | Der Container läuft nicht als root (`PUID`/`PGID`), die Compose veröffentlicht keinen Port | SSH-Zugang nur mit Schlüssel, Rechte auf `.env.local`, Dumps und Datenverzeichnis nur für den Besitzer, Docker-Socket nie in Container einhängen |
| Wiederherstellung | Dump und Dateien lassen sich auf einem neuen Server zurückspielen | Probe-Zurückspielen vierteljährlich, Zeit bis zum Wiederanlauf festlegen |

## Verzeichnis der Verarbeitungstätigkeiten

Vorlage, je Modul eine Zeile. Zweck, Rechtsgrundlage und Empfänger legt der Verein fest. Die Spalten nennen, was Tutti speichert und wer es sehen darf. Die Module sind je Gruppe ein- und ausschaltbar, ein ausgeschaltetes Modul speichert nichts Neues.

| Modul | Betroffene | Daten | Wer sieht es | Löschung |
|---|---|---|---|---|
| Anmeldung | alle, die sich anmelden | Kennung beim Anbieter, Anzeigename, E-Mail-Adresse, Profilbild, letzter Login, Mitgliedschaften und Rollen | Vorstand der Gruppe, App-Admin | mit dem Löschen des Kontos, Benutzer bleiben darüber hinaus bestehen |
| Noten | Mitglieder, Stimmen | Notensätze, Stimmen, Zuordnung von Stimmen zu Mitgliedern, Ausleihen, Notizen | Mitglieder der Gruppe, Rechte nach Rolle | mit der Gruppe oder dem Konto |
| Inventar | Mitglieder | Gegenstände, Ausgaben an Personen, Verlauf | `inventar.lesen`, eigene Ausrüstung mit `inventar.eigene` | mit der Gruppe oder dem Konto |
| Organisation | Mitglieder, Helfer | Projekte, Aufgaben, Helferkartei (Name, Telefon, E-Mail), Schichtpläne, Mitbringlisten, Feedback | `organisation.*` nach Recht, Helfer ohne Mitglied nur die Organisation | Helfer nach der Frist der Helferkartei (siehe Löschfristen), sonst mit der Gruppe |
| Ausschuss | Ausschussmitglieder, Mitglieder bei Versammlungen | Sitzungen, Protokolle, Beschlüsse, Anwesenheit, Wahlen, Ämter | `ausschuss.*`, vertrauliche Teile nur mit Recht | mit der Gruppe oder dem Konto |
| Mitgliederverwaltung | Mitglieder, Angehörige | Stammdaten, Anschrift, Geburtstag, Kontakte, Status, Bereiche, Funktionen, Instrumente, Ehrungen, Qualifikationen mit Nachweisen, Einwilligungen, Beziehungen, eigene Felder; mit `mitglieder.beitraege` Beiträge, Bankdaten (IBAN verschlüsselt), SEPA-Mandate | `mitglieder.*` nach Recht | Löschfrist nach Austritt (siehe Löschfristen), Auskunft als PDF und JSON |
| Import | Mitglieder, die Noten hochladen | Hochgeladene Dateien, Importaufträge | `import.verwenden` | Dateien nach dem Import je nach Einstellung |

Die Tabelle ist ein Gerüst. Wer sie übernimmt, ergänzt Zweck, Rechtsgrundlage, Empfänger, Drittlandübermittlung und Löschfrist des Vereins.

## Löschfristen je Datenart

Vorschläge zum Prüfen. Die Spalte „In Tutti“ nennt, was die App einstellbar macht oder von selbst tut.

| Datenart | In Tutti | Vorschlag zum Prüfen |
|---|---|---|
| Ausgetretene Mitglieder | Frist nach dem Austritt in *Mitgliederverwaltung → Verwaltung → Datenschutz*, Vorgabe 24 Monate. Danach weist die App auf die Löschung hin, gelöscht wird per Klick | Frist zur Satzung und zur Praxis des Vereins passend einstellen |
| Verstorbene | Frist einstellbar oder leer, Verstorbene bleiben dann für die Chronik | Mit Angehörigen und Satzung klären |
| Chronik nach dem Löschen | einstellbar: Name, Nummer, Ehrungen und Zeiträume bleiben | Nur, was für die Vereinsgeschichte nötig ist |
| Qualifikationen und Nachweise | werden mit „Daten löschen“ der Person entfernt, samt Nachweisen | Nachweise nur so lange, wie der Zweck besteht (etwa Gültigkeit einer Qualifikation) |
| Bankdaten | werden mit „Daten löschen“ entfernt | Nach dem Austritt und dem letzten Einzug nicht länger als nötig |
| SEPA-Mandate | gelten als verfallen, wenn sie 36 Monate nicht benutzt wurden, und werden mit „Daten löschen“ entfernt | Aufbewahrungsfrist nach dem letzten Einzug mit dem Kreditinstitut und dem Steuerberater klären |
| Beitragsbuchungen | bleiben in der Buchhaltung | gesetzliche Aufbewahrungsfristen für Buchungen und Belege gelten dort |
| Helfer ohne Mitgliedschaft | Frist in der Helferkartei, nicht mehr angefragte Personen werden zum Löschen vorgeschlagen | Frist je nach Veranstaltungsrhythmus |
| Konten und Gruppen | endgültiges Löschen durch den App-Admin ist nicht umkehrbar, entfernt Gruppen, Daten und Dateien | Vorher exportieren, wenn der Verein die Daten braucht |
| Zugriffslog | Logs rotieren nach den Einstellungen von Docker und Reverse-Proxy | Aufbewahrung festlegen, Adressen mit `ACCESS_LOG_CLIENT_IPS=false` weglassen |
| Sicherungen | behalten gelöschte Daten, bis sie ablaufen | Aufbewahrung so kurz wählen, dass die Löschfrist des Vereins nicht ausgehebelt wird (zum Beispiel 7 tägliche, 4 wöchentliche, 12 monatliche Stände, siehe [Sicherung und Updates](sicherung-und-updates.md#ablauf-und-aufbewahrung)). Wird eine Sicherung zurückgespielt, die Löschungen danach erneut ausführen |

Auskunft nach Art. 15 liefert die App aus dem Stammblatt einer Person („Auskunft (PDF)“ und „Auskunft (JSON)“, Recht `mitglieder.bearbeiten`). Der Kontoexport liefert die Daten eines Kontos zur Mitnahme, siehe [Tabellenexport](export.md).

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
