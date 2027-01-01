# Abläufe

Typische Abläufe für die App, jeweils mit den Aufrufen in der richtigen Reihenfolge. Einzelheiten zu jedem Aufruf stehen in [endpunkte.md](endpunkte.md), die Grundlagen in der [README](README.md).

## Server hinzufügen und anmelden

Die App kennt keinen festen Server. Jede Installation ist ein eigener Server (Self-Host), die App unterscheidet sie nur durch die Adresse.

1. Der Benutzer gibt die Adresse ein (`https://noten.example.org`) oder scannt einen QR-Code, der sie enthält. Die App ergänzt ein fehlendes `https://` und entfernt einen Pfad oder `/` am Ende. Der Setup-Code auf der Profilseite der Weboberfläche enthält `<BASE_URL>/app` (öffentliche Seite mit Anleitung, Bild unter `/app/qr.svg`) und wird wie eine eingegebene Adresse behandelt: Der Pfad `/app` fällt weg, weiter mit `GET /api/v1/server`. Kennt die App den Server schon, legt sie nichts Neues an und wechselt bei Bedarf nur zu diesem Server.
2. `GET <adresse>/api/v1/server` ohne Token. Antwortet der Server nicht mit `200` und einem gültigen [`ServerInfo`](modelle.md#serverinfo), ist dort kein Tutti oder die API ist aus (`404`). Steht `v1` nicht in `api_versions`, passt die App nicht zum Server.
3. Das Discovery-Dokument von `discovery_url` laden. Sein `issuer` muss gleich `ServerInfo.issuer` sein, sonst bricht die App ab.
4. Anmelden mit Authorization Code und PKCE: `authorization_endpoint` aus der Discovery, `client_id` und `scopes` aus `ServerInfo` (die Scopes immer von dort nehmen, nie fest in der App, sie unterscheiden sich je nach Anbieter), Redirect auf das feste Schema der App (`tutti://oauth`, fest in der App; `ServerInfo.app_redirect_uri` liefert denselben Wert, weicht er ab, zeigt die App einen Hinweis statt die Anmeldung zu starten). Der Betreiber muss diese URI beim Identitätsanbieter als Redirect-URI des App-Clients eintragen, sonst lehnt der Anbieter die Anmeldung ab. Authelia scheidet für die Apps aus, weil es nur `http`/`https` als Redirect-URI zulässt. Den Code am `token_endpoint` einlösen.
5. `GET /api/v1/ping` mit dem Access-Token prüft die Anmeldung, danach weiter mit „Einstieg und Navigation“. Antwortet er `401`, passt die Audience nicht: Der Betreiber muss `OIDC_API_AUDIENCE` auf das `aud` der Tokens seines Anbieters setzen.

Die App speichert je Server Adresse, `ServerInfo` und die Tokens im Schlüsselbund und fragt `GET /server` bei jedem Start neu, weil sich Client oder Funktionen ändern können. Abmelden beendet die Sitzung beim Anbieter über den `end_session_endpoint` der Discovery, wenn es ihn gibt.

**http und Zertifikate:** Die App verbindet sich nur über `https://` mit einem gültigen, von einer vertrauenswürdigen Stelle ausgestellten Zertifikat (etwa Let's Encrypt über den Reverse-Proxy). Ein selbst signiertes Zertifikat funktioniert nur, wenn das Gerät der Stelle vertraut (Profil auf dem Gerät installieren). `http://` erlaubt die App nur für Adressen im lokalen Netz (`localhost`, private IP-Adressen, `.local`) und warnt dabei, dass Tokens unverschlüsselt übertragen werden. Für den Anbieter gilt dasselbe, sein `issuer` muss von der App aus erreichbar sein.

## Anmeldung in der Demo

Eine Demo-Installation (`DEMO_MODE`) meldet nicht beim Identitätsanbieter an. Die Daten sind erfunden und werden jede Nacht zurückgesetzt (`DEMO_RESET_HOUR`), Uploads sind begrenzt.

1. `GET /api/v1/server` lesen (Schritte 1 und 2 oben). Enthält `features` den Wert `demo`, folgt statt Schritt 3 und 4 dieser Ablauf.
2. `GET /api/v1/demo/users` zeigt die Benutzer mit `name`, `label` und `description` zur Auswahl.
3. `POST /api/v1/demo/token` mit `{"user": "<key>"}` liefert den Token. Ihn sendet die App wie sonst als `Authorization: Bearer`, weiter mit `GET /api/v1/ping` und „Einstieg und Navigation“.
4. Es gibt keinen Refresh. Nach `expires_in` (12 Stunden) oder bei `401` holt die App einen neuen Token mit Schritt 3, ohne die Auswahl erneut zu zeigen. Abmelden löscht nur den Token, es gibt keine Sitzung beim Anbieter.

Nach dem nächtlichen Zurücksetzen bleibt ein Token bis zu seinem Ablauf gültig, die Daten sind aber wieder der Ausgangsstand. Ohne `demo` in `features` ruft die App die Demo-Endpunkte nie auf.

## Einstieg und Navigation

1. Anmelden beim Identitätsanbieter (Authorization Code mit PKCE), Access-Token im Schlüsselbund speichern.
2. `GET /api/v1/me` aufrufen. Antwortet der Server mit `401`, ist das Token ungültig oder abgelaufen: neues Token holen, einmal wiederholen, sonst neu anmelden. Antwortet er mit `503` (mit `Retry-After`), erreicht der Server seinen Anmeldedienst gerade nicht: Das Token bleibt im Schlüsselbund, die App wartet `Retry-After` Sekunden und wiederholt denselben Aufruf. Antwortet er mit `404`, ist die API auf diesem Server nicht eingeschaltet.
3. Aus `groups` die Gruppenauswahl bauen. Je Gruppe bestimmen `permissions` und `modules`, was die App zeigt: Ohne Modul `noten` gibt es keine Noten und Setlists, ohne `import` keinen Import-Assistenten, die Notenwart-Funktionen erscheinen nur mit `noten.schreiben`.
4. Akzentfarbe (`accent`) und Profilbild (`avatar_path`) übernehmen, die Notenliste zeigt `score_columns`.

Die App fragt `GET /me` bei jedem Start und nach dem Zurückkehren aus dem Hintergrund erneut. Rollen und Module können sich ändern.

## Noten suchen und eine Stimme laden

1. `GET /g/{slug}/scores?q=…` für die Suche, seitenweise mit `page` und `per_page`. Während des Tippens genügt es, die erste Seite zu laden.
2. `GET /g/{slug}/scores/{score_set_id}` für die Stimmen. `files[].own` markiert die eigenen, die App zeigt sie zuerst.
3. `GET /g/{slug}/scores/{score_set_id}/files/{file_id}` lädt das PDF, `ScoreFileOut.filename` ist der Name zum Speichern.

### Besetzung und Status

1. Hat `ScoreSetDetail.lineup` Einträge, ist der Notensatz mit einer Besetzung versehen: Der `status` kommt dann aus den Stimmen und lässt sich nicht von Hand setzen. `lineup[].missing_parts` nennt, was fehlt, die App kann es neben dem Status anzeigen. Stimmen tragen seit #282 Stimmung und Bezeichnung (`tuning`, `part`, zum Beispiel `Klarinette in B 2`).
2. Der Notenwart legt die Besetzung mit `PUT …/lineup` fest, oder mit `POST …/lineup/from-files` aus den vorhandenen Stimmen. Eine leere Liste hebt die Besetzung auf.
3. Die App lädt den Notensatz nach jeder Änderung an Stimmen (Hochladen, Löschen, Import) neu, der Status ändert sich dabei von selbst.

### Falsch zugeordnete Stimme korrigieren

1. Der Notenwart wählt in `ScoreSetDetail.files` die Datei und sendet `PATCH …/files/{file_id}` mit den geänderten Feldern (`instrument_id`, `tuning`, `part`). `instrument_id` = `null` macht sie zu Sonstigem. Das PDF muss nicht neu hochgeladen werden.
2. Die Antwort ist die aktualisierte `ScoreFileOut`. Hat der Notensatz eine Besetzung, ändert sich der `status` mit, die App lädt den Notensatz neu.
3. Der Offline-Abgleich liefert die Änderung beim nächsten `GET /sync`, die Prüfsumme der Datei bleibt gleich.

## Offline-Mappe für einen Auftritt

Die App lädt vorab die Stimmen des Mitglieds für eine Setlist.

1. `GET /g/{slug}/setlists` und die gewünschte Setlist wählen (`GET /g/{slug}/setlists/{setlist_id}` für Details).
2. `GET /g/{slug}/folder/{setlist_id}` liefert die Stücke mit den eigenen Stimmen. Stücke in `missing` zeigt die App deutlich an („Stimme fehlt“), und ein Mitglied ohne Instrumente (`has_instruments` falsch) bekommt den Hinweis, sie in der Weboberfläche im Profil einzutragen.
3. Entweder jede Stimme einzeln über ihren `download_path` laden (robust, fortsetzbar, die App behält die Stücke einzeln) oder die ganze Mappe mit `GET /g/{slug}/folder/{setlist_id}/download?format=pdf` (oder `zip`) in einem Zug.
4. Die App merkt sich pro Datei `id` und `size_bytes`. Ändert sich die Setlist, ruft sie `/folder/{setlist_id}` erneut auf und lädt nur neue oder geänderte Dateien (neue `id`).
5. Für forScore lädt die App `GET /g/{slug}/folder/{setlist_id}/forscore` (`.4ss`) und öffnet die Datei in forScore. `pdfs=false` liefert nur die Zeilen, wenn die PDFs schon auf dem Gerät liegen. Ein Notenwart wählt mit `part` (Schlüssel aus `…/parts`) die Mappe einer anderen Stimme.

## Offline-Abgleich

Die App hält Notensätze und Setlists einer Gruppe offline aktuell und lädt nur, was sich geändert hat.

1. **Erster Abgleich:** `GET /g/{slug}/sync` ohne `since`. Solange `has_more` wahr ist, sofort mit `since=<cursor>` weiter. Alle Seiten haben `full` wahr. Nach der letzten Seite entfernt die App, was in keiner Seite vorkam, und speichert den letzten `cursor`.
2. **Später:** `GET /g/{slug}/sync?since=<cursor>`, wieder seitenweise bis `has_more` falsch ist. Notensätze und Setlists in der Antwort ersetzen den gespeicherten Stand ganz, Einträge in `deleted` entfernt die App. Den Cursor speichert sie nach jeder übernommenen Seite, ein abgebrochener Abgleich setzt dort fort.
3. **Dateien:** Je Notensatz kommen immer alle Dateien mit `sha256`. Die App speichert PDFs unter ihrer Prüfsumme und lädt nur Prüfsummen, die sie noch nicht hat, über `download_path`. Dateien, die kein Notensatz mehr nennt, kann sie löschen. `sha256` und `size_bytes` beschreiben die gespeicherte Datei und damit den Download, solange die App ohne `metadata` lädt (Standard): Sie darf die Prüfsumme der geladenen Datei dagegen prüfen. Will sie PDFs mit Titel, Komponist und Stichwörtern (etwa für forScore), lädt sie mit `?metadata=true`. Die Kopie hat dann eine andere Prüfsumme und evtl. andere Größe, die App prüft sie nicht gegen `sha256` und nutzt `sha256` nur als Schlüssel für unveränderte Dateien. Große Dateien lädt sie mit `Range: bytes=<start>-` weiter, wenn eine Verbindung abbricht (Antwort `206`).
4. **Zu alter Cursor:** Antwortet der Server `410` mit `code` = `cursor_expired` (länger als 90 Tage kein Abgleich, Server zurückgesetzt, eigene Rechte in der Gruppe oder eigene Instrumente geändert, einmalig nach manchen Updates des Servers), beginnt die App wieder bei Schritt 1. PDFs, deren Prüfsumme sie schon hat, lädt sie dabei nicht neu.

**Nicht dabei** sind Kommentare, die Besetzung und der Verlauf eines Notensatzes. Die App liest sie beim Öffnen des Stücks mit `GET /g/{slug}/scores/{score_set_id}`, ohne Netz fehlen sie.

Ein Abgleich lohnt sich beim Start, nach dem Zurückkehren aus dem Hintergrund und vor einem Auftritt. Ändert sich während eines Abgleichs etwas, kommt es spätestens mit dem nächsten Abgleich. `GET /server` nennt in `features` den Wert `score_sync`, wenn der Server den Abgleich kennt.

## Setlist bearbeiten (Notenwart)

1. Anlegen mit `POST /g/{slug}/setlists`, bei Bedarf gleich mit `entries`. Das Stück-Suchfeld nutzt `GET /g/{slug}/scores?q=…`, die `id` des Treffers ist die `score_set_id` des Eintrags.
2. Speichern mit `PUT /g/{slug}/setlists/{setlist_id}`: Die App schickt Angaben und **die ganze Liste** der Einträge in der Reihenfolge, wie sie sie zeigt. So sind Umsortieren, Hinzufügen und Entfernen ein Aufruf und nie halb gespeichert. Die App schickt immer `version` aus der Setlist mit, die sie bearbeitet, ohne sie antwortet der Server mit `422`. `409` heißt: Jemand anders hat inzwischen gespeichert. Die App behält die Eingaben, lädt die Setlist neu und fragt, ob sie den anderen Stand ersetzen soll.
3. Nach dem Auftritt `POST …/played`. Die Setlist ist danach schreibgeschützt (`409` bei `PUT`), zeigt aber den Stand von damals. Nur die Aufnahmen (`recordings`) lassen sich weiter ändern: `PUT …/recordings` mit der ganzen Liste (oder `PUT` mit den unveränderten Angaben, ohne `entries`). Für Korrekturen `POST …/reopen`.
4. `GET …/gema.csv` liefert die Musikfolge für die GEMA.

## Import-Assistent

Nur für Notenwarte und nur, wenn die Gruppe das Modul `import` eingeschaltet hat.

1. **Hochladen:** `POST /g/{slug}/imports` mit einer oder mehreren PDFs (Feld `files`). Antwort: je Datei ein Auftrag mit `status` = `queued`. Sollen die Stimmen in einen vorhandenen Notensatz, zusätzlich `target_score_set_id` mitschicken (etwa aus „Stimmen importieren“ am Notensatz), die Prüfung bietet ihn dann zuerst an. Ein forScore-Setlist-Export (`.4ss`) geht denselben Weg, zusätzlich ist `noten.schreiben` nötig: Er legt eine geplante Setlist an und je PDF einen Auftrag (`source` = `forscore`, `setlist_id`).
2. **Warten:** `GET /g/{slug}/imports/{job_id}` alle zwei bis drei Sekunden, solange `status` `queued` oder `running` ist, `progress` und `message` zeigen den Stand. Bei `failed` nennt `message` den Grund, der Auftrag lässt sich nur noch mit `DELETE` entfernen.
3. **Prüfen:** Bei `done` `GET …/review` laden und die gefundenen Stimmen zeigen:
   - Seitenvorschauen über `GET …/pages/{page}/preview.png`
   - Stimmen mit `uncertain` hervorheben (`vision_suggested` zusätzlich kennzeichnen)
   - Instrument und Nummer änderbar machen (Auswahl aus `instruments`), Seiten einer Stimme zuordnen oder verwerfen, Stimmen verwerfen
   - Titel, Komponist und Arrangeur mit den Vorschlägen vorbelegen, `target_score_sets` und `suggested_piece_id` als Zielauswahl anbieten („zum vorhandenen Notensatz hinzufügen“, „zum vorhandenen Stück“, „neues Stück“), dazu eine Suche über alle Notensätze der Gruppe (`GET /g/{slug}/scores?q=…`), damit auch ein Notensatz gewählt werden kann, den die Erkennung nicht vorgeschlagen hat
   - Bei `forscore` die Angaben aus forScore anzeigen (Tonart, Taktart, Tempo, Dauer, Genre, Stichwörter, Schwierigkeit). `suggested_piece_id` und `target_score_sets` sind bei jedem Abruf frisch, die Prüfung der nächsten Stimme findet das Stück der ersten
   - Bei einer Korrektur dem Notenwart „Als Synonym merken“ anbieten, vorbelegt mit der ersten Zeile von `header_text`
4. **Bestätigen:** `POST …/confirm` mit allem, was nach der Prüfung gilt. Bei `201` ist der Notensatz angelegt (`score_set_id`) und der Auftrag gelöscht. Dabei wird die Besetzung nachgeführt: Ein neuer Notensatz bekommt sie aus den Stimmen, bei einem vorhandenen mit Besetzung (`target_score_set_id`) kommen neue Zeilen und die Stimmen hinzu, die die neuen Dateien mitbringen, vorhandene Zeilen bleiben unverändert oder wachsen nur (Lücken werden nicht gefüllt), ein Satz ohne Besetzung bleibt ohne. Bei `422` oder `409` (Archivnummer vergeben) zeigt die App `message` und der Notenwart korrigiert, es wurde nichts gespeichert und der Auftrag besteht weiter.
5. **Abbrechen:** `DELETE …/{job_id}` verwirft den Auftrag, bis dahin ist nichts gespeichert.

Ein Auftrag bleibt liegen, bis er bestätigt oder gelöscht wird. Die App zeigt offene Aufträge über `GET /g/{slug}/imports`.

## Bestandsimport aus einer Tabelle

Nur für Notenwarte, Modul `noten`.

1. **Prüfen:** `POST /g/{slug}/stock-import` mit der Datei und **ohne** `dry_run` (der Standard ist Prüfen) und ohne `mapping`. Die Antwort nennt `headers`, die geratene Zuordnung in `mapping` und je Zeile die Aktion.
2. **Zuordnung zeigen und korrigieren:** Die App stellt die Spalten (`headers`) den Feldern gegenüber und lässt die Zuordnung ändern. Nach jeder Änderung dieselbe Datei erneut mit `mapping` (JSON, Feld auf Spaltenindex) und weiter ohne `dry_run` senden. Die Datei muss dafür jedes Mal neu mitgeschickt werden, der Server behält sie nicht.
3. **Bericht zeigen:** Zeilen mit `error` und `skip` mit ihren `messages` anzeigen, `importable` nennt, wie viele Notensätze entstehen würden.
4. **Anlegen:** Nach Bestätigung durch den Notenwart dieselbe Anfrage mit `dry_run=false`. `created` nennt die Zahl der neuen Notensätze, Zeilen mit Fehlern bleiben draußen. Bei `409` wurde eine Archivnummer zwischenzeitlich vergeben, nichts ist angelegt, die App prüft neu.

## forScore-Backup mit dem Bestand abgleichen

Nur für Notenwarte (`noten.schreiben`), Modul `noten`. Es entstehen keine Notensätze und die PDFs eines Exports werden nicht übernommen: Der Abgleich füllt Angaben vorhandener Stücke und legt Setlists als Entwurf an (Status `geplant`, Typ Konzert).

1. **Datei lesen:** `POST /g/{slug}/forscore-sync/read` mit der `.4sb` oder `.4ss` (Feld `file`). Die Antwort enthält `source` (der Inhalt als JSON), die `libraries` und Vorschläge für `library` und `setlists`. Die App zeigt die Bibliotheken und Setlists zur Auswahl.
2. **Trockenlauf:** `POST /g/{slug}/forscore-sync` mit `source` (unverändert aus Schritt 1), der gewählten `library` und den Indexen in `setlists`. `dry_run` ist standardmäßig `true`, es wird nichts geschrieben. Der Bericht nennt je Werk den Status (`matched`, `uncertain`, `missing`), Kandidaten und die Felder in `changes`.
3. **Entscheiden:** Die App zeigt die Werke und lässt je Werk wählen. Die Antworten gehen als `decisions` mit dem `key` des Werks in den nächsten Aufruf: `score_set_id` weglassen = automatische Zuordnung, `null` = keinem Notensatz zuordnen, eine UUID = dieser Notensatz. `take` nennt die Felder, bei denen forScores Wert einen abweichenden Wert in Tutti ersetzt. Leere Felder werden immer gefüllt. Danach wieder Trockenlauf, bis der Bericht stimmt.
4. **Schreiben:** derselbe Aufruf mit `dry_run: false` und `seen` aus dem letzten Bericht. Hat seitdem jemand einen Wert geändert, bleibt er stehen und trägt in der Antwort `changed`. `pieces_changed` nennt die geänderten Stücke, `created_setlist_ids` die neuen Entwurfs-Setlists. Werke ohne Notensatz bleiben unberührt.

Der zweite Aufruf braucht nur JSON und geht deshalb auch über `call_api` des MCP-Servers. Die Datei selbst überträgt der MCP-Server nicht, sie geht nur über `…/read`. Ein `422` heißt: keine forScore-Datei, zu groß, kaputtes `source`, unbekannte Bibliothek oder Setlist, Notensatz einer anderen Gruppe. `.4sb` ohne PDFs lehnt der Import-Assistent ab und verweist hierher.

## Inventarimport aus einer Arbeitsmappe

Nur mit `inventar.schreiben`, Modul `inventar`. Ausleihen kommen nur mit zusätzlich `inventar.ausgeben` mit.

1. **Prüfen:** `POST /g/{slug}/inventory/import/analyze` mit der Datei (`file`) und ohne `plan`. Die Antwort nennt je Blatt die geratene Rolle und Spaltenzuordnung (`sheets`).
2. **Plan korrigieren:** Die App zeigt Blätter und Spalten und lässt Rolle und Zuordnung ändern. Nach jeder Änderung dieselbe Datei erneut mit `plan` (JSON) an `analyze` senden, die Datei muss jedes Mal neu mitgeschickt werden. Bei `422` ist die Datei oder der Plan fehlerhaft, `message` nennt den Grund.
3. **Bericht zeigen:** `items` mit `action`, `errors` und `warnings`, `loans`, `maintenance` (Zeilen des Wartungsblatts, Einträge je Gegenstand in `items[].maintenance`), `new_categories`. Gegenstände mit `error` bleiben draußen, ebenso Ausleih- und Wartungszeilen mit `error`.
4. **Schreiben:** Nach Bestätigung dieselbe Datei und denselben Plan an `POST …/inventory/import/apply`. `outcome` nennt, was entstand. Bei `409` hat sich das Inventar zwischenzeitlich geändert, nichts wurde geschrieben, die App prüft neu (Schritt 1).

## Wartung eintragen

Nur mit `inventar.schreiben`, Modul `inventar`, nur für Gegenstände der eigenen Gruppe (freigegebene antworten mit `404`).

1. **Fälliges zeigen:** `GET /g/{slug}/inventory/maintenance` liefert überfällige und fällige Gegenstände (`urgency`) und die, die nur in Reparatur sind.
2. **Einträge zeigen:** `GET …/inventory/items/{item_id}/maintenance` listet die Einträge des Gegenstands.
3. **Eintragen:** `POST …/inventory/items/{item_id}/maintenance`. Für eine erledigte Wartung oder Prüfung `status` = `done` mit `done_on` senden, optional `provider`, `cost` und `next_due_on` (vereinbarter nächster Termin). Eine Reparatur beginnt mit `open`, der Gegenstand gilt dann als `in_repair`. Bei `422` zeigt die App den `message`.
4. **Abschließen:** `PATCH …/inventory/maintenance/{maintenance_id}` mit `status` = `done` und `done_on`. Danach steht `last_checked_on` des Gegenstands vorn, `next_check_on` ist neu berechnet und die Reparatur beendet. Die App lädt den Gegenstand neu.

## Fotos und Belege am Gegenstand

Fotos sieht jeder mit `inventar.lesen`, Dokumente (Anleitung, Rechnung, Prüfbericht) und alle Änderungen nur, wer am Gegenstand schreiben darf (`inventar.schreiben` in `permissions` des Gegenstands, bei Freigabe Stufe `write`). Modul `inventar`.

1. **Anzeigen:** `ItemOut.attachments` enthält schon die Anhänge, die das Mitglied sehen darf. Das Titelbild (`is_cover`) zeigt die App in Listen über `preview_path`, das volle Bild über `file_path` (beide mit Bearer-Token, `Range` möglich, `Cache-Control: private, max-age=86400`). `sha256` zeigt, ob eine zwischengespeicherte Datei noch gilt.
2. **Foto hochladen:** `POST …/inventory/items/{item_id}/attachments` als `multipart/form-data` mit `file` und `kind` = `photo`. Die App schickt das Foto, wie es ist (auch HEIC): Der Server dreht es aufrecht, entfernt EXIF und GPS, verkleinert auf höchstens 4000 Pixel und macht aus HEIC JPEG. Das erste Foto wird Titelbild. Mehrere Fotos nacheinander hochladen, je Aufruf eine Datei.
3. **Kaufbeleg:** Rechnung als `kind` = `document` mit `purchase_receipt` = `true` hochladen (PDF oder Bild). Ein früherer Beleg verliert die Markierung. Die Kaufdaten in `purchase` zeigen ihn über `receipt_filename`, `receipt_content_type`, `receipt_size_bytes` und `receipt_attachment_id`. Nachträglich markieren oder lösen mit `PATCH …/attachments/{attachment_id}` und `purchase_receipt`.
4. **Ordnen:** `PATCH` mit `title`, `position`, `is_cover` = `true` (anderes Titelbild) oder `maintenance_id` (Anhang einem Wartungseintrag zuordnen, nur in der primären Gruppe, bei Freigabe `403`). `DELETE` entfernt einen Anhang, bei einem Titelbild übernimmt das nächste Foto.
5. **Fehler:** `409` mit `code` = `quota_exceeded` (Speicher voll, die App weist darauf hin) oder `limit_reached` (50 Anhänge erreicht), `422` mit `message` (Datei nicht lesbar oder nicht erlaubt), `429` über der Begrenzung „upload“ (`Retry-After`).
6. **Offline:** Jede Änderung an einem Anhang gibt dem Gegenstand eine neue Änderungsnummer, er kommt deshalb im nächsten `GET …/inventory/sync` mit seinen aktuellen `attachments` wieder. Die Dateien selbst lädt die App bei Bedarf über `file_path`. Hochladen und Ändern geht nur online.

## Inventar offline abgleichen

Die App hält die Gegenstände, die die Gruppe sieht (eigene und freigegebene, auch ausgesonderte), und die Kategorien der Gruppe offline vor, zum Scannen und Prüfen ohne Netz. Sie braucht `inventar.lesen`, Modul `inventar`. Der Ablauf entspricht dem [Offline-Abgleich](#offline-abgleich) der Noten.

1. **Vollabgleich:** `GET /g/{slug}/inventory/sync` ohne `since`. Solange `has_more` wahr ist, sofort mit `since=<cursor>` weiter. Die Seiten haben `full` wahr: erst die Kategorien, dann alle Gegenstände nach `id`.
2. **Aufräumen:** Nach der letzten Seite (`full` wahr, `has_more` falsch) löscht die App alles Lokale, was der Vollabgleich nicht genannt hat, und speichert den letzten `cursor`.
3. **Deltas:** `GET …/inventory/sync?since=<cursor>`, wieder seitenweise bis `has_more` falsch ist. Gegenstände und Kategorien in der Antwort ersetzen den gespeicherten Stand ganz. Den Cursor speichert die App nach jeder übernommenen Seite, ein abgebrochener Abgleich setzt dort fort.
4. **Gelöscht:** Einträge in `deleted` entfernt die App. Sie bedeuten „für diese Gruppe weg“: gelöscht, in eine andere Gruppe umgebucht oder nicht mehr freigegeben (auch, weil er in eine Kategorie ohne Freigabe gewechselt ist), bei Kategorien gelöscht. Die Gründe unterscheidet die App nicht. `loan.overdue` hängt vom Datum ab und veraltet ohne Änderung, offline leitet die App es aus `issued_until` ab.
5. **Wann ein Gegenstand wiederkommt:** wenn er geändert wird, ausgegeben oder zurückgenommen wird, Wartung bekommt, ein Teil in seinen Satz kommt oder ihn verlässt oder seine Kategorie umbenannt wird.
6. **Zu alter oder ungültiger Cursor:** Antwortet der Server `410` mit `code` = `cursor_expired` (länger als 90 Tage kein Abgleich, Freigabe, Modulschalter, Kontowechsel oder Name einer Partnergruppe geändert, Mitglieder der Gruppe oder eigene Rechte geändert, Cursor unlesbar), beginnt die App wieder bei Schritt 1.

Schreiben bleibt online mit den bestehenden Routen (Gegenstände, Ausgabe, Wartung und so weiter), die App lädt den Gegenstand danach neu oder wartet auf den nächsten Abgleich. `permissions` und `purchase` der Gegenstände folgen den Rechten zum Zeitpunkt des Abgleichs, ändern sich die Rechte der Gruppe, kommt `410`. Ein Abgleich lohnt sich beim Start, nach dem Zurückkehren aus dem Hintergrund und vor einer Inventur oder Ausgabe per Scan.

## Inventur

Nur mit `inventar.schreiben`, Modul `inventar`, nur für eigene Gegenstände in Benutzung (freigegebene werden nie gezählt).

1. **Starten:** `POST /g/{slug}/inventory/counts` mit `area` und/oder `location` (beides optional). Die Antwort nennt den Stand, die Einträge lädt die App seitenweise mit `GET …/counts/{count_id}/entries` (mit `state` nur die offenen oder fehlenden). Bei `422` (unbekannter Bereich, nichts zu zählen) zeigt die App den `message`.
2. **Scannen:** Pro Etikett `POST …/inventory/counts/{count_id}/scan` mit der Inventarnummer oder dem gescannten Text des QR-Codes (Adresse oder Code, der Server löst ihn auf). `outcome` `found`, `added` oder `already` aktualisiert den Eintrag, bei `quantity` fragt die App die Menge ab. Bei `422` ist die Nummer kein eigener Gegenstand in Benutzung.
3. **Mengen und Zustand eintragen:** `PATCH …/counts/{count_id}/entries/{count_entry_id}` mit `counted_quantity` (0 für fehlt, `null` nimmt zurück), `condition` (nur für gefundene Einträge, sonst `422`), `note`. Nicht gescannte Einträge lassen sich so als fehlend markieren.
4. **Abschließen:** `POST …/counts/{count_id}/finish`, optional mit `adopt_quantities`. `last_checked_on` rückt nur bei gefundenen Gegenständen ohne Prüfintervall auf heute, eine Inventur ersetzt keine Sicherheitsprüfung. Der Zustand wird bei allen gefundenen Gegenständen geschrieben. Danach sind alle Änderungen `409`, die App lädt die Inventur neu.
5. **Fehlendes aussondern:** `POST …/counts/{count_id}/retire` (leer für alle fehlenden Einträge). Gegenstände, die inzwischen ausgesondert, umgezogen oder gelöscht wurden, sind keine fehlenden Einträge mehr (mit ihrer Id antwortet die Route mit `422`). Gegenstände in `problems` (zum Beispiel ausgegeben) bleiben in Benutzung, die App zeigt ihre `message`.

Eine offene Inventur lässt sich mit `DELETE …/counts/{count_id}` verwerfen.

## Bekleidung in passender Größe ausgeben

Nur mit `inventar.ausgeben` (die Zahlen `free` und `issued` fehlen sonst), Modul `inventar`.

1. **Bestand zeigen:** `GET /g/{slug}/inventory/sizes?area=clothing` liefert je Kategorie, Bezeichnung und Größe `total`, `free`, `issued` und `in_repair`. Die Größen der Kategorie (`size_options`) bestimmen die Reihenfolge.
2. **Gegenstände wählen:** `GET …/inventory/items?area=clothing&name=Uniformjacke&size=52&status=available` listet die nicht ausgegebenen Stücke dieses Teils in dieser Größe (`category_id` engt auf die Kategorie ein). `status=available` heißt nur „nicht ausgegeben“: Stücke in Reparatur (`ItemOut.in_repair`) stehen mit in der Liste, die App wählt besser ein anderes. Nur lesend freigegebene (`permissions` ohne `inventar.ausgeben`) und Bestände (Menge über 1) stehen ebenfalls darin, lassen sich aber nicht ausgeben.
3. **Ausgeben:** `POST …/inventory/items/{item_id}/loans` für das gewählte Stück, siehe [Inventar: Ausgabe](endpunkte.md#inventar-ausgabe). Bei `422` zeigt die App den `message`, bei `409` ist das Stück inzwischen ausgegeben, die App lädt die Liste neu.

## Satz ausgeben und zurücknehmen

Ein Satz ist ein Hauptgegenstand mit Teilen (zum Beispiel ein Schlagzeug mit Becken und Ständern), Modul `inventar`.

1. **Satz erkennen:** `ItemOut.part_ids` am Hauptgegenstand nennt die Teile (soweit die Gruppe sie sieht), `ItemOut.parent_id` am Teil nennt den Hauptgegenstand.
2. **Satz bilden oder auflösen:** `PATCH …/inventory/items/{item_id}` mit `parent_id` am Teil setzt es in den Satz, `null` nimmt es heraus. Nur die primäre Gruppe darf das (`403` sonst). Bei `409` ist das Teil schon in einem anderen Satz, bei `422` zeigt die App den `message`.
   - **Kandidaten suchen:** `GET …/inventory/items/{item_id}/part-candidates?q=…` am Hauptgegenstand listet die Gegenstände, die Teil werden können (Filter `area`, `category_id`, Seiten wie bei der Gegenstandsliste). Die Liste ist leer, wenn der Gegenstand selbst kein Hauptgegenstand sein kann.
   - **Mehrere hinzufügen:** Die App lässt Treffer ankreuzen und sendet `POST …/inventory/items/{item_id}/parts` mit `item_ids`. Alles oder nichts: Bei `422` mit `detail.problems` zeigt sie je `object_id` das `label` und den `error`, ändert sich nichts, und die Auswahl bleibt zum Korrigieren stehen. Bei Erfolg liefert die Antwort den Hauptgegenstand mit neuen `part_ids`.
   - **Beim Anlegen zuordnen:** `POST …/inventory/items` mit `parent_id` legt den neuen Gegenstand gleich als Teil an. Lehnt der Satz ab, gibt es `422` und es entsteht nichts.
3. **Ausgeben:** `POST …/inventory/items/{item_id}/loans` mit `with_parts: true` am Hauptgegenstand. Die Antwort `ItemLoanOut` enthält in `parts` die Ausleihen der mit ausgegebenen Teile. Was nicht ausgegeben werden konnte, steht mit Grund in `skipped`, die App zeigt es an, die übrigen Teile sind trotzdem draußen.
4. **Zurücknehmen:** `POST …/inventory/loans/{item_loan_id}/return` mit `with_parts: true` am Hauptstück nimmt auch die offenen Teile zurück, die an denselben Empfänger gingen. Ein Teil lässt sich auch einzeln über seine eigene Ausleihe zurücknehmen.

## Empfang bestätigen

Das Mitglied bestätigt Empfang und Leihbedingungen der an es ausgegebenen Gegenstände. Nur mit `inventar.eigene`, Modul `inventar`. Die Bestätigung ist keine elektronische Signatur im rechtlichen Sinn.

1. **Lesen:** `GET /g/{slug}/inventory/mine` liefert die Gegenstände. Offen ist, was `confirmed_at` = `null` hat.
2. **Bedingungen zeigen:** Die App zeigt `terms.text` (Bezeichnung `terms.label`) und lässt bestätigen. Ohne `terms` bestätigt das Mitglied nur den Empfang.
3. **Bestätigen:** `POST /g/{slug}/inventory/mine/confirm` mit `items` (`item_id` und `terms_digest` wie gelesen). Alles oder nichts, `200` liefert die aktualisierten Einträge mit `confirmed_at` und `confirmed_terms`.
4. **Bei `409` `terms_changed`:** Die Bedingungen haben sich geändert. Die App liest `GET …/inventory/mine` neu, zeigt den neuen Text und sendet erneut. Bei `404` ist ein Gegenstand nicht mehr offen an das Mitglied ausgegeben (zum Beispiel zurückgenommen), die App lädt die Liste neu.

## Schaden oder Verlust melden

Das Mitglied meldet Schaden oder Verlust eines an es ausgegebenen Gegenstands. Nur mit `inventar.eigene`, Modul `inventar`.

1. **Lesen:** `GET /g/{slug}/inventory/mine` liefert die Gegenstände, `reports` die eigenen Meldungen mit Stand.
2. **Melden:** `POST /g/{slug}/inventory/mine/{item_id}/reports` als `multipart/form-data` mit `kind` (`damage` oder `loss`), `description` und optional einem Foto in `photo`. `201` liefert die Meldung (`MyReportOut`).
3. **Stand verfolgen:** Wer das Inventar betreut, bearbeitet den Eintrag wie jede Reparatur. Die App sieht den Stand (`status`, `done_on`) beim nächsten `GET …/inventory/mine`, nie Kosten oder Firma.
4. **Fehler:** Bei `404` ist der Gegenstand nicht mehr offen an das Mitglied ausgegeben, die App lädt die Liste neu. Bei `409` `quota_exceeded` meldet sie ohne Foto erneut, bei `409` `too_many_reports` zeigt sie `message` (zu viele offene Meldungen zu diesem Gegenstand, oder ohne Foto erneut melden), bei `429` später.

## Ausgabe per Scan

Der Inventarwart gibt am Ausgabetermin viele Gegenstände an einen Empfänger aus oder nimmt sie zurück: Die App scannt Etikett für Etikett und sendet die Liste einmal. Nur mit `inventar.ausgeben`, Modul `inventar`.

1. **Scannen:** Der Text eines Etiketts ist der Kurzlink des Gegenstands (`short_link_url`, siehe [QR-Code scannen](#qr-code-scannen)) oder, ohne lesbaren QR-Code, die getippte Inventarnummer. Es gibt keine Route, die mehrere Scans auf einmal auflöst, die App löst jeden selbst.
2. **Kurzlink auflösen:** `GET /api/v1/links/{code}` liefert für `kind` = `inventar.item` die `object_id` (die `item_id`) und `group`. Gehört `group` nicht zur gewählten Gruppe, ist es ein Gegenstand einer anderen Gruppe und kommt nicht in die Liste. Ein Kurzlink löst nur für Mitglieder der Hauptgruppe des Gegenstands auf (sonst `404`). Den Kurzlink eines freigegebenen Gegenstands löst die Partnergruppe deshalb nicht auf, sie findet ihn über die Inventarnummer auf dem Etikett.
3. **Nummer auflösen:** `GET /g/{slug}/inventory/items/by-number/{inventory_number}` liefert `ItemOut` mit `id`. `404`: kein Gegenstand mit der Nummer, `409`: mehrere Gruppen geben einen Gegenstand mit dieser Nummer frei, die App bittet, den QR-Code zu scannen.
4. **Liste führen:** Die App zeigt jeden Treffer mit `ItemOut` (Nummer, Name, `issued`, `quantity`, `retired_on`) und weist Unmögliches schon beim Scannen ab (schon ausgegeben beim Ausgeben, nicht ausgegeben beim Zurücknehmen). Ein zweimal gescannter Gegenstand steht nur einmal in der Liste.
5. **Absenden:** `POST /g/{slug}/inventory/loans/batch` mit `action` `issue` (und `recipient`, optional `due_on`) oder `return` (je Gegenstand `condition` und `note`). Mit `with_parts: true` gehen die Teile von Sätzen mit (siehe [Satz ausgeben und zurücknehmen](#satz-ausgeben-und-zurücknehmen)).
6. **Ergebnis:** `201` heißt, alles ist gespeichert: `loans` hat die Ausleihen in der Reihenfolge der Liste (ein mit seinem Hauptgegenstand ausgegebenes Teil steht in `parts`), `skipped` nennt nicht ausgegebene Teile. Bei `422` ist nichts gespeichert: `detail.problems` nennt je Gegenstand (`object_id`, `label`, `error`) den Grund, die App markiert diese Zeilen, der Nutzer entfernt sie oder behebt die Ursache und sendet erneut. Ein `422` ohne `problems` ist ein Fehler der Eingabe (zum Beispiel fehlender Empfänger). Die Liste liegt bis zum Erfolg nur in der App, einen Entwurf auf dem Server gibt es nicht.

## Bestand teilweise ausgeben

Ein Bestand ist ein Gegenstand mit `quantity` über 1 (zum Beispiel zehn Krawatten), Modul `inventar`, Recht `inventar.ausgeben`. Er geht in Teilen an mehrere Empfänger zugleich aus.

1. **Frei erkennen:** `ItemOut.free_quantity` nennt die freien Einheiten über alle Gruppen, `issued_quantity` die draußen, `loans` die offenen Ausgaben der eigenen Gruppe, je mit `quantity`. `loan` ist bei Beständen immer `null`.
2. **Ausgeben:** `POST …/inventory/items/{item_id}/loans` mit `quantity` (Standard 1), mehrere auf einmal mit `quantity` je Zeile in `…/inventory/loans/batch` oder `…/loans/batch`. Jede Ausgabe ist eine eigene Ausleihe (`LoanOut.stock` = `true`). Der Server prüft die Menge unter einer Zeilensperre: `422` „Es sind nur noch N <Einheit> frei.“ bei zu viel, `409` „Alle Einheiten sind schon ausgegeben.“, wenn nichts mehr frei ist. Die App zeigt den Text und lässt die Menge ändern.
3. **Teilweise zurücknehmen:** `POST …/inventory/loans/{item_loan_id}/return` (oder `…/loans/{loan_id}/return`) mit `quantity`. Die Antwort ist die neue, geschlossene Ausleihe mit den zurückgekommenen Einheiten, die Ausleihe unter der Id aus dem Pfad bleibt mit der Restmenge offen. Ohne `quantity` kommen alle Einheiten der Ausleihe zurück.
4. **Als verloren ausbuchen:** `POST …/inventory/loans/{item_loan_id}/write-off` (oder `…/loans/{loan_id}/write-off`) mit `quantity` und `note`. Die Einheiten schließen als `written_off` = `true`, die Menge des Gegenstands sinkt (mindestens eine Einheit bleibt, sonst `422`). Der Rest bleibt offen. Danach stimmt `free_quantity` wieder.
5. **Menge ändern:** `PATCH …/inventory/items/{item_id}` lehnt eine `quantity` unter den ausgegebenen Einheiten mit `422` am Feld `quantity` ab. Verlorene Einheiten bucht Schritt 4 aus, nicht die Mengenänderung.

Bestände sind nie Teil eines Satzes. Ein Einzelstück nimmt nur Menge 1 (`422` sonst).

## Mehrere Objekte auf einmal ausgeben

Der Verleiher gibt mehrere Gegenstände oder Notensätze einer Art an einen Empfänger aus, mit einem Schein. Nur mit dem Ausleihrecht der Art (`inventar.ausgeben` bzw. `noten.ausleihen`), Modul der Art eingeschaltet.

1. **Auswählen:** Die App sammelt die Objekte einer Art (`kind`) und je Objekt optional den Zustand (`condition`). Empfänger ist ein Mitglied (`membership_id`, eindeutig auch bei gleichen Namen) oder ein Name (`recipient`).
2. **Absenden:** `POST /g/{slug}/loans/batch`, höchstens 200 Objekte, optional `due_on`, `note` und `with_parts: true` für die Teile von Sätzen.
3. **Ergebnis:** `201` heißt, alle gesendeten Objekte sind ausgegeben. `loans` und `parts` sind die neuen Ausleihen, `skipped` nennt Teile von Sätzen, die nicht mitgehen konnten.
4. **Fehler:** `422` ohne `problems` sind falsche gemeinsame Daten (Empfänger, Termin, Mitgliedschaft), `422` mit `detail.problems`, wenn mindestens ein Objekt nicht geht. In beiden Fällen ist nichts gespeichert, wie bei [Ausgabe per Scan](#ausgabe-per-scan). Die App markiert die genannten Zeilen (`object_id`, `error`) und bietet an, ohne sie erneut zu senden. Ist `reserved` `true`, darf der Nutzer die Vormerkung mit `override_reservation: true` übergehen.

## Aufgaben abhaken

Für Mitglieder, denen Aufgaben im Modul Organisation zugewiesen sind (Berechtigung `organisation.eigene`, Lesen des Plans nicht nötig):

1. **Laden:** `GET /g/{slug}/organisation/mine` liefert `open` (offen und in Arbeit, die als Nächstes fällige zuerst) und `recently_done` (letzte 14 Tage). `404` heißt: Modul aus oder keine Mitgliedschaft in der Gruppe (auch für einen App-Admin ohne Mitgliedschaft).
2. **Status setzen:** `POST …/mine/{task_id}/status` mit `open`, `in_progress` oder `done`. Die Antwort ist die Aufgabe im neuen Stand, die App ersetzt sie in der Liste. `dropped` antwortet mit `422` („Diesen Status setzen die Organisatoren.“), eine fremde Aufgabe mit `404`.
3. **Notiz:** `POST …/mine/{task_id}/notes` mit `note` (`201`, Antwort ist die Aufgabe mit allen Notizen). Der Server verschickt keine Benachrichtigungen.

Organisatoren (`organisation.schreiben`) haken mit `POST /g/{slug}/organisation/tasks/{task_id}/done` ab, das auch wiederholt werden darf.

## Zeitplan eines Projekts zeichnen

Für das Gantt-Diagramm im Modul Organisation (#446, `organisation.lesen`): `GET /g/{slug}/organisation/projects/{project_id}/timeline` liefert alles, was die App braucht. Die App zeichnet das Diagramm selbst: `rows` in der gelieferten Reihenfolge als Balken von `starts_on` bis `ends_on` (Meilensteine als Raute), gefärbt nach `state`, `dependencies` als Pfeile (rot bei `violated`), die Achse von `starts_on` bis `ends_on` der Antwort selbst in der Einheit `scale`, dazu Markierungen für `today` und die Veranstaltungstage. Zeilen ohne Tag haben `null` und bekommen keinen Balken. Ein fremdes Projekt antwortet mit `404`.

## Checkliste am Festtag abhaken

Für Checklisten eines Projekts im Modul Organisation (#447):

1. **Laden:** Organisatoren (`organisation.lesen`) holen `GET /g/{slug}/organisation/projects/{project_id}/checklists`, jede Liste mit `items`, `checked` und `total`. `items` kommt in der Reihenfolge der Liste (`position`, bei gleichem Platz `title`), und die App behält sie bei, statt nach `at_time` zu sortieren: Einen neuen Punkt mit Uhrzeit und einen mit geänderter Uhrzeit ordnet der Server zwischen den Punkten mit Uhrzeit ein, einen neuen ohne Uhrzeit setzt er ans Ende. Von Hand verschobene Punkte bleiben an ihrem Platz. Aus dem [Offline-Abgleich](#planung-offline-abgleichen) sortiert die App die Punkte einer Liste selbst nach `position`, dann `title`.
2. **Abhaken:** `POST …/checklist-items/{checklist_item_id}/check` mit `{"checked": true}` (`organisation.schreiben`). Die Antwort ist der Punkt mit `checked_at` und `checked_by_name`. Ein schon gesetzter Haken behält Zeit und Person, `{"checked": false}` nimmt ihn zurück.
3. **Eigene Punkte:** Mitglieder mit nur `organisation.eigene` finden ihre Punkte in `checklist_items` von `GET …/organisation/mine` und haken mit `POST …/mine/checklist-items/{checklist_item_id}/check` ab. Fremde Punkte und Punkte ohne Mitgliedschaft antworten mit `404`, Punkte eines abgeschlossenen oder abgesagten Projekts mit `409` (`closed`).
4. **Neuer Tag:** `POST …/checklists/{checklist_id}/reset` löscht alle Haken, die Punkte bleiben. Der Verlauf des Projekts hält das als einen Eintrag `reset` mit Liste und Zahl der entfernten Haken fest.
5. **Ohne Netz abgehakt:** Die App hält die Listen über den [Offline-Abgleich der Planung](#planung-offline-abgleichen) vor. Haken, die sie ohne Netz setzt oder zurücknimmt, merkt sie sich und sendet sie später einzeln über dieselben Routen. Es gilt der zuletzt gesendete Stand, ein Abgleich der Stände findet nicht statt. Jeder Wechsel eines Hakens steht im Verlauf des Projekts (`checked` bzw. `unchecked` mit Liste und Punkt), so lässt sich nachvollziehen, wer einen Haken wann gesetzt oder entfernt hat. Danach lädt die App die Änderungen mit `GET …/organisation/sync` neu.

## Planung offline abgleichen

Die App hält die Planung der Gruppe für den Festtag offline vor (#451): Projekte, Arbeitspakete, Aufgaben, Meilensteine, Checklisten mit ihren Punkten, Notizen, die Liste der Dokumente, den Schichtplan (Tage, Bereiche, Schichten, Plätze, Verantwortliche, Erste und Letzte) und die Kassen, die das Mitglied sehen darf. Sie braucht `organisation.lesen`, Modul `organisation`, und `organisation_sync` in den `features` des Servers. Der Schichtplan kommt nur mit Namen, ohne Telefon, E-Mail und Notizen der Helferkartei. Helferkartei, Kontakte und Mitbringliste bleiben online. Der Ablauf entspricht dem [Inventar](#inventar-offline-abgleichen).

1. **Vollabgleich:** `GET /g/{slug}/organisation/sync` ohne `since`. Solange `has_more` wahr ist, sofort mit `since=<cursor>` weiter. Die Seiten haben `full` wahr.
2. **Aufräumen:** Nach der letzten Seite (`full` wahr, `has_more` falsch) löscht die App alles Lokale der Planung, was der Vollabgleich nicht genannt hat, und speichert den letzten `cursor`.
3. **Deltas:** `GET …/organisation/sync?since=<cursor>`, seitenweise bis `has_more` falsch ist. Objekte in der Antwort ersetzen den gespeicherten Stand ganz, auch `depends_on`. Den Cursor speichert die App nach jeder übernommenen Seite.
4. **Gelöscht:** Einträge in `deleted` entfernt die App. Mit einem Projekt entfernt sie alles, was darin lag, mit einer Checkliste ihre Punkte; diese stehen nicht einzeln in `deleted`. Zeilen des Schichtplans stehen immer einzeln in `deleted`, auch wenn ein Tag, ein Bereich, eine Schicht oder ein Projekt sie mitnimmt.
5. **Abgeleitete Zahlen:** Fortschritt, Zustand eines Meilensteins, überfällige Aufgaben, Konflikte im Zeitplan und die besetzten Plätze einer Schicht rechnet die App aus den Zeilen und dem heutigen Tag, sie veralten so nicht zwischen zwei Abgleichen.
6. **Zu alter oder ungültiger Cursor:** `410` mit `code` = `cursor_expired` (länger als 90 Tage kein Abgleich, Mitglieder, Module oder Verein der Gruppe oder eigene Rechte geändert, Cursor unlesbar): wieder bei Schritt 1 beginnen.

Schreiben bleibt online mit den bestehenden Routen. Was die App ohne Netz ändert (vor allem Haken in Checklisten und der Stand von Aufgaben), sendet sie später über diese Routen, Änderungen an einer Schicht mit deren `version` (veraltet: `409`); der zuletzt gesendete Stand gilt, der Verlauf des Projekts bzw. der Aufgabe hält jeden Wechsel fest (siehe [Checkliste am Festtag abhaken](#checkliste-am-festtag-abhaken)).

## Feedback erfassen, auch ohne Netz

Beteiligte notieren während der Veranstaltung, was gut oder schlecht lief (#620), auch dort, wo kein Netz ist. Erfassen darf, wer `organisation.lesen` hat oder mit `organisation.eigene` im Projekt eingeteilt ist, Modul `organisation`.

1. **Erfassen:** Die App vergibt für jeden Eintrag eine eigene `client_id` (UUID) und merkt sich den Zeitpunkt der Erfassung als `noted_at`. Online sendet sie `POST …/projects/{project_id}/feedback` sofort, ohne Netz legt sie den Eintrag in eine Warteschlange.
2. **Senden:** Sobald wieder Netz da ist, sendet die App jeden Eintrag der Warteschlange mit `client_id` und `noted_at`. `201` heißt: angelegt. `200` heißt: Der Eintrag war schon da (zum Beispiel, weil die erste Antwort verloren ging), die App übernimmt die Antwort und streicht ihn aus der Warteschlange. Bei `409` mit `client_id_taken` gehört die `client_id` einem anderen Projekt oder Autor: Die App wählt eine neue `client_id` und sendet den Eintrag erneut.
3. **Fotos:** Fotos hängt die App erst an, wenn der Eintrag angelegt ist: `POST …/feedback/{feedback_id}/photo`. Bei `409` mit `quota_exceeded` ist der Speicher des Kontos voll, bei einem Fehler wiederholt sie das Senden später. Die Dateien eines Fotos liefern `file_path` und `preview_path` aus `photos` des Eintrags (`GET …/feedback/{feedback_id}/photos/{photo_id}/file` und `…/preview`); sie gehen auch mit `organisation.eigene` allein.
4. **Abgleich:** `GET …/organisation/sync` liefert dem Konto seine eigenen Einträge in `feedback`, ihre Fotos in `documents` (mit `feedback_id`, nur für Konten mit `organisation.lesen`; die Fotos fremder Einträge kommen nur für die, die auswerten) und gelöschte Einträge in `deleted` mit `kind` = `feedback`. Einträge anderer Mitglieder kommen nie, auch nicht für die, die auswerten. Die Auswertung (Status, Zusammenführen, Änderung der Vorlage) bleibt online. Nach einem Wechsel der Projektleitung stimmen die Feedback-Fotos erst nach einem Vollabgleich (ohne `cursor`): Die neue Leitung bekommt die Fotos fremder Einträge vorher nicht, die bisherige behält die schon geladenen.
5. **Auswerten:** Wer `organisation.feedback` hat oder das Projekt leitet, liest mit `GET …/projects/{project_id}/feedback` alle Einträge, setzt `status`, führt mit `POST …/feedback/merge` doppelte zusammen und bereitet mit `POST …/feedback/{feedback_id}/apply-to-template` (`confirm: false` zeigt nur die Vorschau) die Änderung einer Vorlage vor. Bestätigen (`confirm: true`) darf nur, wer zusätzlich `organisation.vorlagen` hat.

## Dokument zu einem Projekt hochladen

Für Fotos und Dokumente im Modul Organisation (#449, `organisation.schreiben`):

1. **Senden:** `POST /g/{slug}/organisation/projects/{project_id}/documents` als `multipart/form-data` mit `file`, `kind` (`photo` oder `document`) und auf Wunsch `title` und `task_id`. Mehrere Dateien sendet die App nacheinander, jede ist ein eigenes Dokument (höchstens 200 je Projekt).
2. **Antwort:** `201` mit [`DocumentOut`](modelle.md#documentout). Fotos kommen ohne Metadaten und aufgerichtet zurück (HEIC als JPEG), `size_bytes` und `sha256` gelten für die gespeicherte Datei, nicht für die gesendete.
3. **Anzeigen:** `preview_path` (falls gesetzt) für die Liste, `file_path` für die volle Datei, beide mit Token und `Range`. `preview_path` ist `null`, wenn es keine Vorschau gibt.
4. **Fehler:** `409` mit `quota_exceeded` heißt Speicher des Kontos voll, die App zeigt den Hinweis und bietet nichts weiter an. `409` mit `limit_reached` ist das Limit von 200 Dateien. `422` mit Text in `message` ist eine abgelehnte Datei (Typ, Inhalt, Größe) oder eine Aufgabe eines anderen Projekts. `429` beim Limit „upload“, später erneut senden.

## Rückblick und Notizen eines Projekts

Für den Abschluss eines Projekts im Modul Organisation (#449):

1. **Rückblick lesen:** `GET …/projects/{project_id}/review` antwortet immer mit `200`, ohne Rückblick ist `text` `null`.
2. **Rückblick schreiben:** `PUT …/projects/{project_id}/review` mit `{"text": "# Was gut lief\n\nDie Kasse stimmte."}` ersetzt ihn. Ein leerer `text` entfernt ihn. Der Text ist Klartext mit `# `-Überschriften und Leerzeilen als Absatz, die App zeichnet ihn selbst. Er bleibt am Projekt liegen, damit „Nächstes Mal planen“ (#448) ihn ins Folgeprojekt übernehmen kann.
3. **Notizen:** `GET|POST …/projects/{project_id}/notes` und `GET|PATCH|DELETE …/notes/{note_id}`. Ohne `noted_on` gilt der heutige Tag, die Liste steht nach dem Tag, der neueste zuerst.

## Kontakte eines Projekts

Für Lieferanten, Ämter und Helfer (#449):

1. **Liste der Gruppe:** `GET /g/{slug}/organisation/contacts?q=…` (Mitglieder mit `organisation.lesen`). `details` sagt, ob `phone`, `email` und `note` für den Aufrufer gefüllt sind; ohne `organisation.helfer` sind sie `null`, die App blendet die Felder dann aus.
2. **Anlegen und ändern:** `POST` und `PATCH …/contacts`, `DELETE …/contacts/{contact_id}` nur mit `organisation.helfer`, sonst `403`. Die App zeigt die Schaltflächen nur mit dem Recht.
3. **Mit Projekt verknüpfen:** `POST …/projects/{project_id}/contacts` mit `contact_id` und `role` (`organisation.schreiben`), `PATCH|DELETE …/contact-links/{contact_link_id}` ändert die Rolle oder entfernt die Verknüpfung.
4. **Gelöschter Kontakt:** Die Verknüpfung bleibt mit `role`, `contact_id` und `contact` sind `null`. Die App zeigt „Kontakt gelöscht“.

## Infozettel für Helfer drucken

Für Veranstaltungen mit Schichtplan (#607). Einrichten und für andere drucken braucht `organisation.schichten`, das eigene Blatt `organisation.eigene`.

1. **Einrichten:** `GET …/projects/{project_id}/info-sheet` liest Texte und Schalter (`own: false` heißt Texte der Gruppe), `PUT` speichert sie. Ort und Hinweis je Bereich stehen an `…/shift-areas`.
2. **Alle drucken:** `GET …/projects/{project_id}/info-sheets.pdf` liefert die Blätter nach Nachname, mit `person_id`, `day` oder `area_id` nur einen Teil. `format=a5` (Standard) setzt zwei auf A4 quer, `a4` eines je Seite. `duplex` steht standardmäßig an. Die App lädt die Datei und gibt sie an den Teilen-Dialog.
3. **Eigenes Blatt:** `GET …/mine/info-sheet.pdf` (optional `project_id`), `404`, wenn das Mitglied nichts zu tun hat.

## Zettel der Mitbringliste drucken

Für Kuchen und Co. mit Zettel zum Abgeben (#608). Vorlagen einrichten braucht `organisation.vorlagen`, drucken `organisation.helfer`.

1. **Vorlage:** `GET …/bring-slip-templates` listet sie, `POST …/bring-slip-templates/example` legt die Vorlage „Kuchen“ an, `POST` eine eigene. Das Bild kommt per `PUT …/{slip_template_id}/image`.
2. **Kategorie verknüpfen:** `PATCH …/bring-categories/{bring_category_id}` mit `slip_template_id`, `drop_off_place` und `drop_off_time`.
3. **Drucken:** `GET …/projects/{project_id}/bring-slips.pdf` mit `day`, `category_id` oder `pledge_ids` und optional `blank`, `format`, `duplex`. Beim ersten Druck bekommt jede Zusage ihre `slip_numbers`, danach bleiben sie gleich. Die App lädt die Datei und gibt sie an den Teilen-Dialog.

## Vorlagen und wiederkehrende Veranstaltungen

Für Veranstaltungen, die jedes Jahr wiederkommen (#448). Die Routen brauchen `organisation.vorlagen`, ein Projekt anlegen zusätzlich `organisation.schreiben`; die App blendet die Schaltflächen ohne das Recht aus.

1. **Als Vorlage speichern:** `GET …/projects/{project_id}/people` liefert die Personen mit `person_key`. Die App lässt je Person eine Funktion eintragen und sendet sie in `roles` an `POST …/projects/{project_id}/template`. Mit `template_id` ersetzt sie eine vorhandene Vorlage. Stände, Haken und Erledigt-Tage bleiben im Projekt zurück.
2. **Vorschau:** `GET …/templates/{template_id}/preview?anchor=2027-06-12` zeigt die Einträge mit ihren neuen Tagen und je Funktion die Person, die sie zuletzt am häufigsten hatte. Es wird nichts geschrieben.
3. **Projekt anlegen:** `POST …/templates/{template_id}/projects` mit `name`, `anchor` und optional `people` und `lead`. Was fehlt, nimmt den Vorschlag. Die App schickt die in der Vorschau geänderten Personen mit. Das Projekt trägt `origin_template_id` und als `origin_project_id` das letzte Projekt der Vorlage.
4. **Nächstes Mal planen ohne Vorlage:** `POST …/projects/{project_id}/copy` mit `name` und neuem `anchor` kopiert das Projekt auf den neuen Tag, Kontakte und der Infozettel (Texte, Schalter, Ansprechpartner, Orte der Bereiche) kommen mit, Stände und Haken nicht. Eine Vorlage übernimmt Texte und Schalter, nie den Ansprechpartner.
5. **Verschieben:** `POST …/projects/{project_id}/shift` mit `anchor` (neuer Tag) oder `days` (Anzahl, nicht 0), höchstens 3660 Tage auf einmal. Alle Tage des Projekts ziehen mit, das Protokoll nennt das Ereignis `shifted`.

## Ausschuss einrichten

Einmal je Gruppe, bevor die erste Sitzung entsteht (#593). Alle Routen brauchen `ausschuss.vorlagen` und das Modul `ausschuss`; sie stehen in der App unter Verwaltung.

1. **Rubriken:** `POST …/committee/rubrics/defaults` legt die üblichen Rubriken an (Vorstand, Musik, Jugend, …) und ergänzt nur, was fehlt. Eigene kommen mit `POST …/committee/rubrics` und `name`, `PUT …/committee/rubrics/order` sortiert sie. Eine benutzte Rubrik lässt sich nur archivieren.
2. **Vorlage:** `POST …/committee/templates` mit `name`, `title`, `location`, Zeiten und `sections` (je Rubrik die Bausteine und eine Textvorgabe). Die erste Vorlage ist der Standard, `is_default` stellt eine andere ein. `POST …/templates/{committee_template_id}/copy` kopiert sie.
3. **Besetzung:** `POST …/committee/seats` je Person mit `membership_id` (oder freiem `name`), `function` und `short_name`. Daraus entsteht die Teilnehmerliste neuer Sitzungen, ohne Personen, die nur ein Amt außerhalb des Ausschusses haben (Kassenprüfung), und, sobald die Gruppe Ämter hat, ohne Plätze ohne Amt. Die Besetzung vergibt keine Rechte: Wer die Protokolle lesen soll, braucht eine Rolle mit `ausschuss.lesen`. `PATCH …/seats/{seat_id}` mit `ends_on` lässt jemanden ausscheiden.

## Sitzung planen

Vor der Sitzung (#594). Die Einrichtung (Rubriken, Vorlage, Besetzung) steht davor, siehe [Ausschuss einrichten](#ausschuss-einrichten). Lesen braucht `ausschuss.lesen`, alles Planen `ausschuss.schreiben`, Sitzung löschen `ausschuss.freigeben`, Vorlage speichern `ausschuss.vorlagen`; das Modul `ausschuss` muss eingeschaltet sein, sonst `404`.

1. **Anlegen:** `POST …/committee/meetings` mit `day`, optional `template_id` (sonst die Standardvorlage). Titel, Ort und Zeiten kommen aus der Vorlage, wo sie fehlen, die Rubriken werden zu Abschnitten, die Mitglieder des Ausschusses an diesem Tag zur Teilnahme mit Status `expected`. Ohne Titel und ohne Vorlage antwortet der Server mit `422`.
2. **Punkte:** `POST …/meetings/{meeting_id}/items` mit `section_id` und `title` (die Vorbereitung beginnt mit der Textvorgabe der Vorlage). Ändern und Löschen laufen über `PATCH` und `DELETE …/items/{committee_item_id}` und tragen die `version` des Punkts: Hat jemand ihn inzwischen geändert, antwortet der Server mit `409`; die App lädt die Sitzung neu und zeigt beide Stände.
3. **Reihenfolge:** `PUT …/meetings/{meeting_id}/order` mit `section_ids` und `item_ids` (je Abschnitt die Punkte in Reihenfolge) sortiert alles in einem Aufruf, ein Punkt unter einem anderen Abschnitt wandert dorthin.
4. **Offene Punkte übernehmen:** `GET …/meetings/{meeting_id}/carry-over` zeigt die offenen Punkte der vorigen Sitzung, `POST` mit `item_ids` übernimmt die gewählten in den Abschnitt derselben Rubrik.
5. **Eigene Teilnahme:** `PUT …/meetings/{meeting_id}/attendance/me` mit `present`, `online` oder `excused`. Wer am Tag nicht zum Ausschuss gehört und nicht auf der Liste steht, bekommt `422`; für eine Sitzung, die nicht geplant ist oder läuft, kommt `409`. Dafür genügt `ausschuss.lesen`.
6. **Absagen und Vorlage:** `POST …/cancel` sagt eine geplante oder laufende Sitzung ab, `POST …/reinstate` setzt sie wieder an. `POST …/save-as-template` mit `name` speichert den Aufbau (ohne Punkte und Personen) als neue Vorlage.
7. **Regeln:** Die Sitzung hat die Regeln der Vorlage kopiert. Solange sie `planned` ist, ändert `PATCH …/meetings/{meeting_id}` mit `rules` sie nur für diese Sitzung (#1449, braucht `ausschuss.vorlagen`), danach antwortet der Server mit `409`.

**Vertraulichkeit:** Punkte mit `confidential: true` fehlen ohne `ausschuss.vertraulich` vollständig, auch in den Zählungen (`items`) und in der Nummerierung (`number`); ihre Ids antworten mit `404`. Nur `GET …/meetings/{meeting_id}/signatures` sagt mit `confidential_left_out`, dass einem geschlossenen Protokoll welche fehlen. Einen Punkt vertraulich setzen verlangt das Recht (`403`). Ein KI-Assistent über den [MCP-Server](../mcp.md) hat `ausschuss.vertraulich` nie, auch wenn das Mitglied es hat (#602): Für ihn gilt alles hier wie ohne das Recht, auch für `call_api`; kein Header und kein Parameter der Anfrage schaltet das ein oder aus. Ein geschlossenes Protokoll (`signing`, `final`) und eine neuere Version eines Punkts antworten mit `409`.

## Protokoll führen

In und nach der Sitzung (#595). Schreiben braucht `ausschuss.schreiben`, Abschluss und Wieder öffnen zusätzlich `ausschuss.freigeben`, Lesen `ausschuss.lesen`; das Modul `ausschuss` muss eingeschaltet sein, sonst `404`.

1. **Starten:** `POST …/meetings/{meeting_id}/status` mit `status: running`. Zurück nach `planned` geht, solange die Sitzung läuft.
2. **Teilnahme:** `PUT …/meetings/{meeting_id}/attendances` mit `entries` ersetzt die ganze Liste (Mitglieder per `membership_id`, Gäste per `name`, je mit `status`). Wer fehlt, wird entfernt.
3. **Punkte bearbeiten:** `PATCH …/items/{committee_item_id}` mit `version`, `result` und `outcome` (`open`, `done`, `deferred`). `deferred` legt den Punkt in den Themenspeicher. Bei `409` wegen einer fremden Version (`version_conflict`) enthält `detail` neben `message` auch `current` (den Punkt des Servers) und `submitted` (die eigenen Felder): Die App zeigt beide Stände, der Nutzer entscheidet und sendet mit der neuen `version` erneut.
4. **Zur Durchsicht:** `status: review`; zurück nach `running` geht.
5. **Prüfen:** `GET …/meetings/{meeting_id}/checks` nennt Punkte ohne Ergebnis, Aufgaben ohne Person und eine fehlende nächste Sitzung. Die Hinweise sperren den Abschluss nie.
6. **Abschließen:** `status: final` (mit `ausschuss.freigeben`), optional mit `next_meeting` (`day`, `template_id`). Der Server schreibt den Schnappschuss, sperrt das Protokoll (danach `409` bei Änderungen) und legt die nächste Sitzung an. Ist in der Sitzung eine Person für die Leitung oder die Protokollführung eingetragen, ist das Ergebnis `status: signing`, sonst `final`.
7. **Unterschreiben (nur bei `signing`, #756):** `GET …/meetings/{meeting_id}/signatures` nennt die verlangten Zeilen (`required`, mit `can_sign`), die Prüfsumme `snapshot_sha256`, die schon gegebenen Unterschriften ob eine Bestätigung ohne Zeichnung erlaubt ist (`sign_without_drawing`) und ob dem Aufrufer vertrauliche Punkte fehlen (`confidential_left_out`, dann vor der Unterschrift darauf hinweisen, #1360); `GET …/meetings/{meeting_id}/minutes` liefert den Text dazu, den auch eine Person ohne `ausschuss.lesen` liest, wenn sie unterschreiben muss (#1352); `GET …/committee/mine/signatures` zeigt, was von einem Mitglied verlangt wird („Wartet auf Unterschrift“). `POST …/meetings/{meeting_id}/signatures` mit `role`, `kind` (`drawn` mit `svg`, oder `confirmed`, wo die Gruppe es erlaubt) und der gesehenen `snapshot_sha256` gibt die eigene Unterschrift (`201`); nur für sich selbst, die Protokollführung unterschreibt für eine Person ohne Konto an ihrem Gerät (`on_device`). Nach der letzten Unterschrift ist das Protokoll `final`. `409` bei einem anderen Status, einer schon unterschriebenen Zeile oder veralteter Prüfsumme (dann das Protokoll neu laden), `403` für fremde Zeilen und immer für den MCP-Server. Die Routen `…/signatures` und `…/verify` antworten `404`, solange das Protokoll nicht `signing` oder `final` ist (auch `POST` in `review`, nicht `409`). Die Zeichnung (`drawing`) liefert die API nur bei der eigenen Unterschrift. `GET …/verify` prüft die Prüfsummen (auch die über die Felder jeder Unterschrift), die Einstellungen der Gruppe stehen unter `…/committee/signing-settings` (mit `ausschuss.lesen`).
8. **Wieder öffnen:** `status: review` mit `reason` (Pflicht, `ausschuss.freigeben`) öffnet ein geschlossenes Protokoll (`signing` oder `final`) wieder und lässt alle Unterschriften verfallen. Die frühere Fassung bleibt unter `…/meetings/{meeting_id}/versions` und `…/versions/{version_id}/minutes` (Kopf-Status `superseded`) lesbar.
9. **Lesen:** `GET …/meetings/{meeting_id}/minutes` liefert das Protokoll in einem Stück. Eine abgeschlossene Sitzung antwortet aus dem Schnappschuss, eine offene aus den Live-Daten. Vertrauliche Punkte fehlen ohne `ausschuss.vertraulich`.

### Altes Protokoll übernehmen

Ein Protokoll, das vor der App entstand (#603), wird als übernommene Sitzung (`imported: true`) abgelegt. Schreiben braucht `ausschuss.schreiben`, Abschließen `ausschuss.freigeben`; das Modul `ausschuss` muss eingeschaltet sein, sonst `404`.

1. **Einfacher Weg:** `POST …/committee/meetings/import` (multipart) mit `day` (nicht in der Zukunft), `title` und `file` (PDF oder Bild), optional `confidential`. Mit `ausschuss.freigeben` ist die Sitzung sofort `final`, sonst ein Entwurf (`planned`). Das Original hängt als Dokument an der Sitzung; `confidential: true` braucht `ausschuss.vertraulich` (`403`), ein voller Speicher antwortet mit `409` (`quota_exceeded`).
2. **Mit Inhalt:** `POST …/committee/meetings` mit `imported: true` legt die Sitzung ohne erwartete Besetzung und ohne Standardvorlage direkt im Status `review` an (Entwurf, das Protokoll ist sofort beschreibbar; `planned` und `running` sind gesperrt); Punkte, Aufgaben und Beschlüsse laufen über die üblichen Routen.
3. **Abschließen:** `POST …/meetings/{meeting_id}/import-close` (`ausschuss.freigeben`) setzt die Sitzung aus `review` nach `final`, ohne Mail und ohne Unterschrift. Offene Aufgaben gelten als erledigt (Zeitpunkt: der Tag der Sitzung; eine übernommene Aufgabe lässt sich nicht wieder öffnen, `409`), Beschlüsse werden im Jahr der Sitzung in der Reihenfolge des Abschlusses nummeriert. `status: final` auf eine übernommene Sitzung antwortet mit `409`; eine nicht übernommene oder schon abgeschlossene oder abgesagte Sitzung ebenfalls. Ein KI-Assistent bekommt für `import-close` immer `403`.

## Termine und Geburtstage des Ausschusses

Für die Bausteine einer Sitzung (#596). Lesen braucht `ausschuss.lesen`, Schreiben `ausschuss.schreiben`; das Modul `ausschuss` muss eingeschaltet sein, sonst `404`.

1. **Termine:** `POST …/committee/appointments` mit `title` und `starts_on`. Ein eigener Termin (`origin: own`) ist `accepted` oder `cancelled`. Eine Einladung (`origin: invitation`) beginnt als `open`, wird zu `polling`, `accepted`, `declined` oder `cancelled`. `PATCH …/appointments/{appointment_id}` ändert, ein Statuswechsel setzt `reply_sent` zurück. Es gibt keine `version`: Die letzte Änderung gewinnt.
2. **Projekt:** `project_id` verknüpft ein Projekt der Organisation, `project` in der Antwort nennt es. Beides braucht `organisation.lesen`; ohne das Recht ist `project` immer `null` und `project_id` ergibt `422`.
3. **Hinweise:** `hints` der Liste zeigen Überschneidungen (`overlap`) und Termine am selben Wochenende (`same_weekend`) unter den Terminen der Antwort. Filter `status`, `starts_on`, `ends_on` verkleinern die Antwort und damit die Hinweise.
4. **Geburtstage:** `POST …/committee/birthdays` mit `name` und `day`; `member_kind` ist `active`, `supporting` oder `honorary`, `gift_amount` ein Eurobetrag. Ein Geburtstag wird ein Jahr nach seinem Tag gelöscht, einen eigenen Verlauf gibt es nicht.
5. **In der Sitzung:** Hat ein Abschnitt den Baustein `appointments` oder `birthdays`, liefert `GET …/meetings/{meeting_id}` ihren Inhalt je Abschnitt in `appointments` und `birthdays`. Eine abgeschlossene Sitzung zeigt die Termine mit dem Stand beim Abschluss, `birthdays` ist dann leer (#1112).

## Schreiben an andere Vereine

Für Einladungen und Briefe im Design der Gruppe (#1433). Lesen braucht `ausschuss.lesen`, Schreiben `ausschuss.schreiben`; das Modul `ausschuss` muss eingeschaltet sein, sonst `404`.

1. **Adressen:** `POST /g/{slug}/addresses` füllt das Adressbuch der Gruppe, `GET /g/{slug}/addresses?q=` sucht darin. Es gehört zum Kern, auch der Kassier nutzt es (#1435).
2. **Entwurf:** `POST …/committee/letters` mit `subject` oder `letter_template_id`, dazu `project_id` und `recipients`. Ein Empfänger ist ein Eintrag des Adressbuchs (`address_id`) oder hat eigene Angaben (`name` und weitere). Ein Empfänger aus dem Adressbuch folgt ihm, solange das Schreiben ein Entwurf ist.
3. **Ansehen und ändern:** `GET …/letters/{letter_id}/pdf` zeigt das PDF, `PATCH …/letters/{letter_id}` ändert den Entwurf. `open_points` nennt Platzhalter ohne Wert.
4. **Verschicken:** Tutti verschickt nichts. Die App teilt das PDF, mit `recipient_id` je Empfänger, über das System des Geräts. Danach legt `POST …/letters/{letter_id}/mark-sent` das PDF ab und schließt das Schreiben, jede Änderung ergibt dann `409`.
5. **Wiederverwenden:** `POST …/letters/{letter_id}/copy` legt einen neuen Entwurf an.

## Aufgabe aus dem Protokoll anlegen und abhaken

Für Aufgaben, die in einer Sitzung entstehen (#597). Lesen braucht `ausschuss.lesen`, Schreiben `ausschuss.schreiben`; das Modul `ausschuss` muss eingeschaltet sein, sonst `404`.

1. **Anlegen:** `POST …/committee/tasks` mit `item_id` (Punkt der Sitzung), `title` und optional `due_on`, `note` und `assignees`. Eine Person ist genau ein Mitglied (`membership_id`), ein Platz der Besetzung (`seat_id`, die Aufgabe gehört dem, der ihn innehat) oder ein freier Name (`name`); `tentative: true` schreibt `Max?` ins Protokoll. Neue Aufgaben gibt es nur, solange das Protokoll offen ist (`409`).
2. **Frist:** Ohne `due_on` zeigt die Antwort in `suggested_due` den Tag der nächsten Sitzung. Der Wert ist nur ein Vorschlag, die App sendet ihn bei Gefallen als `due_on`.
3. **Abhaken:** `PATCH …/tasks/{committee_task_id}` mit `status: done`. `completed_at` setzt der Server, jeder andere Status leert es. Status, Frist, Personen und Notiz bleiben auch nach dem Abschluss der Sitzung änderbar, der Titel nicht, und Löschen geht dann nicht mehr (beides `409`).
4. **Übersicht:** `GET …/committee/tasks` mit den Filtern `status`, `overdue`, `membership_id`, `name` und `meeting_id`. Aufgaben vertraulicher Punkte fehlen ohne `ausschuss.vertraulich`, ihre Ids antworten mit `404`.

## Aufgabe an die Organisation übergeben

Eine Aufgabe aus dem Protokoll wird zur Aufgabe eines Projekts (#597). Das braucht `ausschuss.schreiben` und `organisation.schreiben`; ist die Organisation ausgeschaltet, antwortet der Server mit `404`.

1. **Übergeben:** `POST …/committee/tasks/{committee_task_id}/handover` mit `project_id` eines offenen Projekts. Die Aufgabe muss offen sein (`open` oder `in_progress`), darf noch nicht übergeben sein und nicht zu einem vertraulichen Punkt gehören; das Projekt darf nicht abgeschlossen oder abgesagt sein (jeweils `409`). Ohne `organisation.schreiben` antwortet der Server mit `403`.
2. **Ergebnis:** In der Organisation entsteht eine Aufgabe mit Titel, Frist und der ersten Person der Ausschuss-Aufgabe. Die Ausschuss-Aufgabe wird `done` und trägt `handover` mit `kind`, `id`, `label` und `path`; `label` und `path` sind ohne `organisation.lesen`, bei ausgeschalteter Organisation oder nach dem Löschen der neuen Aufgabe `null`. Einen späteren Abgleich gibt es nicht.

## Alle meine Aufgaben

Eine Liste der eigenen offenen Aufgaben über alle Module (#597). `GET …/mine/tasks` fasst die Aufgaben der Organisation (`organisation.eigene`) und des Ausschusses (`ausschuss.eigene`) zusammen, nach Fälligkeit sortiert, ohne Frist zuletzt. Die Liste ist nur lesend: Die App öffnet die Aufgabe über `path` (Seite der Web-App) oder bearbeitet sie mit den Endpunkten des Moduls (`GET|PATCH …/committee/mine/tasks`, siehe „Organisation: Meine Aufgaben“ für die Organisation). Gibt kein Modul der Gruppe dem Mitglied Aufgaben, antwortet der Server mit `404`.

## Startseite „Für mich“

Die Startseite einer Gruppe zeigt dem Mitglied seine eigenen Punkte (#1365).

1. **Anzeigen:** `GET …/mine/blocks` liefert die Blöcke in der Reihenfolge des Mitglieds, je Block höchstens 5 Einträge und mit `total` die Zahl aller. Die App lässt Blöcke mit `total` = `0` weg; ist keiner übrig, zeigt sie einen Leerzustand.
2. **Öffnen:** Ein Eintrag nennt mit `module` und `id` das Objekt für die Endpunkte des Moduls und mit `path` die Seite der Web-App. Die ganze Liste kommt aus dem Endpunkt des Moduls, etwa `GET …/mine/tasks`.
3. **Anpassen:** Der Bearbeitungsmodus lädt mit `include_hidden=true` auch ausgeblendete Blöcke und speichert Reihenfolge und Auswahl als Ganzes mit `PUT …/mine/blocks/preferences`. `DELETE …/mine/blocks/preferences` stellt den Standard wieder her.
4. **Was darf ich öffnen:** Dafür bleibt `GET …/overview` zuständig, mit einer Kachel je erlaubter Seite.

Wer kein Mitglied ist (App-Admin, Service-Benutzer), bekommt `404` und braucht eine eigene Startseite ohne diese Blöcke.

## Beschlussbuch

Alle Beschlüsse der Sitzungen einer Gruppe, durchsuchbar (#597). Lesen braucht `ausschuss.lesen`, Schreiben `ausschuss.schreiben`; das Modul `ausschuss` muss eingeschaltet sein, sonst `404`.

1. **Festhalten:** `POST …/committee/items/{committee_item_id}/decisions` mit `text`, `result` (`accepted`, `rejected`), optional Stimmen, `amount`, `condition`. Solange das Protokoll offen ist, ist `number` `null`; Bearbeiten und Löschen gehen nur bei offenem Protokoll (`409`).
2. **Nummer:** Beim Abschluss der Sitzung vergibt der Server `JJJJ-NNN` (etwa `2026-007`), fortlaufend je Gruppe und Jahr und auch bei gleichzeitigen Abschlüssen ohne Doppelte. Die Nummer bleibt, auch beim Wieder öffnen.
3. **Ersetzen:** `replaces_ids` nennt frühere Beschlüsse, die der neue ersetzt oder aufhebt. Beide Seiten verweisen aufeinander (`replaces`, `replaced_by`). `PATCH …/decisions/{decision_id}` mit nur `replaces_ids` geht auch nach dem Abschluss.
4. **Suchen:** `GET …/committee/decisions` mit `q`, `year`, `rubric_id`, `amount_min`, `amount_max`, `meeting_id`, `numbered`. Offene Protokolle stehen zuerst, danach neueste Nummer zuerst.
5. **Exportieren:** `GET …/committee/decisions.csv` mit denselben Filtern; Semikolon, UTF-8 mit BOM, ohne Angabe nur nummerierte Beschlüsse (`numbered=true`). Beschlüsse vertraulicher Punkte fehlen in Liste und Datei ohne `ausschuss.vertraulich`.

## Themenspeicher

Themen sammeln, vorschlagen und aufnehmen (#598). Lesen braucht `ausschuss.lesen`, Einreichen und Aufnehmen `ausschuss.schreiben` (`403`); das Modul `ausschuss` muss eingeschaltet sein, sonst `404`. Vertrauliche Themen sieht nur, wer `ausschuss.vertraulich` hat (sonst `404`, in Listen fehlen sie), und nur damit lassen sie sich als vertraulich setzen (`403`).

1. **Einreichen:** `POST …/committee/topics` mit `title` und optional `description`, `rubric_id`, `wanted_for` (Tag der Sitzung oder ein Tag, per Konvention der erste, des gewünschten Monats) und `confidential`. Das Thema hat den Stand `requested`; `GET …/committee/topics` listet ohne `status` alles außer `done`, mit `wanted_month=YYYY-MM` nur die für den Monat vorgemerkten.
2. **Vorschläge:** `GET …/committee/meetings/{meeting_id}/topic-suggestions` nennt die Themen, die zur Sitzung passen: zuerst die für ihren Tag oder Monat gewünschten (`reason` `wanted`), dann `deferred` vor `open`.
3. **Aufnehmen:** `POST …/committee/meetings/{meeting_id}/topics` mit `topic_ids` macht aus jedem Thema einen Punkt im Abschnitt seiner Rubrik; das Thema hat dann den Stand `scheduled`. Geht nur bei geplanter oder laufender Sitzung und offenem Protokoll (sonst `409`), ganz oder gar nicht.
4. **Verlauf:** `GET …/committee/topics/{topic_id}` liefert in `history` jeden Punkt, der das Thema behandelt hat, mit Beschlüssen und Aufgaben. `PATCH` setzt `status` nur auf `requested` oder `done`; `DELETE` entfernt das Thema, die Punkte bleiben.
5. **Zurückgestellt:** Setzt ein Punkt `outcome: deferred` (`PATCH …/items/{committee_item_id}`), entsteht das Thema im Stand `deferred` schon in diesem Moment und taucht in den Vorschlägen der nächsten Sitzung auf; der Abschluss der Sitzung sichert nur ab (Punkte ohne Thema, am Ablauf vorbei gesetzte Ergebnisse) und ändert nichts, was eine spätere Sitzung schon behandelt hat. Das Protokoll nennt solche Themen in `deferred_topics`, die gewünschten in `wanted_topics`.

## Sitzung vorbereiten

Was die App einem Mitglied vor der Sitzung zeigt und zulässt (#601). Lesen braucht `ausschuss.lesen`, die eigene Teilnahme genügt damit; Themen einreichen `ausschuss.schreiben`. Das Modul `ausschuss` muss in `modules` von `GET /me` stehen, die Rechte stehen in `permissions` der Gruppe.

1. **Sitzung und Tagesordnung:** `GET …/committee/meetings` (die nächsten zuerst) und `GET …/committee/meetings/{meeting_id}` mit Abschnitten, Punkten, Vorbereitung und Teilnahme. Offline kommt dasselbe aus dem [Abgleich des Ausschusses](#ausschuss-offline-abgleichen).
2. **Teilnahme melden:** `PUT …/committee/meetings/{meeting_id}/attendance/me` mit `present`, `online` oder `excused`. Wer am Tag nicht zum Ausschuss gehört und nicht auf der Liste steht, bekommt `422`. Ohne Netz merkt sich die App die Antwort und sendet sie später; es gilt die zuletzt gesendete.
3. **Thema einreichen:** `POST …/committee/topics` mit `title` und optional `description`, `rubric_id` und `wanted_for`. `confidential: true` verlangt `ausschuss.vertraulich` (`403`). Das Thema bekommt den Stand `requested` und taucht in den Vorschlägen der Sitzung auf (`GET …/meetings/{meeting_id}/topic-suggestions`).
4. **Eigene Aufgaben:** `GET …/committee/mine/tasks` zeigt die offenen und die zuletzt erledigten Aufgaben, siehe [Aufgabe abhaken](#aufgabe-abhaken).
5. **Unterlagen:** `GET …/committee/meetings/{meeting_id}/documents` nennt die Dokumente und Links, die Datei lädt `file_path` einzeln. Dateien und alles Vertrauliche gibt es nur mit Netz.

## Protokoll mitschreiben

Das Protokoll führen die Nutzer in der Web-App; die erste Fassung der Apps liest es nur (#601). Die Routen stehen für eine spätere Mitschreibe-Ansicht bereit und entsprechen [Protokoll führen](#protokoll-führen). Schreiben braucht `ausschuss.schreiben`, das Abschließen `ausschuss.freigeben`.

1. **Lesen:** `GET …/committee/meetings/{meeting_id}/minutes`. Eine abgeschlossene Sitzung antwortet aus dem Schnappschuss, ein geschlossenes Protokoll liefert auch der [Abgleich](#ausschuss-offline-abgleichen) als Ganzes.
2. **Ergebnis eines Punkts:** `PATCH …/committee/items/{committee_item_id}` mit `result` und `version`, der `version`, die die App zuletzt gesehen hat. Hat jemand den Punkt inzwischen geändert, antwortet der Server mit `409`; `current` enthält den Stand des Servers, `submitted` die eigenen Felder. Die App zeigt beide, der Nutzer entscheidet und sendet mit der neuen `version` erneut. Ohne Netz gibt es keinen Abgleich der Stände, deshalb schreibt die App Ergebnisse nur online.
3. **Beschlüsse und Aufgaben:** `POST …/committee/items/{committee_item_id}/decisions` und `POST …/committee/tasks`, beides nur solange das Protokoll offen ist (`409`). Die Nummer `JJJJ-NNN` vergibt der Server beim Abschluss.
4. **Abschluss:** `POST …/committee/meetings/{meeting_id}/status` mit `final`, nur mit `ausschuss.freigeben`. Das Ergebnis ist `signing`, wenn eine Unterschrift verlangt wird (siehe [Protokoll führen](#protokoll-führen)), sonst `final`. Danach liefern alle Änderungen `409`.

## Aufgabe abhaken

Für Aufgaben, die dem Mitglied aus einer Sitzung zugewiesen sind (#601). Die Routen brauchen `ausschuss.eigene`, `ausschuss.lesen` ist nicht nötig.

1. **Laden:** `GET …/committee/mine/tasks` mit `open` und `recently_done` (die letzten 14 Tage). Die Aufgaben vertraulicher Punkte stehen ohne den Text des Punktes drin, außer für einen KI-Assistenten über den MCP-Server: Er bekommt sie nicht (`404` für ihre Id).
2. **Abhaken:** `PATCH …/committee/mine/tasks/{committee_task_id}` mit `{"status": "done"}`; `in_progress` und `open` nehmen den Haken zurück oder zeigen den Stand an, `note` hält eine Notiz fest. `dropped` setzt das Mitglied nicht (`422`). Die Aufgabe eines anderen Mitglieds antwortet mit `404`.
3. **Ohne Netz:** Die App merkt sich den Wechsel und sendet ihn später über dieselbe Route. Es gilt der zuletzt gesendete Stand, wiederholtes Senden schadet nicht. Danach holt sie den [Abgleich](#ausschuss-offline-abgleichen) neu.
4. **Alle Aufgaben:** `GET …/mine/tasks` fasst die Aufgaben aller Module zusammen, siehe [Alle meine Aufgaben](#alle-meine-aufgaben).

## Satzung ändern

Eine Ordnung des Vereins von der Änderung bis zum Vergleich (#752). Lesen braucht `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen`, alles Schreiben `ausschuss.vorlagen`; das Modul `ausschuss` muss eingeschaltet sein, sonst `404`.

1. **Entwurf anlegen:** `POST …/committee/bylaws/{bylaw_id}/versions` (bei einer neuen Ordnung vorher `POST …/committee/bylaws` mit `kind` und `title`). Der Entwurf ist eine Kopie der Fassung `in_force`; je Ordnung gibt es nur einen (`409` mit `already_exists` beim zweiten).
2. **Gliederung ersetzen:** `PATCH …/versions/{version_id}` mit `sections` und der gelesenen `version` (`409`, wenn jemand die Gliederung inzwischen geändert hat). Die App schickt immer die ganze Gliederung, nicht nur die geänderten Paragraphen. Ein Entwurf lässt sich beliebig oft ändern oder mit `DELETE` verwerfen.
   Statt die Gliederung abzutippen, fügt die App den kopierten Text ein: `POST …/versions/{version_id}/parse` mit `text` liefert `sections`, `warnings` und `ignored`, speichert aber nichts. Nach der Durchsicht geht `sections` unverändert oder korrigiert per `PATCH` zurück.
3. **Beschließen:** `POST …/versions/{version_id}/status` mit `status` = `adopted`, `adopted_on` und optional `adopted_by` (etwa „Mitgliederversammlung“) und `decision_id` (Beschluss des Ausschusses). Danach ist die Fassung nicht mehr änderbar. Ein KI-Assistent (MCP) bekommt hier `403`; Beschließen und Inkraftsetzen macht das Mitglied.
4. **In Kraft setzen:** dieselbe Route mit `status` = `in_force` und `in_force_from`. Die bisherige Fassung wird `superseded`; der Tag muss nach ihrem Inkrafttreten liegen. Er darf in der Zukunft liegen, bis dahin gilt die bisherige Fassung.
5. **Vergleichen:** `GET …/versions/{version_id}/diff?to_version_id=<andere Fassung>` zeigt je Paragraph und Absatz `added`, `changed`, `removed`, `moved` oder `unchanged`. `GET …/bylaws/{bylaw_id}/at?day=<Tag>` liefert die Fassung, die an einem Tag galt.

Mitglieder ohne `ausschuss.vorlagen` sehen nur Fassungen `in_force` und `superseded`; Entwürfe und beschlossene Fassungen antworten für sie mit `404`.

## Ausschuss offline abgleichen

Die App hält den Ausschuss der Gruppe offline vor (#601): Sitzungen mit Rubriken und Teilnahme, Themen, Punkte, Beschlüsse, Aufgaben, die Liste der Dokumente, Termine und die abgeschlossenen Protokolle als Ganzes. Sie braucht `ausschuss.lesen`, das Modul `ausschuss` und `committee_sync` in den `features` des Servers. Der Ablauf entspricht der [Planung](#planung-offline-abgleichen).

1. **Vollabgleich:** `GET /g/{slug}/committee/sync` ohne `since`. Solange `has_more` wahr ist, sofort mit `since=<cursor>` weiter. Nach der letzten Seite löscht die App alles Lokale des Ausschusses, was der Vollabgleich nicht genannt hat, und speichert den letzten `cursor`.
2. **Delta:** `GET …/committee/sync?since=<cursor>`, seitenweise bis `has_more` falsch ist. Objekte der Antwort ersetzen den gespeicherten Stand ganz, `deleted` entfernt sie. Eine gelöschte Sitzung nimmt ihre Punkte, Beschlüsse, Aufgaben, Dokumente und Protokolle mit. `minutes` ersetzt das gehaltene Protokoll; fehlt es bei einer Sitzung, die nicht mehr geschlossen ist, verwirft die App es.
3. **`410` mit `cursor_expired`:** Der Cursor ist zu alt (90 Tage), unlesbar, oder die Mitglieder, die Module oder der Verein der Gruppe oder die eigenen Rechte haben sich geändert. Die App beginnt wieder mit dem Vollabgleich.
4. **`403`:** Dem Mitglied wurde `ausschuss.lesen` entzogen. Die App löscht alle lokalen Daten des Ausschusses dieser Gruppe samt dem Cursor und zeigt das Modul nicht mehr. Dasselbe gilt bei `404`, wenn das Modul ausgeschaltet oder die Mitgliedschaft beendet ist.
5. **Vertrauliches nie offline:** Vertrauliche Punkte und Themen, ihre Beschlüsse, Aufgaben und Dokumente und die vertraulichen Einträge der Protokolle kommen nie in den Abgleich, auch nicht mit `ausschuss.vertraulich`. Wird ein Punkt vertraulich (oder ein Beschluss, eine Aufgabe, ein Dokument auf einen vertraulichen Punkt verschoben), steht er in `deleted`, die App löscht ihn; abgeschlossene Protokolle, die ihn nennen, kommen ohne ihn neu (#1087). Geburtstage und Verknüpfungen fehlen in den Protokollen des Abgleichs. Wer sie lesen darf, holt sie nur online (`GET …/committee/meetings/{meeting_id}`, `…/minutes`) und speichert sie nicht auf dem Gerät.
6. **Dateien nur online:** Der Abgleich nennt Dokumente nur mit Angaben; die Datei lädt die App über `file_path` einzeln und nur mit Netz.
7. **Abgeleitete Werte:** Nummer eines Punktes, überfällige Aufgaben und Hinweise zu Terminen rechnet die App aus den Zeilen und dem heutigen Tag.

Schreiben bleibt online mit den bestehenden Routen: Aufgaben abhaken, Themen einreichen und die Teilnahme melden darf die App ohne Netz vormerken und später senden, siehe [Aufgabe abhaken](#aufgabe-abhaken) und [Sitzung vorbereiten](#sitzung-vorbereiten).

## Kartei offline abgleichen

Die App hält die Kartei des Vereins offline vor (#726): die Personen als ganzes Stammblatt. Bankdaten, Beiträge, Ehrungen, Qualifikationen und Beziehungen gehören nicht dazu und bleiben online. Der Ablauf gleicht dem des Ausschusses.

1. **Vollabgleich:** `GET /g/{slug}/register/sync` ohne `since`. Solange `has_more` wahr ist, sofort mit `since=<cursor>` weiter. Nach der letzten Seite löscht die App alle lokalen Personen, die der Vollabgleich nicht genannt hat, und speichert den letzten `cursor`.
2. **Delta:** `GET …/register/sync?since=<cursor>`, seitenweise bis `has_more` falsch ist. Jede Person der Antwort ersetzt den gespeicherten Stand ganz, `deleted` entfernt Personen.
3. **`410` mit `cursor_expired`:** Der Cursor ist zu alt (90 Tage), unlesbar, aus der Zukunft, oder die Mitglieder, die Module oder der Verein der Gruppe oder die eigenen Rechte haben sich geändert. Die App beginnt wieder mit dem Vollabgleich.
4. **`403` oder `404`:** Fehlt `mitglieder.lesen` oder ist das Modul in der Gruppe aus, löscht die App die lokale Kartei samt dem Cursor und zeigt sie nicht mehr. Der Cursor muss mit weg: Bekommt das Mitglied dasselbe Recht zurück, gilt er sonst wieder und liefert nur die Änderungen seither.
5. **Ein Verein, eine Kartei:** Die Kartei gehört dem Verein. Hat die App mehrere Gruppen desselben Vereins mit dem Modul, hält sie die Kartei nur einmal; der Cursor gehört aber der Gruppe, in der er ausgegeben wurde.
6. **Nicht offline:** `memo` und `access_link` kommen nie (immer `null`). Felder mit Sichtbarkeit `bearbeiten` und Fotos nicht freigegebener Personen nur mit `mitglieder.bearbeiten`. Fotos lädt die App einzeln über `GET …/people/{person_id}/photo`.
7. **Abgeleitete Werte:** `age`, `minor`, `main_status`, `current` und `active_years` gelten für den Tag der Antwort; die App rechnet sie bei Bedarf selbst neu. `guardian_missing` kommt mit dem Delta neu, wenn eine Beziehung zu Erziehungsberechtigten dazukommt oder wegfällt; am 18. Geburtstag endet es ohne neue Lieferung, die App wertet es nur zusammen mit `minor` aus.
8. **Profilbilder:** Ändert sich das Profilbild des verknüpften Logins, kommt die Person mit neuem `photo` im Delta, sofern sie kein eigenes Foto in der Kartei hat. Einem neuen Namen des Logins oder eines Instruments folgt das Delta nicht.

## Buchhaltung offline abgleichen

Die App des Kassiers hält die Bücher des Vereins offline vor (#706): Stammdaten, Belege, Buchungen, Vorschläge und die Auslagen. Sie braucht `buchhaltung.lesen`, Modul `buchhaltung`, und `accounting_sync` in den `features` des Servers. Die Buchhaltung läuft in genau einer Gruppe des Vereins, die App hält sie also einmal je Verein.

1. **Vollabgleich:** `GET /g/{slug}/accounting/sync` ohne `since`. Solange `has_more` wahr ist, sofort mit `since=<cursor>` weiter. Nach der letzten Seite löscht die App alles Lokale der Bücher, was der Vollabgleich nicht genannt hat, und speichert den letzten `cursor`.
2. **Delta:** `GET …/accounting/sync?since=<cursor>`, seitenweise bis `has_more` falsch ist. Jedes Objekt ersetzt den gespeicherten Stand ganz, auch die Zeilen und `document_ids` einer Buchung. `deleted` entfernt Objekte. Den Cursor speichert die App nach jeder übernommenen Seite.
3. **Reihenfolge:** Ein Objekt kann eines nennen, das erst auf einer späteren Seite kommt. Die App prüft Verweise deshalb erst nach der letzten Seite.
4. **Belege:** Der Abgleich nennt nur die Angaben. Die Datei lädt die App einzeln über `GET …/accounting/documents/{accounting_document_id}/file`, am besten erst beim Öffnen oder im WLAN. Mit `sha256` erkennt sie, ob sie die Datei schon hat. `waiting` sagt, ob der Beleg noch auf eine Buchung wartet, auch bei Belegen von Sachspenden, die selbst nicht im Abgleich sind. Für Belege, die sie vor diesem Feld geladen hat, macht die App einmal einen Vollabgleich.
5. **Abgeleitete Zahlen:** Bestände, Summen, Rest des Budgets und „storniert“ rechnet die App aus den Buchungen. Entwürfe zählen nicht. Anfangsbestände (`opening_balances`) und Budget (`budget_lines`) stehen am Geschäftsjahr, ändert sich eins davon, kommt das ganze Jahr wieder. Online liefert `GET …/accounting/overview` die fertigen Zahlen. Der Bestand dort ist der von heute, Buchungen mit späterem Datum stehen getrennt in `upcoming`.
6. **`410` mit `cursor_expired`:** wieder bei Schritt 1 beginnen (90 Tage kein Abgleich, Mitglieder, Module oder Verein der Gruppe oder eigene Rechte geändert, Cursor unlesbar).
7. **`403` oder `404`:** Fehlt `buchhaltung.lesen` oder ist das Modul in der Gruppe aus, löscht die App die Bücher samt den geladenen Belegen und dem Cursor und zeigt sie nicht mehr.

**Entscheiden geht nur online:** Eine Auslage freigeben (`POST …/accounting/expenses/{accounting_expense_claim_id}/approve`) und einen Vorschlag buchen (`POST …/accounting/entries` mit `proposal_id` und `proposal_version`) sendet die App sofort, mit der `version` aus dem Abgleich. Ein `409` heißt: Jemand war schneller, die App holt ein Delta und zeigt den neuen Stand. Hat sich nur der Kauf hinter einem Vorschlag geändert, wird gebucht, und der Vorschlag steht danach auf `changed`. Nichts davon legt sie ohne Netz in eine Warteschlange, sonst würde sie auf einem alten Stand entscheiden. Festschreiben gibt es nur im Web.

**Auf dem Gerät:** Die Bücher sind vertraulich. Die App legt sie verschlüsselt ab, nimmt sie aus der Sicherung des Geräts heraus und löscht sie beim Abmelden. Bankdaten kommen im Abgleich nie und werden auch nicht gespeichert, wenn die App sie online liest.

## Auslage einreichen, auch ohne Netz

Jedes Mitglied mit `buchhaltung.auslagen` reicht Auslagen mit einem Foto des Belegs ein (#699, #706), auch dort, wo kein Netz ist.

1. **Erfassen:** Die App vergibt eine eigene `client_id` (UUID) und speichert Betrag, Tag, Zweck und das Foto. Ohne Netz legt sie die Auslage in eine Warteschlange und zeigt sie als „noch nicht gesendet“.
2. **Senden:** `POST …/accounting/my-expenses` mit `client_id`. `201` heißt: eingereicht. `200` heißt: Die Auslage war schon da (die erste Antwort ging verloren), die App übernimmt die Antwort. Beides streicht sie aus der Warteschlange.
3. **Fehler:** Bei `409` mit `client_id_taken` wählt die App eine neue `client_id` und sendet erneut. Bei `409` mit `quota_exceeded` und bei `429` versucht sie es später. Bei `422` zeigt sie die Meldung und lässt das Mitglied die Auslage ändern.
4. **Bankverbindung:** Die IBAN lässt die App leer, wenn der Server eine gemerkt hat (`GET …/my-expenses/payout-details`). Eine neu eingegebene hält sie nur, bis die Auslage gesendet ist.
5. **Abgleich:** `GET …/accounting/my-expenses/sync` liefert die eigenen Auslagen mit ihrem Stand, im selben Ablauf wie [Buchhaltung offline abgleichen](#buchhaltung-offline-abgleichen), mit eigenem Cursor. Über `client_id` findet die App ihren Eintrag wieder.
6. **Ändern und löschen** geht online, solange niemand sie freigegeben hat (`can_change` und `can_delete` in der Antwort der Online-Routen). Beim Ändern geht `version` mit.

**Entwürfe (#707):** Wer noch nicht alles hat, legt online einen Entwurf an (`POST …/my-expenses/drafts`), auch ein KI-Assistent im Namen des Mitglieds. Die App listet sie mit `GET …/my-expenses/drafts`, `missing` nennt, was fehlt. Typisch fotografiert das Mitglied dort nur noch den Beleg (`PUT …/file`) und reicht ein (`POST …/submit`). Kommt die Antwort nicht an, sendet die App noch einmal und bekommt dieselbe Auslage mit `200`. Entwürfe kommen nicht mit dem Abgleich, und Tutti löscht sie ein Jahr nach der letzten Änderung (`deleted_on`).

## Kasse zählen, auch ohne Netz

Bei einem Fest wird die Kasse oft dort gezählt, wo kein Netz ist (#698, #706).

1. **Vorher laden:** Mit `organisation.lesen` kommen die Kassen in `cash_registers` mit [`GET …/organisation/sync`](#planung-offline-abgleichen). Wer nur für eine Kasse zuständig ist (`organisation.eigene`), lädt sie mit `GET …/organisation/cash-registers` und `GET …/cash-registers/{cash_register_id}`, solange noch Netz da ist.
2. **Zählen:** Die App rechnet die Summe aus den Stückzahlen, vergibt eine `client_id` und merkt sich den Zeitpunkt als `counted_at`. Ebenso hält sie fest, was bar aus der Kasse bezahlt wurde.
3. **Senden:** `POST …/counts` und `POST …/expenses` in der Reihenfolge des Erfassens. `201` heißt: eingetragen, `200`: war schon da. Beide Antworten enthalten die ganze Kasse. Den Beleg einer Ausgabe schickt die App danach mit `PUT …/expenses/{cash_expense_id}/receipt`, die Id findet sie über `client_id` in der Antwort.
4. **Wenn es nicht passt:** `409` (`already_exists` oder `closed`) kommt etwa, wenn inzwischen jemand anderes das Wechselgeld oder den Endstand eingetragen oder die Kasse abgeschlossen hat. Die App verwirft die Zählung dann nicht, sondern zeigt sie neben dem Stand des Servers und lässt das Mitglied entscheiden. Bei `409` mit `client_id_taken` wählt sie eine neue `client_id`.
5. **Bestätigen und abschließen** geht nur online: Wer bestätigt, soll die Zahlen aller sehen.

## Kalender abonnieren

Aufgaben, Schichten, Veranstaltungstage und Ausschusssitzungen im Kalender des Telefons (#604). Die App bietet es an, wenn `GET /server` den Schlüssel `calendar_feed` in `features` nennt.

1. **Stand lesen:** `GET /me/calendar` zeigt, ob es schon einen Link gibt (`exists`), wann ein Kalender ihn zuletzt abgerufen hat und die wählbaren `kinds`. Ist `kinds` leer, gibt es für den Benutzer nichts zu abonnieren, die App blendet das Abo aus.
2. **Abonnieren:** `POST /me/calendar` (optional mit `kinds`) erzeugt den Link. Die App übergibt `webcal_url` an das System, iOS und macOS öffnen damit ihre Kalender-App und legen das Abo an. Google Kalender kann kein `webcal://`: Dort kopiert der Benutzer `url` (https) und fügt sie im Browser unter „Weitere Kalender“ › „Per URL“ ein, die App bietet dafür „Link kopieren“.
3. **Link nur jetzt:** Der Server speichert nur einen Hash, spätere Antworten enthalten den Link nie. Die App speichert ihn nicht und zeigt ihn nur in dieser Sitzung. Braucht der Benutzer ihn wieder, ruft sie `POST` erneut auf: Das macht den alten Link sofort ungültig, das Abo muss neu angelegt werden. Die App warnt vorher.
4. **Auswahl ändern:** `PUT /me/calendar/kinds` mit `kinds`. Der Link bleibt, der Kalender übernimmt die Auswahl beim nächsten Abruf (Google oft erst nach Stunden).
5. **Beenden:** `DELETE /me/calendar` löscht den Link. Das Abo im Kalender entfernt der Benutzer selbst, bis dahin ruft der Kalender ins Leere (`404`).

Der Kalender ist schreibgeschützt: Abhaken und Ändern geht weiter nur in Tutti.

## Export eines Kontos

Für Besitzer eines Kontos (`GET /accounts`):

1. `POST /accounts/{account_id}/exports` startet den Export, die Antwort ist `202` mit `status` = `queued`.
2. Die App fragt `GET /accounts/{account_id}/exports` alle paar Sekunden ab, bis der Auftrag `done` oder `failed` ist (`error` nennt den Grund).
3. Bei `done` lädt `GET …/exports/{export_id}/download` das ZIP. Es liegt sieben Tage bereit (`expires_at`), danach antwortet der Server `404` und die App startet einen neuen Export.

Das ZIP enthält `export.json` (alles, was der Import braucht, Format `tutti-account-export`, Version 3, je Gruppe mit dem Inventar unter `modules.inventar` und der Planung unter `modules.organisation` und dem Ausschuss unter `modules.ausschuss`), CSV-Tabellen unter `metadata/` (u. a. `inventar.csv`, `organisation.csv`, `ausschuss.csv` und `ausschuss-beschluesse.csv` mit Nummer, Ergebnis und Ersetzungen aller Beschlüsse) und die PDFs unter `files/<gruppe>/<notensatz>/`. Die Buchhaltung steht einmal je Konto in `files/<gruppe>/buchhaltung/buchhaltung.json` der führenden Gruppe, ihre Belege, Zuwendungsbestätigungen und Prüfberichte liegen daneben. Die Mitgliederkartei steht ebenso einmal je Konto in `files/<gruppe>/mitglieder/mitglieder.json` der ersten Gruppe, Fotos, Urkunden und Nachweise liegen daneben. Der Export enthält auch die vertraulichen Punkte des Ausschusses und die IBANs der Buchhaltung und der Mitglieder im Klartext, deshalb bleibt er den Besitzern des Kontos vorbehalten; Löschvermerke des Abgleichs gehören nicht dazu. Der Import in eine andere Installation läuft über die Verwaltung im Web.

## Export eines Teils der Gruppe

Für Mitglieder mit Einrichtungs- und Leserecht eines Teils (#924):

1. `GET /g/{slug}/export` nennt die Teile, die das Mitglied exportieren darf (`key`, `name`). Ist die Liste leer, blendet die App den Export aus.
2. `POST /g/{slug}/export/{module}` mit dem `key` startet den Export, die Antwort ist `202` mit `status` = `queued`. Läuft für diesen Teil schon einer, antwortet der Server `409`.
3. Die App fragt `GET /g/{slug}/export/{module}` alle paar Sekunden ab, bis der Auftrag `done` oder `failed` ist (`error` nennt den Grund).
4. Bei `done` lädt `GET …/export/{module}/{module_export_id}/download` das ZIP. Es liegt sieben Tage bereit (`expires_at`), danach antwortet der Server `404` und die App startet einen neuen Export.

Das ZIP enthält nur, was das Mitglied lesen darf. Exporte, die jemand mit mehr Rechten gestartet hat, erscheinen nicht in seiner Liste.

## QR-Code scannen

Mappen und Notensätze tragen einen QR-Code mit einem Kurzlink (`short_link_url` aus `GET /server`, z. B. `https://noten.example.org/l/{code}`). Etiketten dafür entstehen mit `POST /g/{slug}/scores/labels`. Inventargegenstände tragen ebenso einen Kurzlink, ihre Etiketten entstehen mit `POST /g/{slug}/inventory/labels`.

0. **Art erkennen:** Ist der Pfad der gescannten Adresse genau `/app`, ist es ein Setup-Code (siehe [Server hinzufügen und anmelden](#server-hinzufügen-und-anmelden)). Beginnt er mit `/l/`, ist es ein Kurzlink (`/l/{code}`), weiter mit Schritt 1.
1. **Link erkennen:** Passt der gescannte Text zum `short_link_url` eines Servers, den die App kennt, ist es ein Kurzlink dieses Servers. Gehört die Adresse zu keinem bekannten Server, bietet die App „Server hinzufügen“ an (siehe [Server hinzufügen und anmelden](#server-hinzufügen-und-anmelden)).
2. **Auflösen:** `GET /api/v1/links/{code}` mit dem Token dieses Servers. `404` heißt: Code unbekannt, nicht Mitglied, Modul aus oder Objekt gelöscht (nicht zu unterscheiden). `403` heißt: kein Recht der Art. `429`: kurz warten (`Retry-After`).
3. **Öffnen:** Mit `api_path` das Objekt laden (bei Notensätzen `GET /g/{slug}/scores/{id}`, bei `kind` `inventar.item` `GET /g/{slug}/inventory/items/{id}`; ein nur freigegebener Gegenstand einer fremden Hauptgruppe ergibt `404`).
4. **Ohne Netz:** Schritt 2 geht dann nicht. Die App sucht den Code aus der Adresse als `short_code` im Bestand des letzten Abgleichs, bei Notensätzen in `score_sets` (siehe [Offline-Abgleich](#offline-abgleich)), bei Gegenständen in `items` (siehe [Inventar offline abgleichen](#inventar-offline-abgleichen)), und öffnet das Objekt von dort. Den Code vergleicht sie in Großbuchstaben. Findet sie ihn nicht, braucht sie die Verbindung: Der Code entstand nach dem letzten Abgleich, oder das Objekt gehört nicht zum Bestand der App.

**Scanner in der App:** Setup-Code (`<BASE_URL>/app`) und Kurzlinks (`/l/{code}`) auf Etiketten liest die App mit ihrem eigenen QR-Scanner, der schnell erreichbar sein soll, weil Etiketten oft gescannt werden. Bei `/app` übernimmt sie die Serveradresse (ohne Pfad) und startet die Anmeldung (Server hinzufügen bzw. zum bekannten Server wechseln). Bei `/l/{code}` macht sie mit dem Ablauf ab Schritt 2 weiter. Universal Links (iOS) und App Links (Android) gibt es nicht, der Server liefert weder `/.well-known/apple-app-site-association` noch `/.well-known/assetlinks.json`: Die Systeme öffnen nur Links von Domains, die beim Build der App feststehen, und jede Instanz hat ihre eigene Domain. Die Kamera des Systems öffnet beides im Browser. Dort verlangt `/l/{code}` eine Anmeldung und leitet zum Notensatz weiter, `/app` zeigt die öffentliche Anleitung zur Einrichtung. Hat der Betreiber `OIDC_API_AUDIENCE` nicht gesetzt (App-Zugang aus), zeigen `/app` und die Profilseite nur den Hinweis „nicht eingeschaltet“, einen Setup-QR-Code gibt es dann nicht.

## Fehlerbehandlung in der App

- `401`: Token erneuern und genau einmal wiederholen, danach neu anmelden.
- `503` mit `Retry-After`: Der Anmeldedienst des Servers ist nicht erreichbar. Das Token nicht verwerfen und nicht abmelden, nach `Retry-After` (30 Sekunden) mit demselben Token wiederholen, in der Zwischenzeit den Zwischenspeicher zeigen.
- `403`: Die Funktion gehört dem Notenwart. Die App sollte sie bei einem Mitglied gar nicht anbieten (`permissions`), kommt `403` trotzdem, haben sich die Rechte geändert: `GET /me` neu laden.
- `404`: Auf einen Pfad, den die App vorher aus der Antwort des Servers hatte, heißt das: Das Objekt wurde gelöscht, das Modul ausgeschaltet oder die Mitgliedschaft entfällt. `GET /me` neu laden und die Ansicht aktualisieren.
- `409`: Den Zustand neu laden (Setlist gespielt? Auftrag noch nicht fertig?) und dem Benutzer `message` zeigen.
- `422`: `message` dem Benutzer zeigen, Eingaben behalten.
