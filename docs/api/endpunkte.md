# Endpunkte

Alle Pfade beginnen mit `/api/v1`. Grundlagen (Anmeldung, Fehler, Rechte, Konventionen) stehen in der [README](README.md), die Felder der Modelle in [modelle.md](modelle.md). `{slug}` ist der Kurzname der Gruppe aus `GET /me` (`groups[].slug`).

Zu jedem Endpunkt stehen **Rolle** (wer ihn aufrufen darf) und **Modul** (ohne eingeschaltetes Modul der Gruppe antwortet er mit `404`). Die Fehler, die für jeden Aufruf gelten, stehen nicht jedes Mal dabei: `401` ohne gültiges Token, `404` für fremde Gruppen (außer für App-Admins, die in jeder Gruppe alle Rechte haben) und Objekte, `403` bei zu niedriger Rolle, `422` bei Schema-Verstößen, `503` mit `Retry-After`, wenn der Anmeldedienst für das Token gebraucht wird und nicht erreichbar ist oder die Datenbank kurz ausfällt (siehe [README](README.md#fehler)).

**Brechende Änderung (23.12.2026, #1111):** Jeder Fehler hat jetzt dieselbe Form, `{"detail": {"code", "message", "errors"}}` ([ErrorOut](modelle.md#errorout)). `detail` ist nie mehr ein Text oder eine Liste: Der Text zum Anzeigen steht in `detail.message`, die abgelehnten Felder in `detail.errors`, `current` und `submitted` eines geänderten Tagesordnungspunkts ebenfalls in `detail`. Eine abgelehnte Eingabe ist immer `422`, nie mehr `400`; steht der Zustand im Weg (Name vergeben, letzter Besitzer, noch in Gebrauch), ist es `409` mit einem `code`. Tutti ist in der Alpha, die Änderung geschah ausnahmsweise innerhalb von `/api/v1`.

**Brechende Änderung (23.12.2026, #1111):** Felder folgen jetzt überall denselben [Regeln](README.md#konventionen):

- Eine Anfrage mit einem unbekannten Feld ist `422`, bisher wurde es übergangen.
- Beträge und andere Dezimalzahlen sind Text (`"12.50"`), auch in Anfragen; eine JSON-Zahl ist `422`.
- Uhrzeiten sind `HH:MM` ohne Sekunden und heißen `…_time`: `starts_at` → `start_time`, `ends_at` → `end_time`, `meeting_at` → `meeting_time`, `drop_off_from` → `drop_off_time` (Termine, Sitzungen und Vorlagen des Ausschusses, Schichten, Mitbringliste, jeweils auch im Sync).
- Ein leerer Wert in einer Antwort ist `null`, nie mehr `""`.
- Beim Ändern leert `null` ein Feld; wo immer ein Wert stehen muss, sind `null` und leerer Text `422` statt übergangen. `clear_iban` entfällt, `iban: null` entfernt eine gespeicherte IBAN.

**Brechende Änderung (23.12.2026, #1111):** Listen, die mit den Jahren wachsen, kommen jetzt alle in derselben Form, mit `items`, `total`, `page` und `per_page` (siehe [Konventionen](README.md#konventionen)):

- Bisher einfache Listen sind jetzt Seiten: Datenexporte, Rollenprotokoll, Setlists, Importe, Wartungen und Inventuren, Projekte, offene Aufgaben, Kontakte und Helfer der Organisation, Sitzungen, Beschlüsse, Aufgaben, Themen, Termine und die Chronik der Ämter im Ausschuss, Änderungshinweise und Qualifikationen der Mitgliederkartei.
- `limit` und `offset` heißen `page` und `per_page` (Ausleihen und ihre Personen, Rollenprotokoll, Suche und Themen des Ausschusses).
- Die Einträge heißen immer `items`, bisher auch `people`, `hits`, `pieces`, `rows`, `entries`, `documents`, `transactions`, `imports`, `proposals`, `expenses`, `donors`, `donations` und `receipts`. `pages` entfällt.
- Eine Inventur nennt nur noch ihren Stand. Die Einträge kommen seitenweise von `GET /g/{slug}/inventory/counts/{count_id}/entries`, einer allein von `…/entries/{count_entry_id}`. `CountDetailOut` entfällt, Anlegen, Lesen und Abschließen antworten mit [CountOut](modelle.md#countout) (#1076).
- Eine Seite hinter der letzten ist leer, bisher kam bei einigen Listen die letzte noch einmal.
- `per_page` geht überall von 1 bis 200, Standard 50. `total` im Katalog zählt die Treffer der Suche.

**Brechende Änderung (23.12.2026, #1111):** Namen und Methoden sind überall gleich, und wer ein ganzes Objekt ersetzt, muss den gelesenen Stand nennen:

- `version` ist Pflicht bei `PUT` eines Notensatzes und seiner Besetzung, einer Setlist, einer Projektvorlage, einer Kasse mit ihren Zählungen und Ausgaben, eines Getränkeartikels und einer Lieferung, beim Rest der Getränke und bei `sections` einer Fassung einer Ordnung. Fehlt sie, kommt `422`, ist sie veraltet, `409` mit `version_conflict`. Neu ist `version` am Notensatz (auch im Abgleich), an der Projektvorlage und an der Fassung einer Ordnung. Die Projektvorlage steht beim `PUT` jetzt in `document`.
- Der Abgleich heißt überall `…/sync`: `GET /g/{slug}/changes`, `…/inventory/changes` und `…/organisation/changes` heißen `GET /g/{slug}/sync`, `…/inventory/sync` und `…/organisation/sync`. In `features` heißt `changes` jetzt `score_sync`, `inventory_changes`, `organisation_changes`, `committee_changes` und `accounting_changes` heißen `inventory_sync`, `organisation_sync`, `committee_sync` und `accounting_sync`, neu ist `register_sync`.
- `deleted` nennt in `…/register/sync` und `…/accounting/my-expenses/sync` wie in jedem Abgleich `kind` und `id`, bisher nur Ids.
- Die Reihenfolge setzt überall `PUT …/order`, bisher im Ausschuss `POST` (Tagesordnung, Ämter, Rubriken, Sitze).
- Pfade ohne Rechnernamen heißen `…_path`: `file_url` → `file_path`, `preview_url` → `preview_path`, `avatar_url` → `avatar_path`. Dateigrößen heißen `size_bytes` (bisher in der Buchhaltung `size`), der Stand eines Exports `status` (bisher `state`).
- Weggefallen sind `part_number` (es gilt `part`), `missing` der Besetzung (es gilt `missing_parts`), `from_oidc` der Mitglieder und `enabled` in den Angaben zu Ausschuss, Mitgliedern und Buchhaltung.
- `POST …/loans/batch` antwortet in Noten und Inventar gleich ([LoanBatchOut](modelle.md#loanbatchout)) und speichert überall alles oder nichts. `detail.problems` nennt das Objekt als `object_id`, bisher im Inventar `item_id`, auch bei `…/parts`.
- Beim `PUT` einer Setlist gibt es kein `template_id` mehr, bisher wurde es übergangen.
- `POST …/offices/defaults`, `…/rubrics/defaults` und `…/drinks/copy` antworten mit `201`.

**Brechende Änderung (24.12.2026, #722):** Der Beginn eines Status, eines Bereichs und einer Funktion (`valid_from`) und der Tag einer Qualifikation (`obtained_on`) können in Antworten `null` sein, weil ihn niemand mehr kennt. Beim Anlegen und Ändern eines Zeitraums bedeutet `valid_from: null` jetzt „unbekannt“, bisher war es bei diesen drei Verläufen heute. Fehlt das Feld, gilt weiter heute. Bei `bulk-periods` und bei `initial_status_from` einer neuen Person ist `null` weiter heute. Fällige Ehrungen haben das neue Feld `incomplete`, die Bestellliste die Spalte „Hinweis“.

**Brechende Änderung (24.12.2026, #1060):** In `GET /g/{slug}/accounting/overview` zählen `balance` und `total_balance` nur noch Buchungen bis einschließlich heute. Bisher enthielten sie auch Buchungen mit späterem Datum. Was für spätere Tage schon gebucht ist, steht jetzt getrennt in `upcoming` und `total_upcoming`. `upcoming` umfasst alle späteren Buchungen, auch die eines folgenden Geschäftsjahrs, die bisher fehlten. Die Summe beider Felder ist deshalb nur dann der bisherige Wert, wenn im folgenden Geschäftsjahr noch nichts gebucht ist.

**Brechende Änderung (24.12.2026, #1183, #1077, #1222):** Drei Eingaben, die bisher angenommen wurden, sind jetzt `422` mit dem Namen des Felds in `detail.errors`. Gespeicherte Daten ändern sich nicht:

- **Jahr eines Tages (#1183):** Ein neuer Tag vor 1900 oder mehr als 100 Jahre nach heute wird abgelehnt. Felder für lange Zurückliegendes nehmen Tage ab dem Jahr 1000 (siehe [Konventionen](README.md#konventionen)). Ein früher gespeicherter Tag außerhalb der Grenzen blockiert andere Änderungen am selben Objekt nicht, und Importe übernehmen ihn.
- **Namen der Felder (#1183):** `detail.errors` nennt das Feld so, wie es in der Anfrage heißt. Bei einer wiederkehrenden Buchung ist ein falscher nächster Tag jetzt `next_on` (bisher `booked_on`), bei `…/proposals/catch-up` heißen die Tage `starts_on` und `ends_on` (bisher `first` und `last`).
- **Ausgabe und Rückgabe (#1077):** `issued_on` und `returned_on` einer Ausleihe liegen nie in der Zukunft. Das gilt für Noten und Inventar, einzeln, für mehrere Objekte (`…/loans/batch`) und für eine ganze Übergabe (`…/handover`). Die geplante Rückgabe `due_on` darf weiter in der Zukunft liegen.
- **Spieldauer (#1222):** `duration_seconds` eines Notensatzes ist höchstens 59999 (999:59 Minuten), bisher 2147483647. Eine längere, schon gespeicherte Dauer darf beim `PUT` unverändert zurückkommen.

**Brechende Änderung (24.12.2026, #1233):** Das [Schema](openapi-v1.json) nennt jetzt für jede Eingabe die festen Werte (`enum`) oder die Grenze (`maxLength`, `maxItems`, `maximum`), die der Server prüft. Kein bisher gültiger fester Wert fällt weg. Die folgenden Felder hatten noch gar keine Grenze, darüber ist die Anfrage jetzt `422` mit dem Namen des Felds. Was schon gespeichert ist, darf unverändert zurückkommen. Alle anderen Grenzen im Schema prüfte der Server schon vorher, oder ein größerer Wert ändert weiterhin nichts (`position`, `version`):

- **Texte eines Notensatzes (500 Zeichen):** `title`, `composer`, `arranger`, `publisher`, `genre`, `gema_work_number`, `difficulty`, jedes Stichwort in `tags`, `archive_number` und `storage_location`. Beim Bestätigen eines Imports gilt das für `title`, `composer`, `arranger` und `archive_number`, im Stückkatalog für `title`, `composer`, `arranger`, `publisher`, `genre` und `gema_work_number`. Ebenso 500 Zeichen hat eine Überschrift in einer Setlist (`text`).
- **Namen und Orte (200 Zeichen):** `name` von Gruppen, Instrumenten, Setlisten und Kontingent-Profilen, `synonym` eines Instruments, `location` einer Setlist, auch beim Kopieren. Der Kurzname `slug` einer neuen Gruppe hat höchstens 100 Zeichen.
- **Listen in Noten und Setlisten:** 1000 `entries` einer Setlist, 500 `lines` einer Besetzung, 100 `tags`, 1000 `parts` beim Bestätigen eines Imports, 5000 `decisions` im Abgleich mit forScore.
- **Listen im Ausschuss:** 100 `replaces_ids` eines Beschlusses, 50 `assignees` einer Aufgabe, 50 `topic_ids` auf einmal (wie auf der Seite), 200 Abschnitte in `item_ids` der Reihenfolge einer Sitzung, 1000 `member_ids` einer Mail, 4 `parts` beim Übernehmen des Projektstands.
- **Weitere Listen:** 100 `role_ids` eines Mitglieds, 100 `depends_on` einer Aufgabe oder eines Meilensteins, 100 `texts` einer Druckvorlage, 100 `kinds` des Kalender-Links, 10000 `entry_ids` beim Aussondern nach einer Inventur.
- **Zahlen:** Stimmen eines Beschlusses (`votes_yes`, `votes_no`, `votes_abstain`) und einer Wahl (`votes`) höchstens 1000000. Das `year` einer verliehenen Ehrung liegt wie das einer geplanten zwischen 1900 und 2200, oder es ist das Jahr von `awarded_on`.
- **Suche und Filter (200 Zeichen):** `q` von `GET /g/{slug}/scores`, `GET /g/{slug}/committee/decisions` (auch `.csv`) und `GET /admin/catalog`, `name` von `GET /g/{slug}/committee/tasks`, `part` von `GET /g/{slug}/folder/{setlist_id}` (auch `/download` und `/forscore`). `composer` und `genre` von `GET /g/{slug}/scores` und `title` von `GET /g/{slug}/pieces/suggest` haben bewusst keine Grenze, damit sie auch länger gespeicherte Werte finden.
- **Formulare (100000 Zeichen):** `mapping` beim Import von Notenbestand und Helfern, `plan` beim Import des Inventars.
- **Zu groß für die Datenbank:** Will eine schreibende Anfrage einen Wert speichern, der trotzdem nicht in seine Spalte passt, ist sie jetzt `422` statt `500`, ohne Feld in `detail.errors`.

**Brechende Änderung (24.12.2026, #1071):** Fehlt `keep_chronicle` in `PUT /g/{slug}/register/privacy`, gilt jetzt `true`, bisher `false`: Name, Nummer, Ehrungen und Zeiträume bleiben nach dem Löschen als Chronik, wie es für einen neuen Verein voreingestellt ist. Wer auch sie löschen will, sendet `false`.

**Brechende Änderung (24.12.2026, #1240):** `bank` in `GET` und `PATCH /g/{slug}/register/me` ist jetzt ein Objekt ([OwnBankOut](modelle.md#ownbankout)) oder `null`, bisher war es eine Liste von Texten, die immer leer blieb. Es enthält die eigenen Bankdaten mit verkürzter IBAN. Auf dem Blatt einer minderjährigen Person ist es immer `null`, für sie selbst und unter `…/register/me/people/{person_id}`.

**Brechende Änderung (24.12.2026, #1275):** Letzte Angleichung vor dem Einfrieren von v1. Ein alter Name eines Filters gibt keinen Fehler, der Server übergeht ihn und liefert die Liste ohne diesen Filter. Clients stellen deshalb alle genannten Namen um:

- **Dezimalzahlen als Text:** Auch Anteile, Millimeter und Jahre sind jetzt Text (`"0.9"`, `"70.0"`, `"3.4"`), bisher waren sie eine JSON-Zahl: `suggestion_confidence` und `confidence` in der Prüfung eines Imports, `label_width_mm` und `label_height_mm` der Etikettenformate, `total_years` der aktiven Zeit, `years_exact` der fälligen Ehrungen und jeder Wert in `values` eines Diagramms der Übersichten, auch eine Anzahl (`"12"`).
- **Felder einer Antwort sind immer da:** Das Schema nennt sie jetzt als Pflicht, ohne Angabe ist der Wert `null`. Nur Modelle, die eine App auch sendet (etwa die Teile einer Projektvorlage), behalten im Schema ihre Vorgaben, kommen aber genauso vollständig an. Die Antworten selbst ändern sich nicht, nur daraus erzeugter Code.
- **Filter mit einer Id enden auf `_id`:** `GET /g/{slug}/register/people` und `…/register/lists/{list_kind}`: `status` → `status_id`, `area` → `area_id`, `function` → `function_id`, `instrument` → `instrument_id`, bei `people` auch `field` → `field_id`. `GET /g/{slug}/committee/decisions` (auch `.csv`): `rubric` → `rubric_id`, `meeting` → `meeting_id`. `…/committee/topics`: `rubric` → `rubric_id`. `…/committee/tasks`: `person` → `membership_id`, `meeting` → `meeting_id`. `…/versions/{version_id}/diff` (auch `.pdf`) einer Ordnung: `to` → `to_version_id`, der alte Name ist hier `422`. `…/organisation/projects/{project_id}/feedback`: `author` → `author_id`.
- **Zeiträume heißen `starts_on` und `ends_on`:** `from`/`to` bei `GET /g/{slug}/committee/appointments`, `…/committee/birthdays` und `…/committee/birthdays/register`, `first`/`last` bei `…/register/lists/{list_kind}`.
- **Reihenfolge heißt `position`:** `sort_order` von [InstrumentOut](modelle.md#instrumentout) und `sort` einer Ordnung ([CommitteeBylawOut](modelle.md#committeebylawout), auch beim Anlegen und Ändern).
- **Vier Listen kommen seitenweise**, mit `items`, `total`, `page` und `per_page` (siehe [Konventionen](README.md#konventionen)): `GET /g/{slug}/organisation/helpers/{helper_id}/requests`, `…/organisation/projects/{project_id}/drinks/sources` (bisher höchstens 50 Projekte), `…/committee/birthdays` und `…/committee/assemblies`.

**Brechende Änderung (25.12.2026, #1285):** Dreizehn Namen, die von den [Konventionen](README.md#konventionen) abwichen, folgen ihnen jetzt. Im Body einer Anfrage ist der alte Name `422`, `detail.errors` nennt ihn, und es ändert sich nichts. In einer Antwort fehlt der alte Name.

- **Zeiträume heißen `starts_on` und `ends_on`:** `first`/`last` von [RegisterListOut](modelle.md#registerlistout), `active_from`/`active_to` eines Platzes im Ausschuss ([SeatOut](modelle.md#seatout), [SeatInput](modelle.md#seatinput), [SeatPatch](modelle.md#seatpatch)), `period_start`/`period_end` einer Zuwendungsbestätigung ([DonationReceiptOut](modelle.md#donationreceiptout)), `first_day`/`last_day` des Zeitplans ([TimelineOut](modelle.md#timelineout)), `due_from`/`due_to` eines Beitragslaufs ([FeeRunOut](modelle.md#feerunout), [FeeRunIn](modelle.md#feerunin), [FeeRunPatch](modelle.md#feerunpatch)) und `period_from`/`period_to` einer Forderung und eines Postens der Vorschau ([FeeChargeOut](modelle.md#feechargeout), [FeeItemOut](modelle.md#feeitemout)). Der Tabellenexport und das Änderungsprotokoll behalten ihre Namen.
- **Reihenfolge heißt `position`:** `order` eines Bereichs der Übersicht ([OverviewAreaOut](modelle.md#overviewareaout)).
- **Felder mit Ids enden auf `_id` oder `_ids`:** `duplicate_of` → `duplicate_of_id` beim Hochladen eines Belegs ([UploadedDocumentOut](modelle.md#uploadeddocumentout)), `replaces` → `replaces_ids` beim Anlegen und Ändern eines Beschlusses. Die Antwort nennt unter `replaces` weiter die Beschlüsse selbst. Beim Sortieren einer Sitzung ([CommitteeMeetingOrderInput](modelle.md#committeemeetingorderinput)) `sections` → `section_ids` und `items` → `item_ids`.
- **Filter mit mehreren Ids enden auf `_ids`:** `pledge_id` → `pledge_ids` bei den Zetteln zur Mitbringliste und `source_id` → `source_ids` beim Stand in der Buchhaltung. Einen alten Query-Parameter übergeht der Server wie jeden unbekannten: Ohne `source_ids` kommt `422`, ohne `pledge_ids` druckt er die Zettel aller festen Zusagen der Auswahl und gibt ihnen Nummern.
- **Suchbegriff heißt `q`** wie in den Listen: `query` von [LabelInput](modelle.md#labelinput) und [ItemLabelInput](modelle.md#itemlabelinput), in der Antwort `query` von [CommitteeSearchOut](modelle.md#committeesearchout).

Übersicht:

| Methode und Pfad | Rolle | Modul |
|---|---|---|
| `GET /server` | ohne Anmeldung | Kern |
| `GET /demo/users` | ohne Anmeldung, nur Demo | Kern |
| `POST /demo/token` | ohne Anmeldung, nur Demo | Kern |
| `GET /ping` | angemeldet | Kern |
| `GET /links/{code}` | Mitglied mit Recht der Art | Modul der Art |
| `GET /links/{code}/qr` | Mitglied mit Recht der Art | Modul der Art |
| `GET /labels/layouts` | angemeldet | Kern |
| `GET /me` | angemeldet | Kern |
| `PATCH /me` | angemeldet | Kern |
| `GET /me/avatar` | angemeldet | Kern |
| `PUT /me/avatar` | angemeldet | Kern |
| `DELETE /me/avatar` | angemeldet | Kern |
| `PUT /me/onboarding` | angemeldet | Kern |
| `GET /me/calendar` | angemeldet | Kern |
| `POST /me/calendar` | angemeldet | Kern |
| `PUT /me/calendar/kinds` | angemeldet | Kern |
| `DELETE /me/calendar` | angemeldet | Kern |
| `GET /g/{slug}/ping` | Mitglied | Kern |
| `PUT /g/{slug}/profile/start-group` | Mitglied | Kern |
| `GET /g/{slug}/profile/instruments` | Mitglied | Kern |
| `POST /g/{slug}/profile/instruments` | Mitglied | Kern |
| `GET /g/{slug}/profile/instruments/options` | Mitglied | Kern |
| `DELETE /g/{slug}/profile/instruments/{member_instrument_id}` | Mitglied | Kern |
| `PUT /g/{slug}/profile/columns` | Mitglied | noten |
| `GET /g/{slug}/overview` | Mitglied | Kern |
| `GET /g/{slug}/mine/tasks` | Mitglied (404, wenn kein Modul Aufgaben gibt) | Kern |
| `PUT /g/{slug}/overview/preferences` | Mitglied | Kern |
| `DELETE /g/{slug}/overview/preferences` | Mitglied | Kern |
| `GET /g/{slug}/mine/blocks` | Mitglied | Kern |
| `PUT /g/{slug}/mine/blocks/preferences` | Mitglied | Kern |
| `DELETE /g/{slug}/mine/blocks/preferences` | Mitglied | Kern |
| `GET /accounts` | Konto-Besitzer | Kern |
| `GET /accounts/{account_id}/exports` | Konto-Besitzer | Kern |
| `POST /accounts/{account_id}/exports` | Konto-Besitzer | Kern |
| `GET /accounts/{account_id}/exports/{export_id}/download` | Konto-Besitzer | Kern |
| `PUT /accounts/{account_id}/modules/{key}/group` | Konto-Besitzer oder App-Admin | Kern |
| `GET /accounts/{account_id}/books` | Konto-Besitzer oder App-Admin | `buchhaltung` |
| `POST /accounts/{account_id}/books` | Konto-Besitzer oder App-Admin | `buchhaltung` |
| `PATCH /accounts/{account_id}/books/{books_id}` | Konto-Besitzer oder App-Admin | `buchhaltung` |
| `DELETE /accounts/{account_id}/books/{books_id}` | Konto-Besitzer oder App-Admin | `buchhaltung` |
| `POST /accounts/{account_id}/books/{books_id}/groups` | Konto-Besitzer oder App-Admin | `buchhaltung` |
| `GET /g/{slug}/export` | Mitglied mit Einrichtungs- und Leserecht eines Teils | Kern |
| `GET /g/{slug}/export/{module}` | Mitglied mit Einrichtungs- und Leserecht des Teils | Teil `{module}` |
| `POST /g/{slug}/export/{module}` | Mitglied mit Einrichtungs- und Leserecht des Teils | Teil `{module}` |
| `GET /g/{slug}/export/{module}/{module_export_id}/download` | Mitglied mit Einrichtungs- und Leserecht des Teils | Teil `{module}` |
| `PUT /g/{slug}/modules/order` | Gruppenverwalter | Kern |
| `DELETE /g/{slug}/modules/order` | Gruppenverwalter | Kern |
| `GET /g/{slug}/settings` | Gruppenverwalter | Kern |
| `PUT /g/{slug}/settings` | Gruppenverwalter | Kern |
| `PUT /g/{slug}/settings/slug` | Gruppenverwalter | Kern |
| `PUT /g/{slug}/settings/modules` | Gruppenverwalter | Kern |
| `PUT /g/{slug}/settings/logo` | Gruppenverwalter | Kern |
| `DELETE /g/{slug}/settings/logo` | Gruppenverwalter | Kern |
| `PUT /g/{slug}/settings/heading-font` | Gruppenverwalter | Kern |
| `DELETE /g/{slug}/settings/heading-font` | Gruppenverwalter | Kern |
| `GET /g/{slug}/usage` | Gruppenverwalter | Kern |
| `GET /g/{slug}/stats` | Gruppenverwalter oder Mitglied mit Schreibrecht in einem Modul | Kern |
| `GET /accounts/{account_id}/stats` | Konto-Besitzer | Kern |
| `GET /g/{slug}/instruments` | Mitglied mit Schreibrecht im Notenarchiv oder im Inventar | Kern |
| `POST /g/{slug}/instruments` | Mitglied mit Schreibrecht im Notenarchiv | Kern |
| `PUT /g/{slug}/instruments/order` | Mitglied mit Schreibrecht im Notenarchiv | Kern |
| `POST /g/{slug}/instruments/{instrument_id}/move` | Mitglied mit Schreibrecht im Notenarchiv | Kern |
| `PATCH /g/{slug}/instruments/{instrument_id}` | Mitglied mit Schreibrecht im Notenarchiv | Kern |
| `POST /g/{slug}/instruments/{instrument_id}/synonyms` | Mitglied mit Schreibrecht im Notenarchiv | Kern |
| `DELETE /g/{slug}/instruments/{instrument_id}/synonyms/{synonym_id}` | Mitglied mit Schreibrecht im Notenarchiv | Kern |
| `GET /admin/instruments` | App-Admin | Kern |
| `POST /admin/instruments` | App-Admin | Kern |
| `PUT /admin/instruments/order` | App-Admin | Kern |
| `POST /admin/instruments/{instrument_id}/move` | App-Admin | Kern |
| `PATCH /admin/instruments/{instrument_id}` | App-Admin | Kern |
| `DELETE /admin/instruments/{instrument_id}` | App-Admin | Kern |
| `POST /admin/instruments/{instrument_id}/synonyms` | App-Admin | Kern |
| `DELETE /admin/instruments/{instrument_id}/synonyms/{synonym_id}` | App-Admin | Kern |
| `GET /admin/accounts` | App-Admin | Kern |
| `GET /admin/accounts/{account_id}` | App-Admin | Kern |
| `GET /admin/groups` | App-Admin | Kern |
| `GET /admin/stats` | App-Admin | Kern |
| `GET /admin/general` | App-Admin | Kern |
| `POST /admin/accounts` | App-Admin | Kern |
| `POST /admin/accounts/import` | App-Admin | Kern |
| `PATCH /admin/accounts/{account_id}` | App-Admin | Kern |
| `POST /admin/accounts/{account_id}/groups` | App-Admin | Kern |
| `POST /admin/accounts/{account_id}/owners` | App-Admin | Kern |
| `DELETE /admin/accounts/{account_id}/owners/{user_id}` | App-Admin | Kern |
| `PUT /admin/accounts/{account_id}/quota` | App-Admin | Kern |
| `POST /admin/groups` | App-Admin | Kern |
| `GET /admin/quota-profiles` | App-Admin | Kern |
| `POST /admin/quota-profiles` | App-Admin | Kern |
| `PUT /admin/quota-profiles/{profile_id}` | App-Admin | Kern |
| `DELETE /admin/quota-profiles/{profile_id}` | App-Admin | Kern |
| `GET /admin/catalog` | App-Admin | Kern |
| `POST /admin/catalog` | App-Admin | Kern |
| `PUT /admin/catalog/{piece_id}` | App-Admin | Kern |
| `DELETE /admin/catalog/{piece_id}` | App-Admin | Kern |
| `GET /g/{slug}/loans` | Mitglied mit Ausleihrecht | Kern |
| `POST /g/{slug}/loans` | Mitglied mit Ausleihrecht | Kern |
| `POST /g/{slug}/loans/batch` | Mitglied mit Ausleihrecht der Art | Kern |
| `GET /g/{slug}/loans/people` | Mitglied mit Ausleihrecht | Kern |
| `GET /g/{slug}/loans/people/members/{membership_id}` | Mitglied mit Ausleihrecht | Kern |
| `GET /g/{slug}/loans/people/members/{membership_id}/statement` | Mitglied mit Ausleihrecht | Kern |
| `GET /g/{slug}/loans/people/loans/{loan_id}` | Mitglied mit Ausleihrecht der Art | Kern |
| `GET /g/{slug}/loans/people/loans/{loan_id}/statement` | Mitglied mit Ausleihrecht der Art | Kern |
| `GET /g/{slug}/loans/{loan_id}` | Mitglied mit Ausleihrecht | Kern |
| `POST /g/{slug}/loans/{loan_id}/extend` | Mitglied mit Ausleihrecht | Kern |
| `POST /g/{slug}/loans/{loan_id}/return` | Mitglied mit Ausleihrecht | Kern |
| `POST /g/{slug}/loans/{loan_id}/write-off` | Mitglied mit Ausleihrecht und dem Recht, das Objekt zu ändern | Kern |
| `GET /g/{slug}/loans/{loan_id}/handover` | Mitglied mit Ausleihrecht der Art | Kern |
| `POST /g/{slug}/loans/{loan_id}/handover` | Mitglied mit Ausleihrecht der Art | Kern |
| `GET /g/{slug}/loans/{loan_id}/slip` | Mitglied mit Ausleihrecht der Art | Kern |
| `GET /g/{slug}/loans/{loan_id}/receipt` | Mitglied mit Ausleihrecht der Art | Kern |
| `GET /g/{slug}/loan-terms` | Mitglied | Kern |
| `PUT /g/{slug}/loan-terms/{scope}` | Mitglied mit Schreibrecht des Bereichs | Kern |
| `GET /g/{slug}/shops` | Mitglied | Kern |
| `PUT /g/{slug}/shops` | Mitglied mit Schreibrecht eines Moduls mit Kaufdaten | Kern |
| `GET /g/{slug}/addresses` | Mitglied mit `ausschuss.lesen` oder `buchhaltung.buchen` | Kern |
| `POST /g/{slug}/addresses` | Mitglied mit `ausschuss.lesen` und `ausschuss.schreiben` oder `buchhaltung.buchen` | Kern |
| `PATCH /g/{slug}/addresses/{address_id}` | Mitglied mit `ausschuss.lesen` und `ausschuss.schreiben` oder `buchhaltung.buchen` | Kern |
| `DELETE /g/{slug}/addresses/{address_id}` | Mitglied mit `ausschuss.lesen` und `ausschuss.schreiben` oder `buchhaltung.buchen` | Kern |
| `GET /g/{slug}/slip-settings` | Mitglied | Kern |
| `PUT /g/{slug}/slip-settings` | Gruppenverwalter oder Mitglied mit Schreibrecht eines Leihmoduls | Kern |
| `GET /g/{slug}/accounting-status` | Mitglied mit `noten.schreiben`, `inventar.schreiben` oder `organisation.kasse` | noten, inventar, organisation |
| `GET /g/{slug}/permissions` | Besitzer | Kern |
| `GET /g/{slug}/roles` | Besitzer | Kern |
| `POST /g/{slug}/roles` | Besitzer | Kern |
| `PUT /g/{slug}/roles/{role_id}` | Besitzer | Kern |
| `DELETE /g/{slug}/roles/{role_id}` | Besitzer | Kern |
| `GET /g/{slug}/roles/log` | Besitzer | Kern |
| `GET /g/{slug}/change-log` | Mitglied mit `gruppe.protokoll` | Kern |
| `GET /g/{slug}/change-log.csv` | Mitglied mit `gruppe.protokoll` | Kern |
| `GET /g/{slug}/change-log/filters` | Mitglied mit `gruppe.protokoll` | Kern |
| `GET /g/{slug}/members` | Besitzer | Kern |
| `PUT /g/{slug}/members/{membership_id}/roles` | Besitzer | Kern |
| `GET /g/{slug}/members/candidates` | Gruppenverwalter | Kern |
| `POST /g/{slug}/members` | Gruppenverwalter (Rollen nur Besitzer) | Kern |
| `DELETE /g/{slug}/members/{membership_id}` | Gruppenverwalter | Kern |
| `PUT /g/{slug}/roles/{role_id}/members/{membership_id}` | Besitzer | Kern |
| `DELETE /g/{slug}/roles/{role_id}/members/{membership_id}` | Besitzer | Kern |
| `POST /g/{slug}/leave` | Mitglied | Kern |
| `GET /g/{slug}/music/overview` | Mitglied mit `noten.lesen` | noten |
| `GET /g/{slug}/scores` | Mitglied | noten |
| `POST /g/{slug}/scores` | Notenwart | noten |
| `POST /g/{slug}/scores/labels` | Notenwart | noten |
| `GET /g/{slug}/scores/{score_set_id}` | Mitglied | noten |
| `PUT /g/{slug}/scores/{score_set_id}` | Notenwart | noten |
| `DELETE /g/{slug}/scores/{score_set_id}` | Notenwart | noten |
| `GET /g/{slug}/scores/{score_set_id}/events` | Notenwart | noten |
| `POST /g/{slug}/scores/{score_set_id}/events` | Notenwart | noten |
| `PUT /g/{slug}/scores/{score_set_id}/receipt` | Notenwart | noten |
| `GET /g/{slug}/scores/{score_set_id}/receipt` | Notenwart | noten |
| `DELETE /g/{slug}/scores/{score_set_id}/receipt` | Notenwart | noten |
| `POST /g/{slug}/scores/{score_set_id}/files` | Notenwart | noten |
| `GET /g/{slug}/scores/{score_set_id}/files/{file_id}` | Mitglied | noten |
| `PATCH /g/{slug}/scores/{score_set_id}/files/{file_id}` | Notenwart | noten |
| `DELETE /g/{slug}/scores/{score_set_id}/files/{file_id}` | Notenwart | noten |
| `PUT /g/{slug}/scores/{score_set_id}/lineup` | Notenwart | noten |
| `POST /g/{slug}/scores/{score_set_id}/lineup/from-files` | Notenwart | noten |
| `POST /g/{slug}/scores/{score_set_id}/comments` | Mitglied | noten |
| `DELETE /g/{slug}/scores/{score_set_id}/comments/{comment_id}` | Autor oder Notenwart | noten |
| `GET /g/{slug}/pieces/suggest` | Notenwart | noten |
| `GET /g/{slug}/suggest/{field}` | Mitglied mit Berechtigung des Feldes | Modul des Feldes |
| `GET /g/{slug}/setlist-types` | Mitglied | noten |
| `POST /g/{slug}/setlist-types` | Notenwart | noten |
| `PUT /g/{slug}/setlist-types/{type_id}` | Notenwart | noten |
| `DELETE /g/{slug}/setlist-types/{type_id}` | Notenwart | noten |
| `GET /g/{slug}/setlist-templates` | Notenwart | noten |
| `PUT /g/{slug}/setlist-templates/{setlist_template_id}` | Notenwart | noten |
| `DELETE /g/{slug}/setlist-templates/{setlist_template_id}` | Notenwart | noten |
| `POST /g/{slug}/setlists/{setlist_id}/template` | Notenwart | noten |
| `POST /g/{slug}/setlists/{setlist_id}/copy` | Notenwart | noten |
| `GET /g/{slug}/setlists` | Mitglied | noten |
| `POST /g/{slug}/setlists` | Notenwart | noten |
| `GET /g/{slug}/setlists/{setlist_id}` | Mitglied | noten |
| `PUT /g/{slug}/setlists/{setlist_id}` | Notenwart | noten |
| `PUT /g/{slug}/setlists/{setlist_id}/recordings` | Notenwart | noten |
| `DELETE /g/{slug}/setlists/{setlist_id}` | Notenwart | noten |
| `GET /g/{slug}/setlists/{setlist_id}/share` | Notenwart | noten |
| `PUT /g/{slug}/setlists/{setlist_id}/share` | Notenwart | noten |
| `DELETE /g/{slug}/setlists/{setlist_id}/share` | Notenwart | noten |
| `POST /g/{slug}/setlists/{setlist_id}/played` | Notenwart | noten |
| `POST /g/{slug}/setlists/{setlist_id}/reopen` | Notenwart | noten |
| `GET /g/{slug}/setlists/{setlist_id}/events` | Mitglied | noten |
| `POST /g/{slug}/setlists/{setlist_id}/events` | Notenwart | noten |
| `GET /g/{slug}/setlists/{setlist_id}/gema.csv` | Notenwart | noten |
| `GET /g/{slug}/setlists/{setlist_id}/toc` | Mitglied | noten |
| `PUT /g/{slug}/folder/recordings` | Mitglied | noten |
| `GET /g/{slug}/folder/{setlist_id}` | Mitglied | noten |
| `GET /g/{slug}/folder/{setlist_id}/parts` | `noten.schreiben` | noten |
| `GET /g/{slug}/folder/{setlist_id}/download` | Mitglied | noten |
| `GET /g/{slug}/folder/{setlist_id}/forscore` | Mitglied | noten |
| `GET /g/{slug}/folder/{setlist_id}/exports/{export_id}` | Mitglied (Auftraggeber) | noten |
| `GET /g/{slug}/folder/{setlist_id}/exports/{export_id}/file` | Mitglied (Auftraggeber) | noten |
| `GET /g/{slug}/part-requests` | Notenwart | noten |
| `POST /g/{slug}/part-requests` | Notenwart | noten |
| `POST /g/{slug}/part-requests/status` | Notenwart | noten |
| `GET /g/{slug}/part-requests/print.pdf` | Notenwart | noten |
| `DELETE /g/{slug}/part-requests/{request_id}` | Notenwart | noten |
| `GET /g/{slug}/part-requests/mine` | Mitglied | noten |
| `POST /g/{slug}/part-requests/mine` | Mitglied | noten |
| `DELETE /g/{slug}/part-requests/mine/{request_id}` | Mitglied | noten |
| `POST /g/{slug}/stock-import` | Notenwart | noten |
| `POST /g/{slug}/forscore-sync/read` | Notenwart | noten |
| `POST /g/{slug}/forscore-sync` | Notenwart | noten |
| `GET /g/{slug}/sync` | Mitglied | noten |
| `GET /g/{slug}/imports` | Notenwart | import |
| `POST /g/{slug}/imports` | Notenwart | import |
| `GET /g/{slug}/imports/{job_id}` | Notenwart | import |
| `DELETE /g/{slug}/imports/{job_id}` | Notenwart | import |
| `GET /g/{slug}/imports/{job_id}/review` | Notenwart | import |
| `GET /g/{slug}/imports/{job_id}/pages/{page}/preview.png` | Notenwart | import |
| `POST /g/{slug}/imports/{job_id}/confirm` | Notenwart | import |
| `GET /g/{slug}/inventory/overview` | Mitglied mit `inventar.lesen` | inventar |
| `GET /g/{slug}/inventory/items` | Mitglied mit `inventar.lesen` | inventar |
| `GET /g/{slug}/inventory/items/by-number/{inventory_number}` | Mitglied mit `inventar.lesen` | inventar |
| `GET /g/{slug}/inventory/export` | Mitglied mit `inventar.lesen` | inventar |
| `GET /g/{slug}/inventory/sizes` | Mitglied mit `inventar.lesen` | inventar |
| `GET /g/{slug}/inventory/items/{item_id}` | Mitglied mit `inventar.lesen` | inventar |
| `POST /g/{slug}/inventory/items` | Mitglied mit `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/labels` | Mitglied mit `inventar.schreiben` | inventar |
| `PATCH /g/{slug}/inventory/items/{item_id}` | Mitglied mit `inventar.schreiben` | inventar |
| `GET /g/{slug}/inventory/items/{item_id}/part-candidates` | Mitglied mit `inventar.lesen` | inventar |
| `POST /g/{slug}/inventory/items/{item_id}/parts` | Mitglied mit `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/items/{item_id}/retire` | Mitglied mit `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/items/{item_id}/restore` | Mitglied mit `inventar.schreiben` | inventar |
| `DELETE /g/{slug}/inventory/items/{item_id}` | Mitglied mit `inventar.schreiben` | inventar |
| `GET /g/{slug}/inventory/items/{item_id}/attachments` | Mitglied mit `inventar.lesen` (Dokumente nur mit `inventar.schreiben`) | inventar |
| `POST /g/{slug}/inventory/items/{item_id}/attachments` | Mitglied mit `inventar.schreiben` | inventar |
| `PATCH /g/{slug}/inventory/items/{item_id}/attachments/{attachment_id}` | Mitglied mit `inventar.schreiben` | inventar |
| `DELETE /g/{slug}/inventory/items/{item_id}/attachments/{attachment_id}` | Mitglied mit `inventar.schreiben` | inventar |
| `GET /g/{slug}/inventory/items/{item_id}/attachments/{attachment_id}/file` | Mitglied mit `inventar.lesen` (Dokumente nur mit `inventar.schreiben`) | inventar |
| `GET /g/{slug}/inventory/items/{item_id}/attachments/{attachment_id}/preview` | Mitglied mit `inventar.lesen` (Dokumente nur mit `inventar.schreiben`) | inventar |
| `GET /g/{slug}/inventory/loans` | Mitglied mit `inventar.ausgeben` | inventar |
| `POST /g/{slug}/inventory/items/{item_id}/loans` | Mitglied mit `inventar.ausgeben` | inventar |
| `GET /g/{slug}/inventory/items/{item_id}/reservations` | Mitglied mit `inventar.lesen` | inventar |
| `DELETE /g/{slug}/inventory/items/{item_id}/reservations/{reservation_id}` | Mitglied mit `inventar.schreiben` oder `organisation.schreiben` | inventar |
| `POST /g/{slug}/inventory/loans/batch` | Mitglied mit `inventar.ausgeben` | inventar |
| `POST /g/{slug}/inventory/loans/{item_loan_id}/return` | Mitglied mit `inventar.ausgeben` | inventar |
| `POST /g/{slug}/inventory/loans/{item_loan_id}/write-off` | Mitglied mit `inventar.ausgeben` und `inventar.schreiben` am Gegenstand | inventar |
| `POST /g/{slug}/inventory/loans/{item_loan_id}/extend` | Mitglied mit `inventar.ausgeben` | inventar |
| `GET /g/{slug}/inventory/mine` | Mitglied mit `inventar.eigene` (ohne `inventar.lesen`) | inventar |
| `GET /g/{slug}/inventory/mine/statement` | Mitglied mit `inventar.eigene` (ohne `inventar.lesen`) | inventar |
| `POST /g/{slug}/inventory/mine/confirm` | Mitglied mit `inventar.eigene` (ohne `inventar.lesen`) | inventar |
| `POST /g/{slug}/inventory/mine/{item_id}/reports` | Mitglied mit `inventar.eigene` (ohne `inventar.lesen`) | inventar |
| `GET /g/{slug}/inventory/sync` | Mitglied mit `inventar.lesen` | inventar |
| `GET /g/{slug}/inventory/categories` | Mitglied mit `inventar.lesen` | inventar |
| `POST /g/{slug}/inventory/categories` | Mitglied mit `inventar.schreiben` | inventar |
| `PATCH /g/{slug}/inventory/categories/{category_id}` | Mitglied mit `inventar.schreiben` | inventar |
| `DELETE /g/{slug}/inventory/categories/{category_id}` | Mitglied mit `inventar.schreiben` | inventar |
| `GET /g/{slug}/inventory/value-lists` | Mitglied mit `inventar.lesen` | inventar |
| `PUT /g/{slug}/inventory/value-lists/{kind}` | Mitglied mit `inventar.schreiben` | inventar |
| `GET /g/{slug}/inventory/shares` | Mitglied mit `inventar.freigeben` | inventar |
| `PUT /g/{slug}/inventory/shares` | Mitglied mit `inventar.freigeben` | inventar |
| `DELETE /g/{slug}/inventory/shares/{share_id}` | Mitglied mit `inventar.freigeben` | inventar |
| `GET /g/{slug}/inventory/maintenance` | Mitglied mit `inventar.schreiben` | inventar |
| `GET /g/{slug}/inventory/items/{item_id}/maintenance` | Mitglied mit `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/items/{item_id}/maintenance` | Mitglied mit `inventar.schreiben` | inventar |
| `PATCH /g/{slug}/inventory/maintenance/{maintenance_id}` | Mitglied mit `inventar.schreiben` | inventar |
| `DELETE /g/{slug}/inventory/maintenance/{maintenance_id}` | Mitglied mit `inventar.schreiben` | inventar |
| `GET /g/{slug}/inventory/items/{item_id}/events` | Mitglied mit `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/items/{item_id}/events` | Mitglied mit `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/import/analyze` | Mitglied mit `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/import/apply` | Mitglied mit `inventar.schreiben` | inventar |
| `GET /g/{slug}/organisation/members` | Mitglied mit `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/overview` | Mitglied mit `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/projects` | Mitglied mit `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects` | Mitglied mit `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}` | Mitglied mit `organisation.lesen` | organisation |
| `PATCH /g/{slug}/organisation/projects/{project_id}` | Mitglied mit `organisation.schreiben` | organisation |
| `DELETE /g/{slug}/organisation/projects/{project_id}` | Mitglied mit `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/events` | Mitglied mit `organisation.schreiben` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/events` | Mitglied mit `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/committee` | Mitglied mit `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/cost-center` | Mitglied mit `organisation.lesen` | organisation |
| `PUT /g/{slug}/organisation/projects/{project_id}/cost-center` | Mitglied mit `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/budget` | Mitglied mit `organisation.lesen` und `buchhaltung.budget` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/packages` | Mitglied mit `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/packages` | Mitglied mit `organisation.schreiben` | organisation |
| `PATCH /g/{slug}/organisation/packages/{package_id}` | Mitglied mit `organisation.schreiben` | organisation |
| `DELETE /g/{slug}/organisation/packages/{package_id}` | Mitglied mit `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/tasks` | Mitglied mit `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/tasks` | Mitglied mit `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/tasks` | Mitglied mit `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/tasks/{task_id}` | Mitglied mit `organisation.lesen` | organisation |
| `PATCH /g/{slug}/organisation/tasks/{task_id}` | Mitglied mit `organisation.schreiben` | organisation |
| `DELETE /g/{slug}/organisation/tasks/{task_id}` | Mitglied mit `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/tasks/{task_id}/events` | Mitglied mit `organisation.schreiben` | organisation |
| `POST /g/{slug}/organisation/tasks/{task_id}/events` | Mitglied mit `organisation.schreiben` | organisation |
| `POST /g/{slug}/organisation/tasks/{task_id}/done` | Mitglied mit `organisation.schreiben` | organisation |
| `POST /g/{slug}/organisation/tasks/{task_id}/notes` | Mitglied mit `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/milestones` | Mitglied mit `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/milestones` | Mitglied mit `organisation.schreiben` | organisation |
| `PATCH /g/{slug}/organisation/milestones/{milestone_id}` | Mitglied mit `organisation.schreiben` | organisation |
| `DELETE /g/{slug}/organisation/milestones/{milestone_id}` | Mitglied mit `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/timeline` | Mitglied mit `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/checklists` | Mitglied mit `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/checklists` | Mitglied mit `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/checklists/{checklist_id}` | Mitglied mit `organisation.lesen` | organisation |
| `PATCH /g/{slug}/organisation/checklists/{checklist_id}` | Mitglied mit `organisation.schreiben` | organisation |
| `DELETE /g/{slug}/organisation/checklists/{checklist_id}` | Mitglied mit `organisation.schreiben` | organisation |
| `POST /g/{slug}/organisation/checklists/{checklist_id}/reset` | Mitglied mit `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/checklists/{checklist_id}/items` | Mitglied mit `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/checklists/{checklist_id}/items` | Mitglied mit `organisation.schreiben` | organisation |
| `PATCH /g/{slug}/organisation/checklist-items/{checklist_item_id}` | Mitglied mit `organisation.schreiben` | organisation |
| `DELETE /g/{slug}/organisation/checklist-items/{checklist_item_id}` | Mitglied mit `organisation.schreiben` | organisation |
| `POST /g/{slug}/organisation/checklist-items/{checklist_item_id}/check` | Mitglied mit `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/notes` | Mitglied mit `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/notes` | Mitglied mit `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/notes/{note_id}` | Mitglied mit `organisation.lesen` | organisation |
| `PATCH /g/{slug}/organisation/notes/{note_id}` | Mitglied mit `organisation.schreiben` | organisation |
| `DELETE /g/{slug}/organisation/notes/{note_id}` | Mitglied mit `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/review` | Mitglied mit `organisation.lesen` | organisation |
| `PUT /g/{slug}/organisation/projects/{project_id}/review` | Mitglied mit `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/documents` | Mitglied mit `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/documents` | Mitglied mit `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/documents/{document_id}` | Mitglied mit `organisation.lesen` | organisation |
| `PATCH /g/{slug}/organisation/documents/{document_id}` | Mitglied mit `organisation.schreiben` | organisation |
| `DELETE /g/{slug}/organisation/documents/{document_id}` | Mitglied mit `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/documents/{document_id}/file` | Mitglied mit `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/documents/{document_id}/preview` | Mitglied mit `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/contacts` | Mitglied mit `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/contacts` | Mitglied mit `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/contacts/{contact_id}` | Mitglied mit `organisation.lesen` | organisation |
| `PATCH /g/{slug}/organisation/contacts/{contact_id}` | Mitglied mit `organisation.helfer` | organisation |
| `DELETE /g/{slug}/organisation/contacts/{contact_id}` | Mitglied mit `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/contacts` | Mitglied mit `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/contacts` | Mitglied mit `organisation.schreiben` | organisation |
| `PATCH /g/{slug}/organisation/contact-links/{contact_link_id}` | Mitglied mit `organisation.schreiben` | organisation |
| `DELETE /g/{slug}/organisation/contact-links/{contact_link_id}` | Mitglied mit `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/helpers` | Mitglied mit `organisation.helfer` | organisation |
| `POST /g/{slug}/organisation/helpers` | Mitglied mit `organisation.helfer` | organisation |
| `POST /g/{slug}/organisation/helpers/from-members` | Mitglied mit `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/helpers/register-candidates` | Mitglied mit `organisation.helfer` und `mitglieder.lesen` | organisation (und mitglieder) |
| `POST /g/{slug}/organisation/helpers/from-register` | Mitglied mit `organisation.helfer` und `mitglieder.lesen` | organisation (und mitglieder) |
| `POST /g/{slug}/organisation/helpers/import` | Mitglied mit `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/helpers/settings` | Mitglied mit `organisation.helfer` | organisation |
| `PATCH /g/{slug}/organisation/helpers/settings` | Mitglied mit `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/helpers/{helper_id}` | Mitglied mit `organisation.helfer` | organisation |
| `PATCH /g/{slug}/organisation/helpers/{helper_id}` | Mitglied mit `organisation.helfer` | organisation |
| `DELETE /g/{slug}/organisation/helpers/{helper_id}` | Mitglied mit `organisation.helfer` | organisation |
| `PUT /g/{slug}/organisation/helpers/{helper_id}/register-person` | Mitglied mit `organisation.helfer` | organisation (und mitglieder) |
| `GET /g/{slug}/organisation/helpers/{helper_id}/requests` | Mitglied mit `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/requests` | Mitglied mit `organisation.helfer` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/requests` | Mitglied mit `organisation.helfer` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/requests/previous` | Mitglied mit `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/requests/export` | Mitglied mit `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/helper-requests/{helper_request_id}` | Mitglied mit `organisation.helfer` | organisation |
| `PATCH /g/{slug}/organisation/helper-requests/{helper_request_id}` | Mitglied mit `organisation.helfer` | organisation |
| `DELETE /g/{slug}/organisation/helper-requests/{helper_request_id}` | Mitglied mit `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/helper-requests/{helper_request_id}/events` | Mitglied mit `organisation.helfer` | organisation |
| `POST /g/{slug}/organisation/helper-requests/{helper_request_id}/events` | Mitglied mit `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/shift-plan` | Mitglied mit `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/shift-plan.pdf` | Mitglied mit `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/shift-plan/people` | Mitglied mit `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/shift-plan/elsewhere` | Mitglied mit `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/shifts/{shift_id}` | Mitglied mit `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/shift-days` | Mitglied mit `organisation.schichten` | organisation |
| `PATCH /g/{slug}/organisation/shift-days/{shift_day_id}` | Mitglied mit `organisation.schichten` | organisation |
| `DELETE /g/{slug}/organisation/shift-days/{shift_day_id}` | Mitglied mit `organisation.schichten` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/shift-areas` | Mitglied mit `organisation.schichten` | organisation |
| `PATCH /g/{slug}/organisation/shift-areas/{shift_area_id}` | Mitglied mit `organisation.schichten` | organisation |
| `DELETE /g/{slug}/organisation/shift-areas/{shift_area_id}` | Mitglied mit `organisation.schichten` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/info-sheet` | Mitglied mit `organisation.schichten` | organisation |
| `PUT /g/{slug}/organisation/projects/{project_id}/info-sheet` | Mitglied mit `organisation.schichten` | organisation |
| `DELETE /g/{slug}/organisation/projects/{project_id}/info-sheet` | Mitglied mit `organisation.schichten` | organisation |
| `GET /g/{slug}/organisation/print-templates` | Mitglied mit `organisation.schichten` | organisation |
| `PUT /g/{slug}/organisation/print-templates/{print_kind}` | Mitglied mit `organisation.schichten` | organisation |
| `DELETE /g/{slug}/organisation/print-templates/{print_kind}` | Mitglied mit `organisation.schichten` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/info-sheets.pdf` | Mitglied mit `organisation.schichten` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/shift-plan/shifts` | Mitglied mit `organisation.schichten` | organisation |
| `PATCH /g/{slug}/organisation/shifts/{shift_id}` | Mitglied mit `organisation.schichten` | organisation |
| `DELETE /g/{slug}/organisation/shifts/{shift_id}` | Mitglied mit `organisation.schichten` | organisation |
| `POST /g/{slug}/organisation/shifts/{shift_id}/assignments` | Mitglied mit `organisation.schichten` | organisation |
| `PATCH /g/{slug}/organisation/shift-assignments/{shift_assignment_id}` | Mitglied mit `organisation.schichten` | organisation |
| `DELETE /g/{slug}/organisation/shift-assignments/{shift_assignment_id}` | Mitglied mit `organisation.schichten` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/shift-roles` | Mitglied mit `organisation.schichten` | organisation |
| `DELETE /g/{slug}/organisation/shift-roles/{shift_role_id}` | Mitglied mit `organisation.schichten` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/bring-list` | Mitglied mit `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/bring-categories` | Mitglied mit `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/bring-categories/{bring_category_id}` | Mitglied mit `organisation.lesen` | organisation |
| `PATCH /g/{slug}/organisation/bring-categories/{bring_category_id}` | Mitglied mit `organisation.helfer` | organisation |
| `DELETE /g/{slug}/organisation/bring-categories/{bring_category_id}` | Mitglied mit `organisation.helfer` | organisation |
| `POST /g/{slug}/organisation/bring-categories/{bring_category_id}/pledges` | Mitglied mit `organisation.helfer` | organisation |
| `PATCH /g/{slug}/organisation/bring-pledges/{bring_pledge_id}` | Mitglied mit `organisation.helfer` | organisation |
| `DELETE /g/{slug}/organisation/bring-pledges/{bring_pledge_id}` | Mitglied mit `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/bring-slip-templates` | Mitglied mit `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/bring-slip-templates` | Mitglied mit `organisation.vorlagen` | organisation |
| `POST /g/{slug}/organisation/bring-slip-templates/example` | Mitglied mit `organisation.vorlagen` | organisation |
| `GET /g/{slug}/organisation/bring-slip-templates/{slip_template_id}` | Mitglied mit `organisation.lesen` | organisation |
| `PATCH /g/{slug}/organisation/bring-slip-templates/{slip_template_id}` | Mitglied mit `organisation.vorlagen` | organisation |
| `DELETE /g/{slug}/organisation/bring-slip-templates/{slip_template_id}` | Mitglied mit `organisation.vorlagen` | organisation |
| `GET /g/{slug}/organisation/bring-slip-templates/{slip_template_id}/image` | Mitglied mit `organisation.lesen` | organisation |
| `PUT /g/{slug}/organisation/bring-slip-templates/{slip_template_id}/image` | Mitglied mit `organisation.vorlagen` | organisation |
| `DELETE /g/{slug}/organisation/bring-slip-templates/{slip_template_id}/image` | Mitglied mit `organisation.vorlagen` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/bring-slips.pdf` | Mitglied mit `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/reservations` | Mitglied mit `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/reservations` | Mitglied mit `organisation.schreiben` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/reservations/checklist` | Mitglied mit `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/reservations/{reservation_id}` | Mitglied mit `organisation.lesen` | organisation |
| `PATCH /g/{slug}/organisation/reservations/{reservation_id}` | Mitglied mit `organisation.schreiben` | organisation |
| `DELETE /g/{slug}/organisation/reservations/{reservation_id}` | Mitglied mit `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/setlists` | Mitglied mit `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/setlists` | Mitglied mit `organisation.schreiben` | organisation |
| `DELETE /g/{slug}/organisation/references/{reference_id}` | Mitglied mit `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/mine` | Mitglied mit `organisation.eigene` | organisation |
| `POST /g/{slug}/organisation/mine/{task_id}/status` | Mitglied mit `organisation.eigene` | organisation |
| `POST /g/{slug}/organisation/mine/{task_id}/notes` | Mitglied mit `organisation.eigene` | organisation |
| `POST /g/{slug}/organisation/mine/checklist-items/{checklist_item_id}/check` | Mitglied mit `organisation.eigene` | organisation |
| `GET /g/{slug}/organisation/mine/info-sheet.pdf` | Mitglied mit `organisation.eigene` | organisation |
| `GET /g/{slug}/organisation/sync` | Mitglied mit `organisation.lesen` | organisation |
| `GET /g/{slug}/committee` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/overview` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/search` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/rubrics` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/rubrics` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `PUT /g/{slug}/committee/rubrics/order` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `POST /g/{slug}/committee/rubrics/defaults` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/rubrics/{rubric_id}` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `PATCH /g/{slug}/committee/rubrics/{rubric_id}` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `DELETE /g/{slug}/committee/rubrics/{rubric_id}` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/rubrics/{rubric_id}/events` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/rubrics/{rubric_id}/events` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/templates` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/templates` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/templates/{committee_template_id}` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `PATCH /g/{slug}/committee/templates/{committee_template_id}` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `DELETE /g/{slug}/committee/templates/{committee_template_id}` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/templates/{committee_template_id}/events` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/templates/{committee_template_id}/events` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `POST /g/{slug}/committee/templates/{committee_template_id}/copy` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `POST /g/{slug}/committee/templates/general-assembly-default` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/seats` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/seats` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `PUT /g/{slug}/committee/seats/order` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/seats/{seat_id}` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `PATCH /g/{slug}/committee/seats/{seat_id}` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `DELETE /g/{slug}/committee/seats/{seat_id}` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/seats/{seat_id}/events` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/seats/{seat_id}/events` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/offices` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/offices` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `PUT /g/{slug}/committee/offices/order` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `POST /g/{slug}/committee/offices/defaults` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/offices/history` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/offices/hints` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `PATCH /g/{slug}/committee/offices/{office_id}` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `DELETE /g/{slug}/committee/offices/{office_id}` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/offices/{office_id}/events` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/offices/{office_id}/events` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/elections-due` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/office-settings` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `PUT /g/{slug}/committee/office-settings` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/meetings` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/meetings` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/meetings/import` | Mitglied mit `ausschuss.schreiben` (Abschluss sofort: `ausschuss.freigeben`) | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/import-close` | Mitglied mit `ausschuss.freigeben` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `PATCH /g/{slug}/committee/meetings/{meeting_id}` | Mitglied mit `ausschuss.schreiben`, für `rules` mit `ausschuss.vorlagen` | ausschuss |
| `DELETE /g/{slug}/committee/meetings/{meeting_id}` | Mitglied mit `ausschuss.freigeben` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/events` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/events` | Mitglied mit `ausschuss.freigeben` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/cancel` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/reinstate` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/save-as-template` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/sections` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `DELETE /g/{slug}/committee/meetings/{meeting_id}/sections/{section_id}` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/items` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `PATCH /g/{slug}/committee/items/{committee_item_id}` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `DELETE /g/{slug}/committee/items/{committee_item_id}` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/linkable-projects` | Mitglied mit `ausschuss.lesen` und `organisation.lesen` | ausschuss |
| `GET /g/{slug}/committee/items/{committee_item_id}/links` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/items/{committee_item_id}/links` | Mitglied mit `ausschuss.schreiben` und `organisation.lesen` | ausschuss |
| `DELETE /g/{slug}/committee/items/{committee_item_id}/links/{committee_item_link_id}` | Mitglied mit `ausschuss.schreiben` und `organisation.lesen` | ausschuss |
| `GET /g/{slug}/committee/items/{committee_item_id}/links/{committee_item_link_id}/status` | Mitglied mit `ausschuss.lesen` und `organisation.lesen` | ausschuss |
| `POST /g/{slug}/committee/items/{committee_item_id}/links/{committee_item_link_id}/status/adopt` | Mitglied mit `ausschuss.schreiben` und `organisation.lesen` | ausschuss |
| `GET /g/{slug}/committee/decisions/{decision_id}/links` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/decisions/{decision_id}/links` | Mitglied mit `ausschuss.schreiben` und `organisation.lesen` | ausschuss |
| `DELETE /g/{slug}/committee/decisions/{decision_id}/links/{committee_decision_link_id}` | Mitglied mit `ausschuss.schreiben` und `organisation.lesen` | ausschuss |
| `PUT /g/{slug}/committee/meetings/{meeting_id}/order` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/carry-over` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/carry-over` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `PUT /g/{slug}/committee/meetings/{meeting_id}/attendance/me` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `PUT /g/{slug}/committee/meetings/{meeting_id}/attendances` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/status` | Mitglied mit `ausschuss.schreiben` (Abschluss und Wieder öffnen: `ausschuss.freigeben`) | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/checks` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/assembly` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/invitation` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/invitation.pdf` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/elections` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/elections` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/elections/prepare` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/elections/{election_id}` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `PATCH /g/{slug}/committee/meetings/{meeting_id}/elections/{election_id}` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `DELETE /g/{slug}/committee/meetings/{meeting_id}/elections/{election_id}` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/elections/{election_id}/adopt` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/minutes` | Mitglied mit `ausschuss.lesen` oder bei geschlossenem Protokoll als Unterzeichnende Person betroffen (auch nur `ausschuss.eigene`) | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/agenda.pdf` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/minutes.pdf` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/documents` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/documents` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/documents/{committee_document_id}` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `DELETE /g/{slug}/committee/documents/{committee_document_id}` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/documents/{committee_document_id}/file` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/documents/{committee_document_id}/preview` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/recipients` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/send` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/appointments` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/appointments` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `PATCH /g/{slug}/committee/appointments/{appointment_id}` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `DELETE /g/{slug}/committee/appointments/{appointment_id}` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/birthdays` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/birthdays` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/birthdays/register` | Mitglied mit `ausschuss.schreiben` und `mitglieder.lesen` | ausschuss |
| `POST /g/{slug}/committee/birthdays/from-register` | wie `GET …/register` | ausschuss |
| `PATCH /g/{slug}/committee/birthdays/{birthday_id}` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `DELETE /g/{slug}/committee/birthdays/{birthday_id}` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/letters` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/letters` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/letters/{letter_id}` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `PATCH /g/{slug}/committee/letters/{letter_id}` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `DELETE /g/{slug}/committee/letters/{letter_id}` | Mitglied mit `ausschuss.schreiben` (verschicktes Schreiben: zusätzlich `ausschuss.freigeben`) | ausschuss |
| `POST /g/{slug}/committee/letters/{letter_id}/mark-sent` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/letters/{letter_id}/copy` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/letters/{letter_id}/events` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/letters/{letter_id}/events` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/letters/{letter_id}/pdf` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/letter-templates` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/letter-templates` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `PATCH /g/{slug}/committee/letter-templates/{letter_template_id}` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `DELETE /g/{slug}/committee/letter-templates/{letter_template_id}` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/letter-settings` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `PUT /g/{slug}/committee/letter-settings` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/tasks` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/tasks` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `PATCH /g/{slug}/committee/tasks/{committee_task_id}` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `DELETE /g/{slug}/committee/tasks/{committee_task_id}` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/tasks/{committee_task_id}/handover` | Mitglied mit `ausschuss.schreiben` und `organisation.schreiben` | ausschuss |
| `GET /g/{slug}/committee/mine/tasks` | Mitglied mit `ausschuss.eigene` | ausschuss |
| `PATCH /g/{slug}/committee/mine/tasks/{committee_task_id}` | Mitglied mit `ausschuss.eigene` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/signatures` | Mitglied mit `ausschuss.lesen` oder als Unterzeichnende Person betroffen (auch nur `ausschuss.eigene`) | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/signatures` | Mitglied mit `ausschuss.lesen` oder als Unterzeichnende Person betroffen; nie über den MCP-Server | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/verify` | Mitglied mit `ausschuss.lesen` oder als Unterzeichnende Person betroffen | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/versions` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/versions/{meeting_version_id}/minutes` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/signing-settings` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `PUT /g/{slug}/committee/signing-settings` | Mitglied mit `ausschuss.vorlagen`; nie über den MCP-Server | ausschuss |
| `GET /g/{slug}/committee/reminder-settings` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `PUT /g/{slug}/committee/reminder-settings` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/mine/signatures` | Mitglied mit `ausschuss.eigene` | ausschuss |
| `GET /g/{slug}/committee/decisions` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/decisions.csv` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/items/{committee_item_id}/decisions` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `PATCH /g/{slug}/committee/decisions/{decision_id}` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `DELETE /g/{slug}/committee/decisions/{decision_id}` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/decisions/{decision_id}/adopt-bylaw` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/topics` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/topics` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/topics/{topic_id}` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `PATCH /g/{slug}/committee/topics/{topic_id}` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `DELETE /g/{slug}/committee/topics/{topic_id}` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/topic-suggestions` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/topics` | Mitglied mit `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/bylaws` | Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen` | ausschuss |
| `POST /g/{slug}/committee/bylaws` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/bylaws/{bylaw_id}` | Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen` | ausschuss |
| `PATCH /g/{slug}/committee/bylaws/{bylaw_id}` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `DELETE /g/{slug}/committee/bylaws/{bylaw_id}` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/bylaws/{bylaw_id}/at` | Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/bylaws/{bylaw_id}/versions` | Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen` | ausschuss |
| `POST /g/{slug}/committee/bylaws/{bylaw_id}/versions` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}` | Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen` | ausschuss |
| `PATCH /g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `DELETE /g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `POST /g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}/parse` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `POST /g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}/status` | Mitglied mit `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}/diff` | Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/bylaws/{bylaw_id}/current.pdf` | Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}.pdf` | Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}/diff.pdf` | Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/sync` | Mitglied mit `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/assemblies` | Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/assemblies/{meeting_id}` | Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/assemblies/{meeting_id}/invitation` | Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/assemblies/{meeting_id}/invitation.pdf` | Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/assemblies/{meeting_id}/minutes.pdf` | Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/register` | Mitglied mit `mitglieder.lesen` | mitglieder |
| `GET /g/{slug}/register/values` | Mitglied mit `mitglieder.lesen` | mitglieder |
| `POST /g/{slug}/register/values` | Mitglied mit `mitglieder.einrichten` | mitglieder |
| `PUT /g/{slug}/register/values/order` | wie `POST` | mitglieder |
| `PATCH /g/{slug}/register/values/{value_id}` | wie `POST` | mitglieder |
| `DELETE /g/{slug}/register/values/{value_id}` | wie `POST` | mitglieder |
| `GET /g/{slug}/register/fields` | Mitglied mit `mitglieder.lesen`; Felder mit Sichtbarkeit `bearbeiten` nur mit `mitglieder.bearbeiten` | mitglieder |
| `POST /g/{slug}/register/fields` | Mitglied mit `mitglieder.einrichten` | mitglieder |
| `PUT /g/{slug}/register/fields/order` | wie `POST` | mitglieder |
| `PATCH /g/{slug}/register/fields/{field_id}` | wie `POST` | mitglieder |
| `DELETE /g/{slug}/register/fields/{field_id}` | wie `POST` | mitglieder |
| `POST /g/{slug}/register/import/analyze` | Mitglied mit `mitglieder.einrichten` und `mitglieder.bearbeiten` | mitglieder |
| `POST /g/{slug}/register/import/apply` | wie `analyze` | mitglieder |
| `POST /g/{slug}/register/import/photos` | wie `analyze` | mitglieder |
| `POST /g/{slug}/register/import/history/analyze` | wie `analyze` | mitglieder |
| `POST /g/{slug}/register/import/history/apply` | wie `analyze` | mitglieder |
| `GET /g/{slug}/register/people` | Mitglied mit `mitglieder.lesen` | mitglieder |
| `POST /g/{slug}/register/people` | Mitglied mit `mitglieder.bearbeiten` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}` | Mitglied mit `mitglieder.lesen`; `memo` nur mit `mitglieder.bearbeiten` | mitglieder |
| `PATCH /g/{slug}/register/people/{person_id}` | wie `POST` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}` | wie `POST` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/erasure` | Mitglied mit `mitglieder.bearbeiten` oder `mitglieder.einrichten` | mitglieder |
| `GET /g/{slug}/register/sync` | Mitglied mit `mitglieder.lesen`; Felder mit Sichtbarkeit `bearbeiten` und nicht freigegebene Fotos nur mit `mitglieder.bearbeiten` | mitglieder |
| `GET /g/{slug}/register/upcoming` | Mitglied mit `mitglieder.lesen`; Mandate nur mit `mitglieder.beitraege`, offene Hinweise nur mit `mitglieder.bearbeiten`, Löschfristen nur mit `mitglieder.einrichten` | mitglieder |
| `GET /g/{slug}/register/lists/{list_kind}` | Mitglied mit `mitglieder.lesen` | mitglieder |
| `GET /g/{slug}/register/own-lists` | Mitglied mit `mitglieder.lesen`; eigene Felder mit Sichtbarkeit `bearbeiten` nur mit `mitglieder.bearbeiten` | mitglieder |
| `POST /g/{slug}/register/own-lists` | Mitglied mit `mitglieder.bearbeiten` | mitglieder |
| `GET /g/{slug}/register/own-lists/{own_list_id}` | Mitglied mit `mitglieder.lesen`; eigene Felder mit Sichtbarkeit `bearbeiten` nur mit `mitglieder.bearbeiten` | mitglieder |
| `GET /g/{slug}/register/own-lists/{own_list_id}/table` | Mitglied mit `mitglieder.lesen`; eigene Felder mit Sichtbarkeit `bearbeiten` nur mit `mitglieder.bearbeiten` | mitglieder |
| `PATCH /g/{slug}/register/own-lists/{own_list_id}` | wie `POST` | mitglieder |
| `POST /g/{slug}/register/own-lists/{own_list_id}/copy` | wie `POST` | mitglieder |
| `DELETE /g/{slug}/register/own-lists/{own_list_id}` | wie `POST` | mitglieder |
| `GET /g/{slug}/register/privacy` | Mitglied mit `mitglieder.einrichten` | mitglieder |
| `PUT /g/{slug}/register/privacy` | Mitglied mit `mitglieder.einrichten` | mitglieder |
| `POST /g/{slug}/register/privacy/{person_id}/erase` | Mitglied mit `mitglieder.einrichten` | mitglieder |
| `GET /g/{slug}/register/bank-log` | Mitglied mit `mitglieder.protokoll` | mitglieder |
| `GET /g/{slug}/register/lineup` | Mitglied mit `mitglieder.lesen` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/events` | Mitglied mit `mitglieder.bearbeiten` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/events` | Mitglied mit `mitglieder.bearbeiten` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/access-link` | Mitglied mit `mitglieder.bearbeiten` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/access-link` | wie `POST` | mitglieder |
| `GET /g/{slug}/register/users` | wie `POST` | mitglieder |
| `PUT /g/{slug}/register/people/{person_id}/user` | wie `POST` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/user` | wie `POST` | mitglieder |
| `GET /g/{slug}/register/admissions` | Mitglied mit `gruppe.verwalten` und `mitglieder.bearbeiten` | mitglieder |
| `POST /g/{slug}/register/admissions` | wie `GET` | mitglieder |
| `POST /g/{slug}/register/people/bulk-periods` | Mitglied mit `mitglieder.bearbeiten` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/{period_kind}` | wie `POST` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/{period_kind}/switch` | wie `POST` | mitglieder |
| `PATCH /g/{slug}/register/people/{person_id}/{period_kind}/{period_id}` | wie `POST` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/{period_kind}/{period_id}` | wie `POST` | mitglieder |
| `GET /g/{slug}/register/me` | Mitglied mit `mitglieder.selbst` | mitglieder |
| `PATCH /g/{slug}/register/me` | wie `GET` | mitglieder |
| `POST /g/{slug}/register/me/contacts` | wie `GET` | mitglieder |
| `PATCH /g/{slug}/register/me/contacts/{own_contact_id}` | wie `GET` | mitglieder |
| `DELETE /g/{slug}/register/me/contacts/{own_contact_id}` | wie `GET` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/relations` | Mitglied mit `mitglieder.lesen` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/relations` | Mitglied mit `mitglieder.bearbeiten` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/relations/{relation_id}` | wie `POST` | mitglieder |
| `GET /g/{slug}/register/me/people` | Mitglied mit `mitglieder.selbst` | mitglieder |
| `GET /g/{slug}/register/me/photo` | wie `GET` | mitglieder |
| `POST /g/{slug}/register/me/photo` | wie `GET` | mitglieder |
| `DELETE /g/{slug}/register/me/photo` | wie `GET` | mitglieder |
| `GET /g/{slug}/register/me/people/{person_id}` | wie `GET` | mitglieder |
| `PATCH /g/{slug}/register/me/people/{person_id}` | wie `GET` | mitglieder |
| `POST /g/{slug}/register/me/people/{person_id}/contacts` | wie `GET` | mitglieder |
| `PATCH /g/{slug}/register/me/people/{person_id}/contacts/{own_contact_id}` | wie `GET` | mitglieder |
| `DELETE /g/{slug}/register/me/people/{person_id}/contacts/{own_contact_id}` | wie `GET` | mitglieder |
| `GET /g/{slug}/register/me/people/{person_id}/photo` | wie `GET` | mitglieder |
| `POST /g/{slug}/register/me/people/{person_id}/photo` | wie `GET` | mitglieder |
| `DELETE /g/{slug}/register/me/people/{person_id}/photo` | wie `GET` | mitglieder |
| `PUT /g/{slug}/register/people/{person_id}/consents` | Mitglied mit `mitglieder.bearbeiten` | mitglieder |
| `PUT /g/{slug}/register/people/{person_id}/fields` | wie `PUT` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/photo` | Mitglied mit `mitglieder.lesen`; ohne Einwilligung „Foto in Tutti“ nur mit `mitglieder.bearbeiten` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/photo` | wie `PUT` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/photo` | wie `PUT` | mitglieder |
| `GET /g/{slug}/register/honour-catalog` | Mitglied mit `mitglieder.lesen` | mitglieder |
| `POST /g/{slug}/register/honour-catalog` | Mitglied mit `mitglieder.einrichten` | mitglieder |
| `POST /g/{slug}/register/honour-catalog/defaults` | wie `POST` | mitglieder |
| `PUT /g/{slug}/register/honour-catalog/order` | wie `POST` | mitglieder |
| `PATCH /g/{slug}/register/honour-catalog/{honour_id}` | wie `POST` | mitglieder |
| `DELETE /g/{slug}/register/honour-catalog/{honour_id}` | wie `POST` | mitglieder |
| `GET /g/{slug}/register/honour-settings` | Mitglied mit `mitglieder.lesen` | mitglieder |
| `PATCH /g/{slug}/register/honour-settings` | Mitglied mit `mitglieder.einrichten` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/honours` | Mitglied mit `mitglieder.lesen` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/honours` | Mitglied mit `mitglieder.bearbeiten` | mitglieder |
| `PATCH /g/{slug}/register/people/{person_id}/honours/{honour_entry_id}` | wie `POST` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/honours/{honour_entry_id}` | wie `POST` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/honours/{honour_entry_id}/certificate` | Mitglied mit `mitglieder.lesen` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/honours/{honour_entry_id}/certificate` | Mitglied mit `mitglieder.bearbeiten` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/honours/{honour_entry_id}/certificate` | wie `POST` | mitglieder |
| `GET /g/{slug}/register/honours/honorary` | Mitglied mit `mitglieder.lesen` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/honours/{honour_entry_id}/honorary-status` | Mitglied mit `mitglieder.bearbeiten` | mitglieder |
| `GET /g/{slug}/register/honours/due` | Mitglied mit `mitglieder.lesen` | mitglieder |
| `GET /g/{slug}/register/honours/due.csv` | wie `GET` | mitglieder |
| `POST /g/{slug}/register/honours/plan` | Mitglied mit `mitglieder.bearbeiten` | mitglieder |
| `POST /g/{slug}/register/honours/award` | wie `POST` | mitglieder |
| `POST /g/{slug}/register/honours/unplan` | wie `POST` | mitglieder |
| `POST /g/{slug}/register/honours/topic` | Mitglied mit `mitglieder.lesen` und `ausschuss.schreiben` | mitglieder |
| `GET /g/{slug}/register/qualifications` | Mitglied mit `mitglieder.lesen` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/qualifications` | wie `GET` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/qualifications` | Mitglied mit `mitglieder.bearbeiten` | mitglieder |
| `PATCH /g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}` | wie `POST` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}` | wie `POST` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}/proof` | wie `GET` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}/proof` | wie `POST` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}/proof` | wie `POST` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/teacher` | wie `GET` | mitglieder |
| `PATCH /g/{slug}/register/people/{person_id}/teacher` | wie `POST`; der Stundensatz zusätzlich `mitglieder.beitraege` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/teacher` | wie `POST` | mitglieder |
| `GET /g/{slug}/register/fee-kinds` | Mitglied mit `mitglieder.beitraege` oder `mitglieder.einrichten` | mitglieder |
| `POST /g/{slug}/register/fee-kinds` | Mitglied mit `mitglieder.einrichten` | mitglieder |
| `PATCH /g/{slug}/register/fee-kinds/{fee_kind_id}` | wie `POST` | mitglieder |
| `DELETE /g/{slug}/register/fee-kinds/{fee_kind_id}` | wie `POST` | mitglieder |
| `GET /g/{slug}/register/fee-settings` | Mitglied mit `mitglieder.beitraege` oder `mitglieder.einrichten` | mitglieder |
| `PATCH /g/{slug}/register/fee-settings` | Mitglied mit `mitglieder.einrichten` | mitglieder |
| `GET /g/{slug}/register/joining-forms` | Mitglied mit `mitglieder.lesen` | mitglieder |
| `PATCH /g/{slug}/register/joining-forms/{books_id}` | Mitglied mit `mitglieder.einrichten` | mitglieder |
| `GET /g/{slug}/register/joining-forms/{books_id}/form.pdf` | Mitglied mit `mitglieder.lesen` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/fees` | Mitglied mit `mitglieder.beitraege` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/fees` | wie `GET` | mitglieder |
| `PATCH /g/{slug}/register/people/{person_id}/fees/{fee_id}` | wie `GET` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/fees/{fee_id}` | wie `GET` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/bank` | wie `GET` | mitglieder |
| `PATCH /g/{slug}/register/people/{person_id}/bank` | wie `GET` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/bank` | wie `GET` | mitglieder |
| `PATCH /g/{slug}/register/people/{person_id}/bank/mandates/{books_id}` | wie `GET` | mitglieder |
| `GET /g/{slug}/register/fee-runs` | Mitglied mit `mitglieder.beitraege` | mitglieder |
| `POST /g/{slug}/register/fee-runs` | Mitglied mit `mitglieder.beitraege` | mitglieder |
| `GET /g/{slug}/register/fee-runs/{fee_run_id}` | Mitglied mit `mitglieder.beitraege` | mitglieder |
| `PATCH /g/{slug}/register/fee-runs/{fee_run_id}` | Mitglied mit `mitglieder.beitraege` | mitglieder |
| `DELETE /g/{slug}/register/fee-runs/{fee_run_id}` | Mitglied mit `mitglieder.beitraege` | mitglieder |
| `GET /g/{slug}/register/fee-runs/{fee_run_id}/preview` | Mitglied mit `mitglieder.beitraege` | mitglieder |
| `PUT /g/{slug}/register/fee-runs/{fee_run_id}/exclusions/{person_id}` | Mitglied mit `mitglieder.beitraege` | mitglieder |
| `DELETE /g/{slug}/register/fee-runs/{fee_run_id}/exclusions/{person_id}` | Mitglied mit `mitglieder.beitraege` | mitglieder |
| `POST /g/{slug}/register/fee-runs/{fee_run_id}/close` | Mitglied mit `mitglieder.beitraege`, nicht für KI-Assistenten | mitglieder |
| `POST /g/{slug}/register/fee-runs/{fee_run_id}/cancel` | Mitglied mit `mitglieder.beitraege`, nicht für KI-Assistenten | mitglieder |
| `GET /g/{slug}/register/fee-runs/{fee_run_id}/file` | Mitglied mit `mitglieder.beitraege`, nicht für KI-Assistenten | mitglieder |
| `GET /g/{slug}/register/fee-runs/{fee_run_id}/debits` | Mitglied mit `mitglieder.beitraege` | mitglieder |
| `POST /g/{slug}/register/fee-runs/{fee_run_id}/debits/{fee_debit_id}/return` | Mitglied mit `mitglieder.beitraege` | mitglieder |
| `GET /g/{slug}/register/fee-charges` | Mitglied mit `mitglieder.beitraege` | mitglieder |
| `GET /g/{slug}/register/fee-charges/bank-matches` | Mitglied mit `mitglieder.beitraege` | mitglieder |
| `POST /g/{slug}/register/fee-charges/payments` | Mitglied mit `mitglieder.beitraege` | mitglieder |
| `PATCH /g/{slug}/register/fee-charges/{fee_charge_id}` | Mitglied mit `mitglieder.beitraege` | mitglieder |
| `DELETE /g/{slug}/register/fee-charges/{fee_charge_id}/payment` | Mitglied mit `mitglieder.beitraege` | mitglieder |
| `POST /g/{slug}/register/fee-charges/{fee_charge_id}/waiver` | Mitglied mit `mitglieder.beitraege` | mitglieder |
| `DELETE /g/{slug}/register/fee-charges/{fee_charge_id}/waiver` | Mitglied mit `mitglieder.beitraege` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/fee-account` | Mitglied mit `mitglieder.beitraege` | mitglieder |
| `GET /g/{slug}/register/changes` | wie `PUT` | mitglieder |
| `POST /g/{slug}/register/changes/{notice_id}/done` | wie `PUT` | mitglieder |
| `GET /g/{slug}/accounting` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/setup/settings` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `PATCH /g/{slug}/accounting/setup/settings` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/checklist` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/setup/vat-periods` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/setup/vat-periods` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `DELETE /g/{slug}/accounting/setup/vat-periods/{vat_period_id}` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/tax-keys` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/setup/ledger-accounts` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/setup/ledger-accounts` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `POST /g/{slug}/accounting/setup/ledger-accounts/load-chart` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `PATCH /g/{slug}/accounting/setup/ledger-accounts/{ledger_account_id}` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `DELETE /g/{slug}/accounting/setup/ledger-accounts/{ledger_account_id}` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/ledger-groups` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/setup/ledger-groups` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `PATCH /g/{slug}/accounting/setup/ledger-groups/{ledger_group_id}` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `DELETE /g/{slug}/accounting/setup/ledger-groups/{ledger_group_id}` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/proposal-accounts` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `PATCH /g/{slug}/accounting/setup/proposal-accounts` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/money-accounts` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/setup/money-accounts` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `PATCH /g/{slug}/accounting/setup/money-accounts/{money_account_id}` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `DELETE /g/{slug}/accounting/setup/money-accounts/{money_account_id}` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/money-accounts/{money_account_id}/csv-mapping` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `PUT /g/{slug}/accounting/setup/money-accounts/{money_account_id}/csv-mapping` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `DELETE /g/{slug}/accounting/setup/money-accounts/{money_account_id}/csv-mapping` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/setup/cost-centers` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/setup/cost-centers` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `PATCH /g/{slug}/accounting/setup/cost-centers/{cost_center_id}` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `DELETE /g/{slug}/accounting/setup/cost-centers/{cost_center_id}` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/recurring-entries` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/setup/recurring-entries` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/setup/recurring-entries/{recurring_entry_id}` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `PATCH /g/{slug}/accounting/setup/recurring-entries/{recurring_entry_id}` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `DELETE /g/{slug}/accounting/setup/recurring-entries/{recurring_entry_id}` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/setup/recurring-entries/{recurring_entry_id}/skip` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/setup/bank-rules` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/setup/bank-rules` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `PATCH /g/{slug}/accounting/setup/bank-rules/{bank_rule_id}` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `DELETE /g/{slug}/accounting/setup/bank-rules/{bank_rule_id}` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/setup/fiscal-years` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/setup/fiscal-years` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `DELETE /g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/opening-balances` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `PUT /g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/opening-balances` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/budget` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/budget` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `POST /g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/budget/take-over` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `PATCH /g/{slug}/accounting/setup/budget-lines/{budget_line_id}` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `DELETE /g/{slug}/accounting/setup/budget-lines/{budget_line_id}` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/donations` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `PATCH /g/{slug}/accounting/setup/donations` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/donations/signature` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `PUT /g/{slug}/accounting/setup/donations/signature` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `DELETE /g/{slug}/accounting/setup/donations/signature` | Mitglied mit `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/donations/sample` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/close` | Mitglied mit `buchhaltung.festschreiben` | buchhaltung |
| `POST /g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/delete-expired` | Mitglied mit `buchhaltung.festschreiben` | buchhaltung |
| `POST /g/{slug}/accounting/import/analyze` | Mitglied mit `buchhaltung.einrichten` und `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/import/apply` | wie `analyze` | buchhaltung |
| `GET /g/{slug}/accounting/sync` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/overview` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/search` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/reports/budget` | Mitglied mit `buchhaltung.lesen` oder `buchhaltung.budget` | buchhaltung |
| `GET /g/{slug}/accounting/reports/budget/export` | Mitglied mit `buchhaltung.lesen` oder `buchhaltung.budget` | buchhaltung |
| `GET /g/{slug}/accounting/reports/annual` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/reports/annual/export` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/reports/spheres` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/reports/spheres/export` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/entries` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/entries` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/entries/{accounting_entry_id}` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `PATCH /g/{slug}/accounting/entries/{accounting_entry_id}` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `DELETE /g/{slug}/accounting/entries/{accounting_entry_id}` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/entries/{accounting_entry_id}/book` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/entries/{accounting_entry_id}/reverse` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/entries/{accounting_entry_id}/events` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/entries/{accounting_entry_id}/events` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/money-accounts/{money_account_id}/ledger` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/documents` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/documents` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/documents/{accounting_document_id}` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `PATCH /g/{slug}/accounting/documents/{accounting_document_id}` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `DELETE /g/{slug}/accounting/documents/{accounting_document_id}` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/documents/{accounting_document_id}/file` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/documents/{accounting_document_id}/events` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/documents/{accounting_document_id}/events` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/bank` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/bank-transactions` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/bank-transactions/{bank_transaction_id}` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/bank-transactions/{bank_transaction_id}/candidates` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/bank-transactions/{bank_transaction_id}/match` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `DELETE /g/{slug}/accounting/bank-transactions/{bank_transaction_id}/match` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/bank-transactions/{bank_transaction_id}/donation` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/bank-imports` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/bank-imports` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/bank-imports/{bank_import_id}` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `DELETE /g/{slug}/accounting/bank-imports/{bank_import_id}` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/proposals` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/proposals/catch-up` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/proposals/{accounting_proposal_id}` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/proposals/{accounting_proposal_id}/candidates` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/proposals/{accounting_proposal_id}/reject` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/proposals/{accounting_proposal_id}/reopen` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/proposals/{accounting_proposal_id}/confirm` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/proposals/{accounting_proposal_id}/link` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/my-expenses` | Mitglied mit `buchhaltung.auslagen` | buchhaltung |
| `POST /g/{slug}/accounting/my-expenses` | Mitglied mit `buchhaltung.auslagen` | buchhaltung |
| `GET /g/{slug}/accounting/my-expenses/sync` | Mitglied mit `buchhaltung.auslagen` | buchhaltung |
| `GET /g/{slug}/accounting/my-expenses/cost-centers` | Mitglied mit `buchhaltung.auslagen` | buchhaltung |
| `GET /g/{slug}/accounting/my-expenses/payout-details` | Mitglied mit `buchhaltung.auslagen` | buchhaltung |
| `DELETE /g/{slug}/accounting/my-expenses/payout-details` | Mitglied mit `buchhaltung.auslagen` | buchhaltung |
| `GET /g/{slug}/accounting/my-expenses/drafts` | Mitglied mit `buchhaltung.auslagen` | buchhaltung |
| `POST /g/{slug}/accounting/my-expenses/drafts` | Mitglied mit `buchhaltung.auslagen` | buchhaltung |
| `GET /g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}` | Mitglied mit `buchhaltung.auslagen` | buchhaltung |
| `PATCH /g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}` | Mitglied mit `buchhaltung.auslagen` | buchhaltung |
| `DELETE /g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}` | Mitglied mit `buchhaltung.auslagen` | buchhaltung |
| `GET /g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}/file` | Mitglied mit `buchhaltung.auslagen` | buchhaltung |
| `PUT /g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}/file` | Mitglied mit `buchhaltung.auslagen` | buchhaltung |
| `POST /g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}/submit` | Mitglied mit `buchhaltung.auslagen` | buchhaltung |
| `GET /g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}` | Mitglied mit `buchhaltung.auslagen` | buchhaltung |
| `PATCH /g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}` | Mitglied mit `buchhaltung.auslagen` | buchhaltung |
| `DELETE /g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}` | Mitglied mit `buchhaltung.auslagen` | buchhaltung |
| `GET /g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}/file` | Mitglied mit `buchhaltung.auslagen` | buchhaltung |
| `PUT /g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}/file` | Mitglied mit `buchhaltung.auslagen` | buchhaltung |
| `GET /g/{slug}/accounting/expense-sheet.pdf` | Mitglied mit `buchhaltung.auslagen`, `buchhaltung.lesen`, `buchhaltung.buchen` oder `buchhaltung.freigeben` | buchhaltung |
| `GET /g/{slug}/accounting/expenses` | Mitglied mit `buchhaltung.lesen`, `buchhaltung.buchen` oder `buchhaltung.freigeben` | buchhaltung |
| `POST /g/{slug}/accounting/expenses` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/expenses/members` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/expenses/{accounting_expense_claim_id}` | Mitglied mit `buchhaltung.lesen`, `buchhaltung.buchen` oder `buchhaltung.freigeben` | buchhaltung |
| `PATCH /g/{slug}/accounting/expenses/{accounting_expense_claim_id}` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/file` | Mitglied mit `buchhaltung.lesen`, `buchhaltung.buchen` oder `buchhaltung.freigeben` | buchhaltung |
| `PUT /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/file` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/ask` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/approve` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/approve-second` | Mitglied mit `buchhaltung.freigeben` | buchhaltung |
| `POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/take-back` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/reject` | Mitglied mit `buchhaltung.buchen` oder `buchhaltung.freigeben` | buchhaltung |
| `POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/pay` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/take-out` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/events` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/events` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/expense-payments` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/expense-payments` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/expense-payments/{accounting_expense_payment_id}` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/expense-payments/{accounting_expense_payment_id}/file` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/expense-payments/{accounting_expense_payment_id}/book` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `DELETE /g/{slug}/accounting/expense-payments/{accounting_expense_payment_id}` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/donors` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/donors` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/donors/people` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/donors/{accounting_donor_id}` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `PATCH /g/{slug}/accounting/donors/{accounting_donor_id}` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `DELETE /g/{slug}/accounting/donors/{accounting_donor_id}` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/donations` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/donations` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/donations/entries` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/donations/{accounting_donation_id}` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `PATCH /g/{slug}/accounting/donations/{accounting_donation_id}` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `DELETE /g/{slug}/accounting/donations/{accounting_donation_id}` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `PUT /g/{slug}/accounting/donations/{accounting_donation_id}/entry` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/donations/{accounting_donation_id}/receipt` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/donations/{accounting_donation_id}/events` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/donations/{accounting_donation_id}/events` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/donation-receipts` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/donation-receipts` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/donation-receipts/file` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/donation-receipts/mail` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/donation-receipts/{accounting_donation_receipt_id}` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/donation-receipts/{accounting_donation_receipt_id}/file` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/donation-receipts/{accounting_donation_receipt_id}/cancel` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/donation-receipts/{accounting_donation_receipt_id}/mail` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/locking` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/locking` | Mitglied mit `buchhaltung.festschreiben` | buchhaltung |
| `POST /g/{slug}/accounting/integrity` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/audit-log` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/audits` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/audits` | Mitglied mit `buchhaltung.pruefen` | buchhaltung |
| `GET /g/{slug}/accounting/audits/{accounting_audit_id}` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `DELETE /g/{slug}/accounting/audits/{accounting_audit_id}` | Mitglied mit `buchhaltung.pruefen` | buchhaltung |
| `POST /g/{slug}/accounting/audits/{accounting_audit_id}/samples` | Mitglied mit `buchhaltung.pruefen` | buchhaltung |
| `GET /g/{slug}/accounting/audits/{accounting_audit_id}/entries` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/audits/{accounting_audit_id}/entries/{accounting_entry_id}/mark` | Mitglied mit `buchhaltung.pruefen` | buchhaltung |
| `POST /g/{slug}/accounting/audits/{accounting_audit_id}/entries/{accounting_entry_id}/answer` | Mitglied mit `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/audits/{accounting_audit_id}/close` | Mitglied mit `buchhaltung.pruefen` | buchhaltung |
| `GET /g/{slug}/accounting/audits/{accounting_audit_id}/report` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/audits/{accounting_audit_id}/receipts` | Mitglied mit `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/organisation/cash-registers` | Mitglied mit `organisation.eigene` | organisation |
| `GET /g/{slug}/organisation/cash-choices` | Mitglied mit `organisation.kasse` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/cash-registers` | Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/cash-registers` | Mitglied mit `organisation.kasse` | organisation |
| `GET /g/{slug}/organisation/cash-registers/{cash_register_id}` | Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat | organisation |
| `PUT /g/{slug}/organisation/cash-registers/{cash_register_id}` | Mitglied mit `organisation.kasse` | organisation |
| `DELETE /g/{slug}/organisation/cash-registers/{cash_register_id}` | Mitglied mit `organisation.kasse` | organisation |
| `POST /g/{slug}/organisation/cash-registers/{cash_register_id}/counts` | Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat | organisation |
| `PUT /g/{slug}/organisation/cash-registers/{cash_register_id}/counts/{cash_count_id}` | Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat | organisation |
| `DELETE /g/{slug}/organisation/cash-registers/{cash_register_id}/counts/{cash_count_id}` | Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat | organisation |
| `POST /g/{slug}/organisation/cash-registers/{cash_register_id}/expenses` | Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat | organisation |
| `PUT /g/{slug}/organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}` | Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat | organisation |
| `DELETE /g/{slug}/organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}` | Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat | organisation |
| `PUT /g/{slug}/organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}/receipt` | Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat | organisation |
| `DELETE /g/{slug}/organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}/receipt` | Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat | organisation |
| `GET /g/{slug}/organisation/cash-registers/{cash_register_id}/files/{cash_file_id}` | Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat | organisation |
| `GET /g/{slug}/organisation/cash-registers/{cash_register_id}/sheet` | Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat | organisation |
| `POST /g/{slug}/organisation/cash-registers/{cash_register_id}/split` | Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat | organisation |
| `POST /g/{slug}/organisation/cash-registers/{cash_register_id}/confirm` | Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat | organisation |
| `POST /g/{slug}/organisation/cash-registers/{cash_register_id}/reopen` | Mitglied mit `organisation.kasse` | organisation |
| `GET /g/{slug}/organisation/cash-registers/{cash_register_id}/events` | Mitglied mit `organisation.kasse` und `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/cash-registers/{cash_register_id}/events` | Mitglied mit `organisation.kasse` und `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/drinks` | Mitglied mit `organisation.kasse` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/drinks/sheet` | Mitglied mit `organisation.kasse` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/drinks/articles` | Mitglied mit `organisation.kasse` | organisation |
| `PUT /g/{slug}/organisation/drink-articles/{drink_article_id}` | Mitglied mit `organisation.kasse` | organisation |
| `DELETE /g/{slug}/organisation/drink-articles/{drink_article_id}` | Mitglied mit `organisation.kasse` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/drinks/sources` | Mitglied mit `organisation.kasse` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/drinks/copy` | Mitglied mit `organisation.kasse` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/drinks/deliveries` | Mitglied mit `organisation.kasse` | organisation |
| `PUT /g/{slug}/organisation/drink-deliveries/{drink_delivery_id}` | Mitglied mit `organisation.kasse` | organisation |
| `DELETE /g/{slug}/organisation/drink-deliveries/{drink_delivery_id}` | Mitglied mit `organisation.kasse` | organisation |
| `PUT /g/{slug}/organisation/projects/{project_id}/drinks/rest` | Mitglied mit `organisation.kasse` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/drinks/events` | Mitglied mit `organisation.kasse` und `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/drinks/events` | Mitglied mit `organisation.kasse` und `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/feedback` | Mitglied mit `organisation.lesen` oder `organisation.eigene` und im Projekt eingeteilt; ohne `organisation.feedback` und Projektleitung nur eigene Einträge | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/feedback` | wie `GET` | organisation |
| `GET /g/{slug}/organisation/feedback/{feedback_id}` | wie `GET` | organisation |
| `PATCH /g/{slug}/organisation/feedback/{feedback_id}` | wie `GET`, ein geänderter Status braucht `organisation.feedback` oder die Projektleitung | organisation |
| `DELETE /g/{slug}/organisation/feedback/{feedback_id}` | wie `GET` | organisation |
| `POST /g/{slug}/organisation/feedback/{feedback_id}/photo` | wie `GET` | organisation |
| `GET /g/{slug}/organisation/feedback/{feedback_id}/photos/{photo_id}/file` | wie `GET` | organisation |
| `GET /g/{slug}/organisation/feedback/{feedback_id}/photos/{photo_id}/preview` | wie `GET` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/feedback/merge` | Mitglied mit `organisation.feedback` oder Projektleitung | organisation |
| `POST /g/{slug}/organisation/feedback/{feedback_id}/unmerge` | Mitglied mit `organisation.feedback` oder Projektleitung | organisation |
| `POST /g/{slug}/organisation/feedback/{feedback_id}/apply-to-template` | Mitglied mit `organisation.feedback` oder Projektleitung, mit `confirm: true` zusätzlich `organisation.vorlagen` | organisation |
| `GET /g/{slug}/organisation/templates` | Mitglied mit `organisation.vorlagen` | organisation |
| `POST /g/{slug}/organisation/templates` | Mitglied mit `organisation.vorlagen` | organisation |
| `GET /g/{slug}/organisation/templates/{template_id}` | Mitglied mit `organisation.vorlagen` | organisation |
| `PUT /g/{slug}/organisation/templates/{template_id}` | Mitglied mit `organisation.vorlagen` | organisation |
| `DELETE /g/{slug}/organisation/templates/{template_id}` | Mitglied mit `organisation.vorlagen` | organisation |
| `GET /g/{slug}/organisation/templates/{template_id}/preview` | Mitglied mit `organisation.vorlagen` | organisation |
| `POST /g/{slug}/organisation/templates/{template_id}/projects` | Mitglied mit `organisation.vorlagen` und `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/people` | Mitglied mit `organisation.vorlagen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/template` | Mitglied mit `organisation.vorlagen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/copy` | Mitglied mit `organisation.schreiben`, mit `requests: true` zusätzlich `organisation.helfer` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/shift` | Mitglied mit `organisation.schreiben` | organisation |
| `GET /g/{slug}/inventory/counts` | Mitglied mit `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/counts` | Mitglied mit `inventar.schreiben` | inventar |
| `GET /g/{slug}/inventory/counts/{count_id}` | Mitglied mit `inventar.schreiben` | inventar |
| `DELETE /g/{slug}/inventory/counts/{count_id}` | Mitglied mit `inventar.schreiben` | inventar |
| `GET /g/{slug}/inventory/counts/{count_id}/entries` | Mitglied mit `inventar.schreiben` | inventar |
| `GET /g/{slug}/inventory/counts/{count_id}/entries/{count_entry_id}` | Mitglied mit `inventar.schreiben` | inventar |
| `PATCH /g/{slug}/inventory/counts/{count_id}/entries/{count_entry_id}` | Mitglied mit `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/counts/{count_id}/scan` | Mitglied mit `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/counts/{count_id}/finish` | Mitglied mit `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/counts/{count_id}/retire` | Mitglied mit `inventar.schreiben` | inventar |

---

## Kern

### GET /api/v1/server

Beschreibt die Installation für die Anmeldung der App. Braucht **kein** Token: Die App ruft den Endpunkt auf, nachdem der Benutzer die Adresse seines Servers eingegeben oder per QR-Code gescannt hat, und meldet sich mit den Angaben daraus an (siehe [Server hinzufügen und anmelden](ablaeufe.md#server-hinzufügen-und-anmelden)).

- **Antwort `200`:** [`ServerInfo`](modelle.md#serverinfo). Enthält keine Geheimnisse und nichts über Benutzer oder Gruppen. Das Feld `mcp` ([`McpInfo`](modelle.md#mcpinfo)) ist `null`, solange `MCP_OIDC_CLIENT_ID` und `MCP_GATEWAY_URL` leer sind, sonst nennt es die Adresse zum Eintragen (hinter einem Gateway dessen Adresse und keine Client-ID), die Client-ID und die Assistenten, damit die App Mitgliedern dieselbe Anleitung wie die Profilseite zeigen kann, wie sie einen KI-Assistenten verbinden. `app_redirect_uri` ist konstant `tutti://oauth`, der Betreiber registriert sie beim Identitätsanbieter. `languages` (`de`, `en`) und `default_language` (`DEFAULT_LANGUAGE`) nennen die Sprachen der API, gewählt wird per `Accept-Language`, siehe [Sprache](README.md#sprache).
- **Fehler:** `404` (API abgeschaltet). Eine Adresse, unter der kein Tutti läuft, antwortet ebenfalls nicht mit `200` und gültigem `ServerInfo`, die App meldet dann „Kein Tutti-Server unter dieser Adresse“.

### GET /api/v1/demo/users

Listet die Demo-Benutzer, als die sich die App in einer Demo-Installation anmelden kann. Braucht **kein** Token. Gibt es nur mit `DEMO_MODE`, siehe [Anmeldung in der Demo](ablaeufe.md#anmeldung-in-der-demo).

- **Rolle:** ohne Anmeldung. **Modul:** Kern.
- **Antwort `200`:** Liste von [`DemoUserInfo`](modelle.md#demouserinfo) in fester Reihenfolge.
- **Fehler:** `404` ohne `DEMO_MODE` oder ohne `OIDC_API_AUDIENCE` (die App sieht dann auch das Merkmal `demo` in `GET /server` nicht)

### POST /api/v1/demo/token

Gibt einen Access-Token für einen Demo-Benutzer aus, ohne Anmeldung beim Identitätsanbieter. Der Token gilt 12 Stunden und wird wie jedes Token als `Authorization: Bearer` gesendet. Es gibt keinen Refresh: Nach Ablauf holt die App einen neuen Token.

- **Rolle:** ohne Anmeldung. **Modul:** Kern.
- **Body:** [`DemoTokenRequest`](modelle.md#demotokenrequest)
- **Antwort `200`:** [`DemoToken`](modelle.md#demotoken)
- **Fehler:** `404` ohne `DEMO_MODE` oder ohne `OIDC_API_AUDIENCE`, `422` bei einem unbekannten Benutzer oder Schema-Verstoß, `429` bei zu vielen Anmeldungen derselben Adresse (Begrenzung „login“, `Retry-After` nennt die Sekunden)
- **Hinweis:** Die übrigen Routen nehmen den Demo-Token nur an, wenn die API eingeschaltet ist (`OIDC_API_AUDIENCE` gesetzt, sonst `404`) und `DEMO_MODE` gilt (sonst `401`). Ein Token, dessen Benutzer es nicht mehr gibt, ergibt `401`.

### GET /api/v1/links/{code}

Löst den Code eines Kurzlinks (QR-Code auf Mappe oder Notensatz) auf. Die App ruft ihn auf, nachdem sie einen Link des Servers (`short_link_url` aus `GET /server`) gescannt hat, siehe [QR-Code scannen](ablaeufe.md#qr-code-scannen). Der Code hat 10 Zeichen aus `23456789ABCDEFGHJKMNPQRSTUVWXYZ`, Groß- und Kleinschreibung, Bindestriche und Leerzeichen zählen nicht.

- **Rolle:** Mitglied der Gruppe des Objekts mit dem Lesenrecht der Art (für `noten.score_set` die Berechtigung `noten.lesen`, für `inventar.item` `inventar.lesen`). **Modul:** das der Art (`noten` bzw. `inventar`). Arten: `noten.score_set` (Notensatz) und `inventar.item` (`kind_label` „Gegenstand“, `api_path` `/api/v1/g/{slug}/inventory/items/{id}`). Ein Gegenstand löst nur für Mitglieder seiner Hauptgruppe auf, nicht für Gruppen, denen er freigegeben ist (`404`).
- **Antwort `200`:** [`LinkOut`](modelle.md#linkout). Der Aufruf zählt in der Statistik als „Aufruf über QR-Code“ (`<modul>.link_opens`, also `noten.link_opens` oder `inventar.link_opens`).
- **Fehler:** `404` für einen unbekannten Code, eine Gruppe, in der man nicht Mitglied ist, ein ausgeschaltetes Modul und ein gelöschtes Objekt (alle gleich, damit man nichts über fremde Gruppen erfährt), `403` ohne das Recht der Art, `429` bei mehr als 120 Aufrufen je Minute und Nutzer (Begrenzung „links“, gemeinsam mit `…/qr`, `Retry-After` nennt die Sekunden)

### GET /api/v1/links/{code}/qr

Zeichnet den QR-Code eines Kurzlinks, etwa zum Anzeigen oder Teilen.

- **Rolle, Modul, Code:** wie bei `GET /links/{code}`.
- **Query:**

| Parameter | Typ | Bedeutung |
|---|---|---|
| `format` | `svg`, `png` | Bildart, Standard `svg` |
| `size` | Zahl 64 bis 2048 | Kantenlänge des PNG in Pixeln, Standard 512, bei `svg` ohne Wirkung |
| `sign` | Wahrheitswert | Tutti-Zeichen in der Mitte (#1342), Standard `false`. Für große Codes am Bildschirm: Der Code hat dann die höchste Fehlerkorrektur und mehr Module. Klein gedruckt liest sich der Code ohne Zeichen besser |

- **Antwort `200`:** `image/svg+xml` oder `image/png`. Zählt **nicht** als Aufruf in der Statistik.
- **Fehler:** `404`, `403`, `429` wie oben, `422` bei `format` oder `size` außerhalb des Bereichs

### GET /api/v1/labels/layouts

Listet die Etikettenformate für `POST /g/{slug}/scores/labels`. Enthält nichts über Gruppen, nur ein Token ist nötig.

**Brechende Änderung (#1275):** `label_width_mm` und `label_height_mm` sind Text statt einer Zahl.

- **Rolle:** angemeldet. **Modul:** Kern.
- **Antwort `200`:** [`LayoutsOut`](modelle.md#layoutsout). Formate (`key`): `a4-3x8`, `a4-2x7`, `a4-4x10` (Bögen), `roll-62x40`, `roll-29x90` (Etikettendrucker).

### GET /api/v1/ping

Prüft, ob ein Token angenommen wird, etwa direkt nach der Anmeldung.

- **Antwort `200`:** `{"status": "ok", "sub": "<Subject des Benutzers>"}`
- **Fehler:** `401`, `404` (API abgeschaltet)

### GET /api/v1/me

Der Einstieg der App: Profil, Gruppen mit Rollen und Modulen. Die App baut ihre Navigation daraus.

- **Antwort `200`:** [`Me`](modelle.md#me). `groups` enthält nur Gruppen, in denen der Benutzer Mitglied ist, sortiert nach Name (deutsche Sortierung), ohne Gruppen aus Konten im Zustand `deletion` (die antworten ohnehin mit `404`). Eine Gruppe, in der man nicht Mitglied ist, taucht nirgends auf. **App-Admins** (`is_admin`) sehen dagegen alle Gruppen der Instanz (ohne Konten im Zustand `deletion`), auch ohne Mitgliedschaft. Je Gruppe haben sie alle Berechtigungen in `permissions`, und `role` ist `editor`, wenn keine Mitgliedschaft besteht.
- `role_names` nennt je Gruppe die Rollen des Benutzers zum Anzeigen (seit 05.12.2026, #535): zuerst Vorstand, dann die Rollen der Module, dann eigene Rollen nach Name, „Mitglied“ nur ohne andere Rolle. `role` ist nur die Stufe `editor`/`member` und kennt weder den Vorstand noch Modulrollen, die App zeigt deshalb `role_names`.
- `membership_id` nennt je Gruppe die eigene Mitgliedschaft (seit 27.12.2026, #1347), dieselbe ID wie in `GET /g/{slug}/members`. Für einen App-Admin ohne Mitgliedschaft in der Gruppe steht `null`.
- Im MCP-Server (KI-Assistent, #602) fehlen in `groups[].permissions` die Berechtigungen, die ein Assistent nie hält (`ausschuss.vertraulich`), auch für den App-Admin; in der App und der API ohne Assistenten stehen sie wie gewohnt da.
- `accent` ist die Akzentfarbe des Benutzers aus der festen Palette (`petrol`, `red`, `orange`, `yellow`, `blue`, `purple`). Hat er keine gewählt, gilt die der Installation, unbekannte Werte werden zu `petrol`. Ändern geht mit [`PATCH /me`](#patch-apiv1me).
- `color_mode` (`light`, `dark`, `system`, `null`), `language` (`de`, `en`, `null`) und `start_group` (Slug der Gruppe, die die Startseite sofort öffnet, sonst `null`) sind neue optionale Felder (#922). `null` heißt: keine eigene Wahl, das Gerät bzw. der Browser entscheidet und die Startseite zeigt die Gruppenliste. Geändert werden sie mit `PATCH /me` und `PUT /g/{slug}/profile/start-group`.
- `score_columns` sind die Felder, die der Benutzer in der Notenliste neben dem Titel sieht: eine Liste aus `composer`, `arranger`, `publisher`, `genre`, `difficulty`, `gema_work_number`, `duration`, `status`, `archive_number`, `storage_location`. `null` heißt Standard (Komponist und Status), eine leere Liste heißt „nur der Titel“.
- `show_recordings` sagt, ob „Meine Mappe“ zu jedem Stück den Link zur Aufnahme zeigt (#530). Der Benutzer wählt das auf der Mappenseite im Web, die Wahl gilt auf allen Geräten.
- `avatar_path` ist ein Pfad (`/api/v1/me/avatar?v=<Prüfsumme>`), den die App mit demselben Token abruft. Die Prüfsumme ändert sich mit dem Bild, so kann die App es zwischenspeichern.
- `onboarding` sagt, ob die App einen neuen Benutzer zu seinem Profil führen soll (#534): Bei `pending` `true` zeigt sie den Hinweis, bei `state` `welcome` als Willkommen mit „Profil einrichten“, „Später“ und „Überspringen“, bei `open` dezent. Der Stand gilt für Web und Apps gemeinsam.
- **Fehler:** `401`, `404` (API abgeschaltet)

### PATCH /api/v1/me

Ändert die persönlichen Einstellungen des Benutzers (#922): Akzentfarbe, Farbmodus und Sprache. Sie hängen am Konto und gelten damit auf jedem Gerät und in der Weboberfläche.

- **Rolle:** angemeldet. **Modul:** Kern.
- **Body:** [`MePatch`](modelle.md#mepatch). Nur gesendete Felder ändern sich, nicht gesendete bleiben. Ein ausdrückliches `null` nimmt die Wahl bei `color_mode` und `language` zurück (Gerät bzw. Browser entscheidet wieder). Die Akzentfarbe lässt sich nicht zurücknehmen.
- **Antwort `200`:** [`Me`](modelle.md#me) nach der Änderung, wie `GET /me`.
- **Fehler:** `401`, `404` (API abgeschaltet), `422` bei einer Akzentfarbe, die nicht in der Palette steht, bei `accent: null` und bei einem anderen `color_mode` oder `language` als oben genannt. Bei `422` ändert sich nichts, auch kein anderes Feld derselben Anfrage.
- Die Sprache am Benutzer gilt nur für die Weboberfläche. Die API antwortet weiter in der Sprache von `Accept-Language` (siehe [Sprache](README.md#sprache)).

### GET /api/v1/me/avatar

Das eigene Profilbild.

- **Antwort `200`:** das Bild (`image/png`, `image/jpeg` oder `image/webp`) mit `ETag`. Mit `If-None-Match` antwortet der Server `304` ohne Inhalt.
- **Fehler:** `404` ohne Profilbild (dann zeigt die App Initialen)

### PUT /api/v1/me/avatar

Lädt ein eigenes Profilbild hoch und ersetzt ein früheres (#611). Es geht dem Bild des Anmeldedienstes und Gravatar vor, kein Login ersetzt es. Tutti prüft den Inhalt und verkleinert das Bild auf höchstens 256 px, ein kleineres bleibt klein.

- **Rolle:** angemeldet. **Modul:** Kern.
- **Body:** `multipart/form-data` mit dem Feld `file`, PNG, JPEG oder WebP, höchstens 1 MB, kein SVG
- **Antwort `200`:** [`AvatarOut`](modelle.md#avatarout) mit dem Pfad des neuen Bildes
- **Fehler:** `401`, `404` (Hochladen mit `PROFILE_PICTURE_UPLOAD=false` abgeschaltet), `422` (zu groß, keine PNG-, JPEG- oder WebP-Datei, beschädigt, zu viele Pixel), `429` (Upload-Limit)

### DELETE /api/v1/me/avatar

Entfernt das selbst hochgeladene Bild. Der nächste Login holt wieder das Bild des Anmeldedienstes oder von Gravatar. Geht auch bei abgeschaltetem Hochladen.

- **Rolle:** angemeldet. **Modul:** Kern.
- **Antwort `204`:** ohne Inhalt
- **Fehler:** `401`, `404` (kein selbst hochgeladenes Bild)

### PUT /api/v1/me/onboarding

Speichert eine Wahl im Onboarding (#534): später, eingerichtet oder übersprungen. Web und Apps teilen den Stand, ein in der App weggeklickter Hinweis erscheint auch im Web nicht mehr.

- **Rolle:** angemeldet. **Modul:** Kern.
- **Body:** [`OnboardingInput`](modelle.md#onboardinginput)
- **Antwort `200`:** [`OnboardingInfo`](modelle.md#onboardinginfo). `open` holt ein beendetes Onboarding (`done`, `skipped`) nicht zurück, die Antwort zeigt dann den unveränderten Stand. Fügt der Benutzer im Web ein Instrument hinzu, endet das Onboarding von selbst mit `done`.
- **Fehler:** `401`, `404` (API abgeschaltet), `422` bei einem anderen Wert als `open`, `done` oder `skipped`

### GET /api/v1/me/calendar

Kalender-Abo per geheimem Link (#604): Stand des eigenen Links und die Arten von Einträgen, die der Benutzer wählen kann. Der Link selbst steht nie in dieser Antwort.

- **Rolle:** angemeldet, jeder Benutzer für sich. **Modul:** Kern, keines muss eingeschaltet sein.
- **Antwort `200`:** [`CalendarInfo`](modelle.md#calendarinfo). `kinds` nennt die Arten, die dem Benutzer angeboten werden: die der Module, die mindestens eine seiner Gruppen eingeschaltet hat und für die er dort das Recht hat. Mitgliederversammlungen (`ausschuss.assemblies`) brauchen kein Recht, nur die Mitgliedschaft und den eingeschalteten Ausschuss (#1223). Ohne Link ist `exists` `false` und `selected` überall `false`.
- **Fehler:** `401`, `404`, wenn der Betreiber das Kalender-Abo ausgeschaltet hat (`CALENDAR_FEEDS_ENABLED=false`, dann fehlt auch `calendar_feed` in `features` von `GET /server`)

### POST /api/v1/me/calendar

Erzeugt den Link oder erzeugt ihn neu. Ein neuer Link macht den alten sofort ungültig, das Abo im Kalender muss dann neu angelegt werden.

- **Rolle:** angemeldet. **Modul:** Kern.
- **Body (optional):** [`CalendarLinkInput`](modelle.md#calendarlinkinput) mit `kinds`. Ohne `kinds` bekommt ein neuer Link nur die eigenen Aufgaben und die Mitgliederversammlungen (`organisation.tasks`, `ausschuss.tasks`, `ausschuss.assemblies`, soweit angeboten), ein bestehender Link behält seine Auswahl.
- **Antwort `201`:** [`CalendarLink`](modelle.md#calendarlink): der Stand wie bei `GET`, dazu `url` (https) und `webcal_url`. Der Link steht **nur in dieser Antwort**, der Server speichert nur einen Hash. Die App zeigt oder übergibt ihn sofort (siehe [Kalender abonnieren](ablaeufe.md#kalender-abonnieren)).
- **Fehler:** `401`, `404` bei ausgeschaltetem Kalender-Abo, `422` bei einer Art, die dem Benutzer nicht angeboten wird. `errors` nennt die Stelle in der Liste (`kinds.1`)

### PUT /api/v1/me/calendar/kinds

Ändert, was der Kalender zeigt. Der Link bleibt derselbe, der Kalender übernimmt die Auswahl beim nächsten Abruf.

- **Rolle:** angemeldet. **Modul:** Kern.
- **Body:** [`CalendarKindsInput`](modelle.md#calendarkindsinput), `kinds` darf leer sein (der Kalender bleibt dann leer).
- **Antwort `200`:** [`CalendarInfo`](modelle.md#calendarinfo). Früher gewählte Arten, die gerade nicht angeboten werden (das Recht fehlt vorübergehend), bleiben gespeichert und erscheinen wieder, sobald das Recht zurück ist.
- **Fehler:** `401`, `404` ohne Link oder bei ausgeschaltetem Kalender-Abo, `422` bei einer unbekannten oder nicht angebotenen Art. `errors` nennt die Stelle in der Liste (`kinds.1`)

### DELETE /api/v1/me/calendar

Löscht den Link und die Auswahl. Der Kalender bekommt danach keine Einträge mehr, das Abo dort entfernt der Benutzer selbst.

- **Rolle:** angemeldet. **Modul:** Kern.
- **Antwort `204`**, auch wenn es keinen Link gab.
- **Fehler:** `401`, `404` bei ausgeschaltetem Kalender-Abo

Der Kalender selbst ist **kein** Endpunkt der API: `GET /calendar/{token}.ics` liegt außerhalb von `/api/v1`, braucht keine Anmeldung (das Token im Pfad ist der Zugang), liefert `text/calendar` mit `ETag` (`304` bei `If-None-Match`), ist je Link auf 120 Abrufe pro Stunde begrenzt (Fehlversuche je Adresse) und antwortet bei ungültigem Link mit `404`. Er steht deshalb nicht im OpenAPI-Schema. Die Einträge enthalten nur Titel, Tag oder Uhrzeit, Ort, Gruppe und einen Link nach Tutti. Vertrauliches aus dem Ausschuss steht nie darin, auch nicht die eigene Aufgabe zu einem vertraulichen Punkt (`GET …/committee/mine/tasks` nennt sie). Eine Mitgliederversammlung bekommen Mitglieder ohne `ausschuss.lesen` ab dem Tag, an dem die Einladung bekannt gemacht ist (`published_on`), oder mit dem abgeschlossenen Protokoll, wie bei `GET …/committee/assemblies`, und ohne Link; mit dem Recht steht sie schon während der Planung im Kalender. Die Rechte prüft der Server bei jedem Abruf neu.

### GET /api/v1/g/{slug}/ping

Prüft, ob der Benutzer Zugriff auf die Gruppe hat, und nennt seine Rolle.

- **Antwort `200`:** `{"slug": "<slug>", "role": "member" | "editor"}`
- **Fehler:** `404` (keine Mitgliedschaft und kein App-Admin). Ein App-Admin ohne Mitgliedschaft bekommt `200` mit `role` `editor`, wie in `GET /me`. Für Rechte zählt `permissions` aus `GET /me`.

### PUT /api/v1/g/{slug}/profile/start-group

Macht diese Gruppe zur Startgruppe des Benutzers oder nimmt das zurück (#255, #922). Die Startseite öffnet dann nach der Anmeldung sofort diese Gruppe. `start_group` in `GET /me` zeigt den Stand.

- **Rolle:** Mitglied. **Modul:** Kern.
- **Body:** [`StartGroupIn`](modelle.md#startgroupin)
- **Antwort `200`:** [`StartGroupOut`](modelle.md#startgroupout) mit dem Stand danach. `start: false` wirkt nur, solange diese Gruppe die Startgruppe ist; ist es eine andere, bleibt sie, und die Antwort ist `start: false`.
- **Fehler:** `401`, `404` (keine Mitgliedschaft, fremde Gruppe), `422` (`start` fehlt oder ist kein Wahrheitswert)

### GET /api/v1/g/{slug}/profile/instruments

Die Instrumente, die das Mitglied in dieser Gruppe spielt (#922). Danach richtet sich „Meine Mappe“.

- **Rolle:** Mitglied. **Modul:** Kern.
- **Antwort `200`:** Liste von [`OwnInstrumentOut`](modelle.md#owninstrumentout), geordnet nach der Reihenfolge der Instrumente, dann Stimmung und Stimme.
- **Fehler:** `401`, `404` (keine Mitgliedschaft, fremde Gruppe)

### POST /api/v1/g/{slug}/profile/instruments

Fügt dem eigenen Profil in dieser Gruppe ein Instrument hinzu (#922). Es ist ein Schritt des Onboardings (#534): Mit dem Instrument kann das Onboarding enden (`done`).

- **Rolle:** Mitglied. **Modul:** Kern.
- **Body:** [`OwnInstrumentIn`](modelle.md#owninstrumentin). Stimmung und Stimme gelten nicht für die Partitur und werden dort ignoriert.
- **Antwort `201`:** [`OwnInstrumentOut`](modelle.md#owninstrumentout) für einen neuen Eintrag. Hat das Mitglied genau diesen Eintrag schon, bleibt er bestehen und der Server antwortet `200` mit ihm.
- **Fehler:** `401`, `404` (keine Mitgliedschaft, fremde Gruppe, unbekanntes Instrument), `422` (ungültige Id, zu lange Stimmung oder Stimme)

### GET /api/v1/g/{slug}/profile/instruments/options

Die Instrumente, aus denen ein Mitglied für sein Profil wählen kann, in der Reihenfolge der Notenmappe (#922). Die gemeinsame Liste `GET /g/{slug}/instruments` verlangt ein Schreibrecht im Notenarchiv oder im Inventar, das Hinzufügen eines eigenen Instruments nicht, deshalb gibt es diese eigene Liste.

- **Rolle:** Mitglied. **Modul:** Kern.
- **Antwort `200`:** Liste von [`InstrumentOptionOut`](modelle.md#instrumentoptionout)
- **Fehler:** `401`, `404` (keine Mitgliedschaft, fremde Gruppe)

### DELETE /api/v1/g/{slug}/profile/instruments/{member_instrument_id}

Entfernt ein Instrument aus dem eigenen Profil (#922).

- **Rolle:** Mitglied. **Modul:** Kern.
- **Pfad:** `member_instrument_id` ist die `id` eines Eintrags aus `GET …/profile/instruments`.
- **Antwort `204`:** ohne Inhalt
- **Fehler:** `401`, `404` (keine Mitgliedschaft, fremde Gruppe, der Eintrag gibt es nicht oder gehört einem anderen Mitglied)

### PUT /api/v1/g/{slug}/profile/columns

Speichert, welche Felder die Notenliste neben dem Titel zeigt (#922). Die Wahl hängt am Benutzer und gilt in allen Gruppen und auf allen Geräten, `score_columns` in `GET /me` zeigt sie.

- **Rolle:** Mitglied. **Modul:** `noten`.
- **Body:** [`ScoreColumnsIn`](modelle.md#scorecolumnsin). Unbekannte Schlüssel werden verworfen (kein Fehler), doppelte auch. Eine leere Liste heißt „nur der Titel“, `null` kehrt zum Standard (Komponist und Status) zurück.
- **Antwort `200`:** [`ScoreColumnsIn`](modelle.md#scorecolumnsin) mit dem, was gespeichert ist: die bekannten Schlüssel in der Reihenfolge der Spalten, `null` für den Standard.
- **Fehler:** `401`, `404` (keine Mitgliedschaft, fremde Gruppe, Modul `noten` aus), `422` (`columns` fehlt oder ist keine Liste von Text)

### GET /api/v1/g/{slug}/overview

Listet die Kacheln der Übersicht der Gruppe, nach Bereichen geordnet (#668): alles, was der Benutzer in dieser Gruppe öffnen darf. Die Startseite im Web zeigt seit #1365 keine Kacheln mehr, sondern die eigenen Punkte aus [`GET …/mine/blocks`](#get-apiv1gslugmineblocks). Die Kachel `calendar` (Kalender-Abo) im Bereich `mine` gibt es nur hier: Im Web führt das Profil dorthin, ihr `path` ist `/profile/calendar` (#1364).

**Brechende Änderung (#1285):** `order` eines Bereichs heißt `position`.

- **Rolle:** Mitglied. **Modul:** Kern.
- **Abfrage:** `include_hidden` (Wahrheitswert, Standard `false`): ausgeblendete Kacheln einschließen.
- **Antwort `200`:** Liste von [`OverviewAreaOut`](modelle.md#overviewareaout) in der Reihenfolge der Seitenleiste (#735: „Für mich“, Module, „Ausleihe“, „Weiteres“), die Kacheln eines Bereichs in der persönlichen Reihenfolge des Mitglieds (#672). Es erscheinen nur Kacheln eingeschalteter Module, die der Benutzer öffnen darf (die Kacheln „Satzung“ und „Mitgliederversammlungen“ auch ohne `ausschuss.lesen`, für Inhaber der Satzungsrechte); Bereiche ohne Kachel fehlen. Kacheln, die das Mitglied ausgeblendet hat, fehlen standardmäßig (`hidden` ist dann immer `false`, ältere Apps bleiben unverändert lauffähig; ein Bereich, dessen Kacheln alle ausgeblendet sind, fehlt auch). Mit `include_hidden=true` stehen sie mit `hidden: true` in der Liste, für den Bearbeitungsmodus der App (etwa abgeblendet), damit man sie wieder einblenden kann. Maßgeblich ist die Reihenfolge der Liste; `position` der Bereiche steigt in Listenreihenfolge und ist die Position in dieser Reihenfolge, kein fester Wert des Bereichs. Eigene Dinge des Mitglieds (ausgegebene Ausrüstung, eigene Aufgaben) stehen im Bereich `mine`, solange es etwas gibt. Titel und Beschreibungen folgen `Accept-Language`. Die Kachel `addresses` („Adressbuch“, #1435) steht im Bereich des Ausschusses hinter „Schreiben“, in einer Gruppe ohne Ausschuss im Bereich der Buchhaltung.
- **Pfade:** `path` ist relativ zur Gruppe (`/music`); der Web-Pfad ist `/g/{slug}` davor.
- **Icons:** `icon` ist der Name eines Bootstrap-Icons ohne Präfix (`file-music`). Die Apps ordnen ihn selbst einem Symbol zu (SF Symbols, Material); ein unbekannter Name bekommt ein neutrales Symbol.
- **Schlüssel:** `key` von Bereich und Kachel ist stabil und erscheint nie in einer anderen Bedeutung; Titel und Pfad können sich ändern.
- **Fehler:** `404` (keine Mitgliedschaft und kein App-Admin).

### PUT /api/v1/g/{slug}/overview/preferences

Setzt die eigene Anordnung der Übersicht in dieser Gruppe als Ganzes (#672): Kacheln je Bereich ordnen, Kacheln ausblenden. Die Reihenfolge der Bereiche ist fest (#735). Die Anordnung hängt an der Mitgliedschaft und gilt nur für diese Gruppe. Das Web zeigt seit #1365 keine Kacheln mehr, die Anordnung wirkt nur noch hier; die Blöcke der Startseite haben ihre eigene (`PUT …/mine/blocks/preferences`).

- **Rolle:** Mitglied. **Modul:** Kern.
- **Body:** [`OverviewPreferencesIn`](modelle.md#overviewpreferencesin).
- **Antwort `200`:** [`OverviewAreaOut`](modelle.md#overviewareaout), wie `GET /g/{slug}/overview?include_hidden=true`, mit der neuen Anordnung der Kacheln; die ausgeblendeten Kacheln sind dabei, weil die App im Bearbeitungsmodus ist und sie braucht. Schlüssel, die nicht genannt sind (auch neue Module), stehen hinter ihrem Standard-Vorgänger.
- **Rechte:** Schlüssel, die das Mitglied gerade nicht hat (Modul aus, kein Recht), werden gespeichert und ignoriert, bis sie wieder erscheinen. Die Anordnung verleiht nie ein Recht.
- **Fehler:** `401`, `404` (keine Mitgliedschaft, auch für den App-Admin ohne Mitgliedschaft, der keine eigene Anordnung hat), `422` bei einem Schlüssel in falscher Form (Kleinbuchstaben, Ziffern, `-`, `_`, höchstens 40 Zeichen) oder zu langen Listen (höchstens 50 Bereiche in `tiles`, 100 Kacheln je Bereich, 500 ausgeblendete); gespeichert wird dann nichts. `errors` nennt die Liste oder die Stelle darin, etwa `tiles.music.1` oder `hidden.2`.

### DELETE /api/v1/g/{slug}/overview/preferences

Setzt die eigene Anordnung der Übersicht dieser Gruppe auf den Standard zurück (#672): Reihenfolge der Module, nichts ausgeblendet.

- **Rolle:** Mitglied. **Modul:** Kern.
- **Antwort `200`:** [`OverviewAreaOut`](modelle.md#overviewareaout), wie `GET /g/{slug}/overview?include_hidden=true`. Ohne gespeicherte Anordnung ändert sich nichts.
- **Fehler:** `401`, `404` wie bei `PUT`.

### GET /api/v1/g/{slug}/mine/tasks

Listet die eigenen offenen Aufgaben des Mitglieds aus allen Modulen der Gruppe in einer Liste (#597): Aufgaben der Organisation und des Ausschusses. Die Liste ist nach Fälligkeit sortiert, Aufgaben ohne Frist stehen zuletzt. Sie liest nur; Abhaken und Notizen bleiben bei dem Modul, dem die Aufgabe gehört (`path` nennt dessen Seite, `module` und `id` bezeichnen die Aufgabe für Endpunkte des Moduls). Ein Modul trägt nur bei, wenn die Gruppe es eingeschaltet hat und das Mitglied sein eigenes Recht hat: `organisation.eigene` für die Organisation, `ausschuss.eigene` für den Ausschuss. Aus dem Ausschuss kommt nie der Text eines Tagesordnungspunkts.

- **Rolle:** jedes Mitglied der Gruppe. **Modul:** Kern.
- **Antwort `200`:** [`PersonalTasksOut`](modelle.md#personaltasksout). Mit `ETag`: Ein Abruf mit `If-None-Match` antwortet `304` ohne Inhalt, solange sich nichts geändert hat (#1064).
- **Fehler:** `401`, `404` ohne Mitgliedschaft (auch für den App-Admin und Service-Benutzer ohne Mitgliedschaft) und wenn kein Modul der Gruppe dem Mitglied Aufgaben gibt (Modul ausgeschaltet oder das eigene Recht fehlt).

### GET /api/v1/g/{slug}/mine/blocks

Listet die Blöcke der Startseite „Für mich“ mit den eigenen offenen Dingen des Mitglieds (#1365): Aufgaben, nächste Schichten, offene Unterschriften, eigene Auslagen mit Rückfrage und Entwürfe, ausgegebene Ausrüstung ohne Empfangsbestätigung und die Mappe. Die Startseite im Web zeigt dieselben Blöcke, lässt aber Blöcke ohne Eintrag weg.

- **Rolle:** jedes Mitglied der Gruppe. **Modul:** Kern.
- **Abfrage:** `include_hidden` (Wahrheitswert, Standard `false`): ausgeblendete Blöcke einschließen, dann mit `hidden: true`.
- **Antwort `200`:** [`HomeBlocksOut`](modelle.md#homeblocksout), die Blöcke in der Reihenfolge des Mitglieds, auch leere (`total` ist dann `0`). Ein Block fehlt, wenn die Gruppe sein Modul ausgeschaltet hat oder dem Mitglied das Recht fehlt: `tasks` wie bei `GET …/mine/tasks`, `shifts` mit `organisation.eigene`, `signatures` mit `ausschuss.eigene`, `expenses` mit `buchhaltung.auslagen`, `receipts` mit `inventar.eigene`, `folder` mit `noten.lesen`. Mit `ETag`: Ein Abruf mit `If-None-Match` antwortet `304` ohne Inhalt, solange sich nichts geändert hat.
- **Einträge:** Jeder Block nennt höchstens 5 Einträge und mit `total` die Zahl aller. Die ganze Liste steht hinter `more_path` (Web-Seite), für Apps in den Endpunkten der Module, etwa `GET …/mine/tasks` oder `GET …/inventory/mine`.
- **Fehler:** `401`, `404` ohne Mitgliedschaft (auch für den App-Admin und Service-Benutzer ohne Mitgliedschaft, sie haben keine eigenen Dinge).

### PUT /api/v1/g/{slug}/mine/blocks/preferences

Setzt die eigene Anordnung der Startseite „Für mich“ in dieser Gruppe als Ganzes (#1365): Blöcke ordnen und ausblenden. Die Anordnung hängt an der Mitgliedschaft und gilt nur für diese Gruppe; Web und Apps teilen sie. Sie ist unabhängig von der Anordnung der Kacheln (`…/overview/preferences`).

- **Rolle:** jedes Mitglied der Gruppe. **Modul:** Kern.
- **Body:** [`HomePreferencesIn`](modelle.md#homepreferencesin).
- **Antwort `200`:** [`HomeBlocksOut`](modelle.md#homeblocksout), wie `GET …/mine/blocks?include_hidden=true`. Blöcke, die in `blocks` fehlen (auch neue), stehen hinter ihrem Standard-Vorgänger.
- **Rechte:** Schlüssel von Blöcken, die das Mitglied gerade nicht hat (Modul aus, kein Recht), werden gespeichert und ignoriert, bis der Block wieder erscheint. Die Anordnung verleiht nie ein Recht.
- **Fehler:** `401`, `403` (Konto nur lesend), `404` ohne Mitgliedschaft, `422` bei einem Schlüssel in falscher Form (Kleinbuchstaben, Ziffern, `-`, `_`, höchstens 40 Zeichen) oder mehr als 50 Schlüsseln je Liste; gespeichert wird dann nichts.

### DELETE /api/v1/g/{slug}/mine/blocks/preferences

Setzt die eigene Anordnung der Startseite „Für mich“ dieser Gruppe auf den Standard zurück (#1365): Aufgaben, Schichten, Unterschriften, Auslagen, Empfang bestätigen, Mappe, nichts ausgeblendet.

- **Rolle:** jedes Mitglied der Gruppe. **Modul:** Kern.
- **Antwort `200`:** [`HomeBlocksOut`](modelle.md#homeblocksout), wie `GET …/mine/blocks?include_hidden=true`. Ohne gespeicherte Anordnung ändert sich nichts.
- **Fehler:** `401`, `403`, `404` wie bei `PUT`.

### Instrumente

Die **Instrumentenliste** gilt für die ganze Installation und steuert die Stimmenerkennung und die Besetzung (#920). Zwei Sätze von Endpunkten pflegen sie mit denselben Funktionen wie die Weboberfläche: die der **Gruppe** (`/g/{slug}/instruments`) und die des **App-Admins** (`/admin/instruments`, außerhalb jeder Gruppe, für jeden anderen `403`). Fehler der gemeinsamen Funktionen kommen als `409` mit `already_exists` (Name oder Synonym schon vergeben) oder `in_use` (Instrument noch in Benutzung) und als `422` (eine Stimmung im Namen wie „Klarinette in B“, sie gehört zur Stimme). Ein unbekanntes Instrument, Synonym oder `after` ist `404`.

Wer die Liste pflegen darf (`noten.schreiben`, bei ausgeschaltetem Modul Noten der Gruppenverwalter), darf in der Gruppe die Liste lesen, Synonyme ihres Kontos anlegen und löschen und, solange die Installation nur ein Konto hat, Instrumente anlegen, ordnen und einem Register zuordnen. Mit mehreren Konten pflegt nur der App-Admin die Liste selbst (`403`, `can_add` ist `false`). Eine Gruppe sieht die Standardsynonyme und die ihres Kontos (`scope` = `standard` bzw. `own`), nie die eines anderen Kontos. Der App-Admin sieht und pflegt nur die Standardsynonyme, sie gelten in jedem Konto.

### GET /api/v1/g/{slug}/instruments

Liest die Instrumentenliste in Partiturreihenfolge mit den Synonymen, die für das Konto der Gruppe gelten. Wer nur im Inventar schreibt, wählt daraus das Instrument eines Gegenstands (`instrument_id`, #1398), `can_add` ist dann `false`.

**Brechende Änderung (#1275):** `sort_order` heißt `position`.

- **Rolle:** Mitglied mit `noten.schreiben`, bei ausgeschaltetem Modul Noten der Gruppenverwalter, oder mit `inventar.schreiben` bei eingeschaltetem Modul Inventar. **Modul:** Kern.
- **Antwort `200`:** [`InstrumentListOut`](modelle.md#instrumentlistout)
- **Fehler:** `403` ohne das Recht, `404` für Nicht-Mitglieder

### POST /api/v1/g/{slug}/instruments

Legt ein Instrument an einer Stelle der Liste an.

- **Rolle:** Mitglied mit `noten.schreiben`, bei ausgeschaltetem Modul Noten der Gruppenverwalter, nur bei einem einzigen Konto. **Modul:** Kern.
- **Body:** [`InstrumentCreateIn`](modelle.md#instrumentcreatein)
- **Antwort `201`:** [`InstrumentOut`](modelle.md#instrumentout)
- **Fehler:** `403` mit mehreren Konten, `409` (Name vergeben), `422` (Name mit Stimmung), `404` für ein unbekanntes `after`

### PUT /api/v1/g/{slug}/instruments/order

Speichert eine neue Reihenfolge der Liste. Instrumente, die in `ids` fehlen, folgen dahinter in ihrer Reihenfolge.

- **Rolle:** wie `POST /g/{slug}/instruments`. **Modul:** Kern.
- **Body:** [`InstrumentOrderIn`](modelle.md#instrumentorderin)
- **Antwort `200`:** [`InstrumentListOut`](modelle.md#instrumentlistout)
- **Fehler:** `403` mit mehreren Konten, `422` bei einer unbekannten oder doppelten Id. `errors` nennt die Stelle in der Liste (`ids.1`)

### POST /api/v1/g/{slug}/instruments/{instrument_id}/move

Verschiebt ein Instrument um eine Stelle nach oben oder unten. Das erste und das letzte bleiben, wo sie sind.

- **Rolle:** wie `POST /g/{slug}/instruments`. **Modul:** Kern.
- **Body:** [`InstrumentMoveIn`](modelle.md#instrumentmovein)
- **Antwort `200`:** [`InstrumentListOut`](modelle.md#instrumentlistout)
- **Fehler:** `403` mit mehreren Konten, `404`

### PATCH /api/v1/g/{slug}/instruments/{instrument_id}

Ändert das Register eines Instruments.

- **Rolle:** wie `POST /g/{slug}/instruments`. **Modul:** Kern.
- **Body:** [`InstrumentSectionIn`](modelle.md#instrumentsectionin)
- **Antwort `200`:** [`InstrumentOut`](modelle.md#instrumentout)
- **Fehler:** `403` mit mehreren Konten, `404`, `422` bei einem unbekannten Register

### POST /api/v1/g/{slug}/instruments/{instrument_id}/synonyms

Legt eine Schreibweise an, die im Konto der Gruppe gilt. Trägt sie eine Stimmung („Klarinette in B“), merkt sich das Synonym sie.

- **Rolle:** Mitglied mit `noten.schreiben`, bei ausgeschaltetem Modul Noten der Gruppenverwalter, auch mit mehreren Konten. **Modul:** Kern.
- **Body:** [`SynonymIn`](modelle.md#synonymin)
- **Antwort `201`:** [`InstrumentOut`](modelle.md#instrumentout)
- **Fehler:** `409`, wenn ein Instrument oder ein Synonym, das dort gilt, die Schreibweise schon hat (Groß- und Kleinschreibung egal), `404`

### DELETE /api/v1/g/{slug}/instruments/{instrument_id}/synonyms/{synonym_id}

Löscht ein Synonym des Kontos der Gruppe. Standardsynonyme und Synonyme anderer Konten bleiben und antworten mit `404`.

- **Rolle:** Mitglied mit `noten.schreiben`, bei ausgeschaltetem Modul Noten der Gruppenverwalter. **Modul:** Kern.
- **Antwort `204`:** leer
- **Fehler:** `404`

### GET /api/v1/admin/instruments

Liest die Instrumentenliste mit den Standardsynonymen.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Antwort `200`:** [`InstrumentListOut`](modelle.md#instrumentlistout), `can_add` ist immer `true`
- **Fehler:** `401`, `403`

### POST /api/v1/admin/instruments

Legt ein Instrument an einer Stelle der Liste an.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Body:** [`InstrumentCreateIn`](modelle.md#instrumentcreatein)
- **Antwort `201`:** [`InstrumentOut`](modelle.md#instrumentout)
- **Fehler:** `403`, `409` (Name vergeben), `422` (Name mit Stimmung), `404` für ein unbekanntes `after`

### PUT /api/v1/admin/instruments/order

Speichert eine neue Reihenfolge der Liste, wie `PUT /g/{slug}/instruments/order`.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Body:** [`InstrumentOrderIn`](modelle.md#instrumentorderin)
- **Antwort `200`:** [`InstrumentListOut`](modelle.md#instrumentlistout)
- **Fehler:** `403`, `422` bei einer unbekannten oder doppelten Id. `errors` nennt die Stelle in der Liste (`ids.1`)

### POST /api/v1/admin/instruments/{instrument_id}/move

Verschiebt ein Instrument um eine Stelle nach oben oder unten.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Body:** [`InstrumentMoveIn`](modelle.md#instrumentmovein)
- **Antwort `200`:** [`InstrumentListOut`](modelle.md#instrumentlistout)
- **Fehler:** `403`, `404`

### PATCH /api/v1/admin/instruments/{instrument_id}

Benennt ein Instrument für alle Gruppen um und/oder ändert sein Register.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Body:** [`InstrumentUpdateIn`](modelle.md#instrumentupdatein), mindestens ein Feld
- **Antwort `200`:** [`InstrumentOut`](modelle.md#instrumentout)
- **Fehler:** `403`, `409` (Name vergeben), `422` (Name mit Stimmung), `404`, `422` auch ohne Feld

### DELETE /api/v1/admin/instruments/{instrument_id}

Löscht ein Instrument, das keine Datei und kein Mitglied verwendet.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Antwort `204`:** leer
- **Fehler:** `403`, `409`, solange das Instrument verwendet wird, `404`

### POST /api/v1/admin/instruments/{instrument_id}/synonyms

Legt ein Standardsynonym an, das in jedem Konto gilt. Die Schreibweise darf nirgends vorkommen, auch nicht bei einem Konto (die Ablehnung nennt nicht, wem sie gehört).

- **Rolle:** App-Admin. **Modul:** Kern.
- **Body:** [`SynonymIn`](modelle.md#synonymin)
- **Antwort `201`:** [`InstrumentOut`](modelle.md#instrumentout)
- **Fehler:** `403`, `409`, `404`

### DELETE /api/v1/admin/instruments/{instrument_id}/synonyms/{synonym_id}

Löscht ein Standardsynonym. Synonyme eines Kontos gehören dessen Besitzern und antworten mit `404`.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Antwort `204`:** leer
- **Fehler:** `403`, `404`

### App-Verwaltung

Die **App-Verwaltung** gehört dem App-Admin der Installation (#921): Konten, neue Gruppen, Kontingent-Profile und der gemeinsame Katalog. Seit #970 gibt es auch die Routen, die nur lesen: alle Gruppen, ein Konto mit Verbrauch, die Kennzahlen aller Konten und die allgemeinen Angaben der Installation. Die Endpunkte liegen unter `/admin`, außerhalb jeder Gruppe, und rufen dieselben Funktionen wie die Seiten unter `/admin` in der Weboberfläche. Wer kein App-Admin ist, bekommt `403`, ohne Token `401`. Fehler der gemeinsamen Funktionen kommen als `422`, oder als `409`, wenn der Zustand im Weg steht (Name vergeben, letzter Besitzer, noch in Gebrauch), ein unbekanntes Objekt ist `404`. Das **endgültige Löschen eines Kontos** und der **Werkszustand** gibt es nur in der Weboberfläche: Sie entfernen Daten unwiderruflich. Über die API setzt `PATCH /admin/accounts/{account_id}` den Zustand `deletion`. Für den MCP-Server gibt es keine Tools, er erreicht nur Routen unterhalb einer Gruppe.

### GET /api/v1/admin/accounts

Listet alle Konten nach Name, mit Besitzern, Gruppen und Kontingent.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Antwort `200`:** Liste von [`AdminAccountOut`](modelle.md#adminaccountout)
- **Fehler:** `401`, `403`

### GET /api/v1/admin/accounts/{account_id}

Ein Konto mit Besitzern, Gruppen, Kontingent, Verbrauch aller Zähler, dem Verlauf der letzten 90 Tage und seinen Exporten, wie die Seite des Kontos unter `/admin/accounts/{id}` es zeigt (#970).

- **Rolle:** App-Admin. **Modul:** Kern.
- **Antwort `200`:** [`AdminAccountDetailOut`](modelle.md#adminaccountdetailout)
- **Fehler:** `401`, `403`, `404` für eine unbekannte Id

### POST /api/v1/admin/accounts

Legt ein Konto mit seinem ersten Besitzer an. Der Besitzer muss sich schon einmal angemeldet haben.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Body:** [`AccountCreateIn`](modelle.md#accountcreatein)
- **Antwort `201`:** [`AdminAccountOut`](modelle.md#adminaccountout)
- **Fehler:** `403`, `422` (kein Benutzer mit dieser Adresse, Name ungültig)

### POST /api/v1/admin/accounts/import

Legt aus dem ZIP eines Konto-Exports ein neues Konto an. Der Import ist nicht umkehrbar, was sich nicht übernehmen ließ, steht in `notes`.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Body:** `multipart/form-data` mit der Datei im Feld `file` und optional `owner_email` (der Besitzer, ohne Angabe der Aufrufer)
- **Antwort `201`:** [`AccountImportOut`](modelle.md#accountimportout)
- **Größe:** bis 4 GB, unabhängig von `MAX_UPLOAD_MB`. Ungültige Farben oder Schriften des Druckdesigns werden durch den Standard ersetzt und in `notes` genannt.
- **Fehler:** `403`, `413` (zu groß, ohne App-Admin schon über `MAX_UPLOAD_MB`), `422` (kein ZIP, kein Export von Tutti, unbekannter Besitzer)

### PATCH /api/v1/admin/accounts/{account_id}

Benennt ein Konto um und/oder setzt seinen Zustand (`active`, `read_only`, `deletion`).

- **Rolle:** App-Admin. **Modul:** Kern.
- **Body:** [`AccountUpdateIn`](modelle.md#accountupdatein), mindestens ein Feld
- **Antwort `200`:** [`AdminAccountOut`](modelle.md#adminaccountout)
- **Fehler:** `403`, `404`, `422` (Name ungültig, Name eines weiteren Rechtsträgers des Kontos oder kein Feld)

### POST /api/v1/admin/accounts/{account_id}/groups

Hängt eine Gruppe an das Konto. Die Stücke ihrer Notensätze ziehen mit um, das alte und das neue Konto sehen den Katalog des anderen nicht. Mitgliederkartei und Buchhaltung bleiben beim alten Konto: Beide Module sind danach in der Gruppe aus, ihre Mitglieder und deren Rollen bleiben (#1041). Der Verlauf von Kartei und Buchhaltung geht an eine andere Gruppe des alten Kontos. Freigaben des Inventars zwischen der Gruppe und den Gruppen des alten Kontos enden mit dem Umzug.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Body:** [`AccountGroupMoveIn`](modelle.md#accountgroupmovein)
- **Antwort `200`:** [`AdminAccountOut`](modelle.md#adminaccountout), das Zielkonto
- **Fehler:** `403`, `409` mit `in_use` (letzte Gruppe eines Kontos mit Mitgliederkartei oder Buchhaltung), `already_lent` (über eine Freigabe zwischen der Gruppe und einer Partnergruppe ist noch etwas ausgegeben, #1189, `message` nennt nur die Anzahl) oder `conflict` (die Gruppe ist gerade schon umgezogen), `404` (Konto oder Gruppe unbekannt)

### POST /api/v1/admin/accounts/{account_id}/owners

Macht einen Benutzer zum Besitzer des Kontos.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Body:** [`AccountOwnerIn`](modelle.md#accountownerin)
- **Antwort `201`:** [`AdminAccountOut`](modelle.md#adminaccountout)
- **Fehler:** `403`, `422` (kein Benutzer mit dieser Adresse), `404`

### DELETE /api/v1/admin/accounts/{account_id}/owners/{user_id}

Nimmt einen Besitzer weg. Der letzte bleibt.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Antwort `204`:** leer
- **Fehler:** `403`, `409` mit `last_owner` (letzter Besitzer), `404` (Konto unbekannt oder der Benutzer ist kein Besitzer)

### PUT /api/v1/admin/accounts/{account_id}/quota

Setzt das Kontingent-Profil des Kontos und eigene Grenzen, die vor das Profil gehen. Die Grenzen gelten nur mit `QUOTAS_ENABLED`.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Body:** [`AccountQuotaIn`](modelle.md#accountquotain)
- **Antwort `200`:** [`AdminAccountOut`](modelle.md#adminaccountout)
- **Fehler:** `403`, `422` (Grenze nicht zulässig), `404` (Konto oder Profil). `errors` nennt die Grenze, etwa `overrides.members`

### GET /api/v1/admin/groups

Listet alle Gruppen der Installation nach Name, wie die Seite unter `/admin/groups`, ohne die Gruppen von Konten im Zustand `deletion` (#970).

- **Rolle:** App-Admin. **Modul:** Kern.
- **Antwort `200`:** Liste von [`AdminGroupOut`](modelle.md#admingroupout)
- **Fehler:** `401`, `403`

### GET /api/v1/admin/stats

Die Kennzahlen aller Konten nach Name, wie die Seite unter `/admin/stats`: nur Zahlen, nie Titel oder Namen von Personen. Die Werte stammen aus der nächtlichen Tabelle, sie sind höchstens einen Tag alt (#970).

- **Rolle:** App-Admin. **Modul:** Kern.
- **Antwort `200`:** Liste von [`AdminAccountStatsOut`](modelle.md#adminaccountstatsout)
- **Fehler:** `401`, `403`

### GET /api/v1/admin/general

Die allgemeinen Angaben der Installation, wie die Seite unter `/admin/general`: Name, Adresse, Anmeldeanbieter, Version mit Änderungen, Quellcode und Lizenz sowie der Stand des E-Mail-Relays, nie dessen Passwort (#970). Das Senden einer Test-E-Mail bleibt in der Weboberfläche.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Antwort `200`:** [`AdminGeneralOut`](modelle.md#admingeneralout)
- **Fehler:** `401`, `403`

### POST /api/v1/admin/groups

Legt eine Gruppe mit den Standardrollen an. Der Aufrufer wird ihr erstes Mitglied mit der Rolle Notenwart (`editor`), die ersten Mitglieder nimmt er danach auf.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Body:** [`GroupCreateIn`](modelle.md#groupcreatein)
- **Antwort `201`:** [`AdminGroupOut`](modelle.md#admingroupout)
- **Fehler:** `403`, `422` (Kurzname leer, Konto unbekannt), `409` mit `already_exists` (Kurzname vergeben) oder `quota_exceeded`, wenn das Konto keine weitere Gruppe haben darf. `errors` nennt `slug` auch dann, wenn der Kurzname aus `name` entstanden ist

### GET /api/v1/admin/quota-profiles

Listet die Kontingent-Profile nach Name.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Antwort `200`:** Liste von [`QuotaProfileOut`](modelle.md#quotaprofileout)
- **Fehler:** `401`, `403`

### POST /api/v1/admin/quota-profiles

Legt ein Kontingent-Profil an. Eine Grenze ohne Wert ist unbegrenzt.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Body:** [`QuotaProfileIn`](modelle.md#quotaprofilein)
- **Antwort `201`:** [`QuotaProfileOut`](modelle.md#quotaprofileout)
- **Fehler:** `403`, `409` (Name vergeben), `422` (Name leer, Grenze nicht zulässig)

### PUT /api/v1/admin/quota-profiles/{profile_id}

Ersetzt ein Profil. Konten mit diesem Profil bekommen die neuen Grenzen sofort.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Body:** [`QuotaProfileIn`](modelle.md#quotaprofilein)
- **Antwort `200`:** [`QuotaProfileOut`](modelle.md#quotaprofileout)
- **Fehler:** `403`, `409` (Name vergeben), `422`, `404`

### DELETE /api/v1/admin/quota-profiles/{profile_id}

Löscht ein Profil. Konten, die es hatten, sind danach unbegrenzt.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Antwort `204`:** leer
- **Fehler:** `403`, `404`

### GET /api/v1/admin/catalog

Listet die Referenzstücke des gemeinsamen Katalogs nach Titel. Die Suche ignoriert Groß- und Kleinschreibung und Akzente.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Parameter:** `q` (Suchtext, leer für alle)
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`CatalogListOut`](modelle.md#cataloglistout)
- **Fehler:** `401`, `403`

### POST /api/v1/admin/catalog

Nimmt ein Referenzstück auf.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Body:** [`CatalogPieceIn`](modelle.md#catalogpiecein)
- **Antwort `201`:** [`CatalogPieceOut`](modelle.md#catalogpieceout)
- **Fehler:** `403`, `422` (Titel fehlt)

### PUT /api/v1/admin/catalog/{piece_id}

Ersetzt ein Referenzstück; ein nicht genanntes Feld wird geleert. Kopien, die Konten schon haben, bleiben.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Body:** [`CatalogPieceIn`](modelle.md#catalogpiecein)
- **Antwort `200`:** [`CatalogPieceOut`](modelle.md#catalogpieceout)
- **Fehler:** `403`, `422` (Titel fehlt), `404` (auch für das Stück eines Kontos)

### DELETE /api/v1/admin/catalog/{piece_id}

Löscht ein Referenzstück, das kein Notensatz verwendet.

- **Rolle:** App-Admin. **Modul:** Kern.
- **Antwort `204`:** leer
- **Fehler:** `403`, `409` (noch in Notensätzen in Gebrauch), `404`

### Konten

Ein **Konto** ist der Kunde, meist ein Verein, und besitzt eine oder mehrere Gruppen. Konten legt der App-Admin an (Weboberfläche oder `POST /admin/accounts`, siehe „App-Verwaltung“). Die Endpunkte dieses Abschnitts sind für die **Besitzer** eines Kontos: Wer kein Besitzer ist, bekommt `404`, als gäbe es das Konto nicht. In einem Konto mit dem Zustand `read_only` antwortet jede schreibende Anfrage in seinen Gruppen mit `403` (`GET /me` zeigt es je Gruppe als `read_only`), Lesen und Export gehen weiter. Ein Konto im Zustand `deletion` blendet seine Gruppen aus (`404`).

### GET /api/v1/accounts

Listet die Konten, deren Besitzer der Benutzer ist.

- **Rolle:** Konto-Besitzer. **Modul:** Kern.
- **Antwort `200`:** Liste von [`AccountOut`](modelle.md#accountout), nach Name. `usage` nennt alle Zähler des Kontos mit Grenze und Füllstand, `leading_groups` die Module, die nur in einer Gruppe des Kontos laufen.

### PUT /api/v1/accounts/{account_id}/modules/{key}/group

Macht eine andere Gruppe des Kontos zur führenden Gruppe eines Moduls, das dem ganzen Verein gehört und nur in einer Gruppe läuft (#691, bisher nur `buchhaltung`). Das Modul geht in der alten Gruppe aus und in der neuen an, die Daten bleiben beim Konto. Danach entscheiden die Rollen der neuen Gruppe, wer sie sieht. Hat noch keine Gruppe das Modul, wird es in der genannten eingeschaltet. Nennt der Body die Gruppe, die das Modul schon führt, ändert sich nur, dass es dort an ist. Führen mehrere Rechtsträger eigene Bücher (#1390), führt die Gruppe die, zu denen sie gehört, die anderen bleiben, wie sie sind.

- **Rolle:** Konto-Besitzer oder App-Admin. **Modul:** Kern.
- **Parameter:** `key` im Pfad ist der Schlüssel des Moduls.
- **Body:** [`LeadingGroupIn`](modelle.md#leadinggroupin).
- **Antwort `200`:** Liste von [`LeadingGroupOut`](modelle.md#leadinggroupout), der Stand nach der Änderung.
- **Fehler:** `401`, `403` für einen Assistenten am MCP-Server, `404` für ein fremdes Konto, eine Gruppe außerhalb des Kontos, einen unbekannten Schlüssel oder ein Modul ohne führende Gruppe, `409`, wenn das Konto nur lesbar oder zur Löschung vorgemerkt ist, sein Kontingentprofil das Modul nicht enthält oder die Gruppe gerade in ein anderes Konto umgezogen ist.

### GET /api/v1/accounts/{account_id}/books

Listet die Bücher der Rechtsträger eines Kontos (#1390), z. B. die des Vereins und die seines Fördervereins. Die des Vereins stehen zuerst, die übrigen nach Name. Ohne weiteren Rechtsträger ist es genau ein Eintrag.

- **Rolle:** Konto-Besitzer oder App-Admin. **Modul:** `buchhaltung`, in keiner Gruppe muss es eingeschaltet sein.
- **Antwort `200`:** Liste von [`AccountBooksOut`](modelle.md#accountbooksout).
- **Fehler:** `401`, `404` für ein fremdes Konto.

### POST /api/v1/accounts/{account_id}/books

Legt die Bücher eines weiteren Rechtsträgers an (#1390). Die genannte Gruppe gehört ab jetzt zu ihnen und führt sie, die Buchhaltung ist dort eingeschaltet. Was für sie schon gebucht ist, bleibt in den bisherigen Büchern, offene Vorschläge kommen mit. Kontenplan, Geldkonten und Geschäftsjahr richtet danach die Gruppe ein.

- **Rolle:** Konto-Besitzer oder App-Admin. **Modul:** `buchhaltung`.
- **Body:** [`AccountBooksIn`](modelle.md#accountbooksin).
- **Antwort `201`:** [`AccountBooksOut`](modelle.md#accountbooksout).
- **Fehler:** `401`, `403` für einen Assistenten am MCP-Server, `404` für ein fremdes Konto oder eine Gruppe außerhalb des Kontos, `409`, wenn die Gruppe andere Bücher führt, die schon genutzt werden (`in_use`), das Konto nur lesbar oder zur Löschung vorgemerkt ist (`closed`), es schon 20 Rechtsträger hat (`limit_reached`) oder sein Kontingentprofil die Buchhaltung nicht enthält, `422` für einen leeren, zu langen oder schon vergebenen Namen.

### PATCH /api/v1/accounts/{account_id}/books/{books_id}

Benennt einen weiteren Rechtsträger um (#1390). Das Protokoll der Bücher hält den alten Namen fest. Der Name steht ab dann auf neuen Auswertungen, schon ausgestellte Zuwendungsbestätigungen ändern sich nicht. Die Bücher des Vereins heißen wie das Konto und lassen sich hier nicht umbenennen.

- **Rolle:** Konto-Besitzer oder App-Admin. **Modul:** `buchhaltung`.
- **Body:** [`AccountBooksPatch`](modelle.md#accountbookspatch).
- **Antwort `200`:** [`AccountBooksOut`](modelle.md#accountbooksout).
- **Fehler:** `401`, `403` für einen Assistenten am MCP-Server, `404` für ein fremdes Konto oder unbekannte Bücher, `409` für die Bücher des Vereins oder ein Konto, das nicht in Betrieb ist, `422` für einen leeren, zu langen oder schon vergebenen Namen.

### DELETE /api/v1/accounts/{account_id}/books/{books_id}

Löscht die Bücher eines weiteren Rechtsträgers samt Einrichtung, solange niemand darin gearbeitet hat (`deletable`, #1390). Ihre Gruppen gehören danach wieder zu den Büchern des Vereins, offene Vorschläge kommen mit.

- **Rolle:** Konto-Besitzer oder App-Admin. **Modul:** `buchhaltung`.
- **Antwort `204`:** ohne Body.
- **Fehler:** `401`, `403` für einen Assistenten am MCP-Server, `404` für ein fremdes Konto oder unbekannte Bücher, `409` für die Bücher des Vereins, für Bücher mit Buchungen, Belegen, Auslagen, Spenden oder Kontoauszügen (`in_use`) oder ein Konto, das nicht in Betrieb ist.

### POST /api/v1/accounts/{account_id}/books/{books_id}/groups

Ordnet eine Gruppe des Kontos anderen Büchern zu (#1389, #1390). Gebuchtes und eingereichte Auslagen bleiben in den bisherigen, offene Vorschläge und neue Käufe kommen in die neuen. Welche Gruppe Bücher führt, ändert `PUT /accounts/{account_id}/modules/buchhaltung/group`: Die genannte Gruppe führt die Bücher, zu denen sie gehört.

- **Rolle:** Konto-Besitzer oder App-Admin. **Modul:** `buchhaltung`.
- **Body:** [`BooksGroupIn`](modelle.md#booksgroupin).
- **Antwort `200`:** Liste von [`AccountBooksOut`](modelle.md#accountbooksout), alle Bücher des Kontos nach der Änderung.
- **Fehler:** `401`, `403` für einen Assistenten am MCP-Server, `404` für ein fremdes Konto, unbekannte Bücher oder eine Gruppe außerhalb des Kontos, `409`, wenn die Gruppe ihre bisherigen Bücher führt und sie schon genutzt werden (`in_use`, erst eine andere führende Gruppe wählen) oder das Konto nicht in Betrieb ist.

### GET /api/v1/accounts/{account_id}/exports

Listet die Exporte eines Kontos, den neuesten zuerst.

- **Rolle:** Konto-Besitzer. **Modul:** Kern.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`ExportPage`](modelle.md#exportpage)
- **Fehler:** `404`

### POST /api/v1/accounts/{account_id}/exports

Startet den Export aller Daten des Kontos im Hintergrund: ein ZIP mit allen PDFs unter lesbaren Namen und den Metadaten als CSV und JSON. Von den Anmeldungen stehen nur Namen und Rollen darin, nie Daten des Anmeldedienstes. Mitgliederkartei und Buchhaltung kommen vollständig mit, die IBANs im Klartext. Der Ablauf steht in [ablaeufe.md](ablaeufe.md#export-eines-kontos).

- **Rolle:** Konto-Besitzer. **Modul:** Kern.
- **Antwort `202`:** [`ExportOut`](modelle.md#exportout) mit `status` = `queued`
- **Fehler:** `404`, `409`, wenn für das Konto schon ein Export wartet oder läuft (es gibt höchstens einen zugleich)

### GET /api/v1/accounts/{account_id}/exports/{export_id}/download

Lädt den fertigen Export herunter.

- **Rolle:** Konto-Besitzer. **Modul:** Kern.
- **Antwort `200`:** das ZIP (`application/zip`), `Cache-Control: no-store`
- **Fehler:** `404` bei einem Export eines anderen Kontos, einem unfertigen, fehlgeschlagenen oder abgelaufenen (die Datei liegt sieben Tage bereit)

### Export eines Teils der Gruppe

Was *Verwaltung → Export* der Weboberfläche tut, geht auch über die API (#924): einen **Teil** einer Gruppe für sich exportieren, ohne die ganze Gruppe oder das Konto. Ein Teil ist ein Modulschlüssel (`noten`, `inventar`, `organisation`, `ausschuss`, `import` und jedes Modul, das einen Tabellenexport erklärt) oder `allgemein` für die Kerndaten der Gruppe. Der Auftrag ist derselbe wie beim Kontoexport (Hintergrundlauf, `ExportState`, Aufbewahrung sieben Tage), das ZIP hat den Aufbau des Kontoexports für genau diesen Teil und diese Gruppe (Tabellen als XLSX und CSV, dazu die Dateien).

**Rechte** (für `{module}` in allen drei Pfaden mit Teil, gleiche Regeln): Gebraucht werden das **Einrichtungsrecht** des Teils und sein **Leserecht**. Das Einrichtungsrecht je Teil: `allgemein` `gruppe.verwalten`, `noten` `noten.schreiben`, `inventar` `inventar.schreiben`, `organisation` `organisation.vorlagen`, `ausschuss` `ausschuss.vorlagen`, `import` `import.verwenden`. Das Leserecht ist `noten.lesen`, `inventar.lesen`, `organisation.lesen` bzw. `ausschuss.lesen`; `allgemein` und `import` haben kein eigenes. Die Reihenfolge der Prüfung: Zuerst `404`, wenn das Modul in der Gruppe ausgeschaltet ist oder der Teil unbekannt ist oder sich nicht einzeln exportieren lässt (bevor ein Recht angesehen wird, es verrät also nichts), dann `403` ohne Einrichtungs- oder ohne Leserecht. Was jemand lesen darf, bestimmt auch den Inhalt: Das ZIP enthält nur Zeilen, Spalten und Dateien, für die der Auftraggeber beim Start die Rechte hatte (der Kontoexport lässt nichts weg). Deshalb zeigt die Liste und der Download nur Exporte, deren Rechte der Aufrufer jetzt alle hält; ein mit mehr Rechten gebauter Export ist für ihn unsichtbar (`404` beim Download).

### GET /api/v1/g/{slug}/export

Listet die Teile der Gruppe, die das Mitglied für sich exportieren darf, `allgemein` zuerst, dann die Module in der Reihenfolge der App. Ausgeschaltete Module und Teile, für die ein Recht fehlt, fehlen in der Liste; für ein einfaches Mitglied ist sie leer.

- **Rolle:** Mitglied. **Modul:** Kern.
- **Antwort `200`:** Liste von [`ExportPartOut`](modelle.md#exportpartout). `key` ist der Wert für `{module}` in den folgenden Pfaden.

### GET /api/v1/g/{slug}/export/{module}

Listet die Exporte eines Teils, den neuesten zuerst, ohne die, deren Rechte das Mitglied nicht hält.

- **Rolle:** Mitglied mit Einrichtungs- und Leserecht des Teils (siehe [oben](#export-eines-teils-der-gruppe)). **Modul:** der Teil (`allgemein`: Kern).
- **Pfad:** `module`, Modulschlüssel oder `allgemein`.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`ExportPage`](modelle.md#exportpage)
- **Fehler:** `403` ohne Einrichtungs- oder Leserecht, `404` für ein ausgeschaltetes Modul, einen unbekannten oder nicht einzeln exportierbaren Teil, eine fremde Gruppe

### POST /api/v1/g/{slug}/export/{module}

Startet den Export des Teils im Hintergrund. Ablauf: [ablaeufe.md](ablaeufe.md#export-eines-teils-der-gruppe).

- **Rolle:** Mitglied mit Einrichtungs- und Leserecht des Teils. **Modul:** der Teil (`allgemein`: Kern).
- **Pfad:** `module`, Modulschlüssel oder `allgemein`.
- **Antwort `202`:** [`ExportOut`](modelle.md#exportout) mit `status` = `queued`
- **Fehler:** `403`, `404` wie oben, `409`, wenn für diesen Teil dieser Gruppe schon ein Export wartet oder läuft (höchstens einer zugleich; ein Export eines anderen Teils stört nicht)
- Geht auch in einem Konto, das nur lesbar ist (`read_only`). Ein Export, der 15 Minuten kein Lebenszeichen gibt, erscheint in der Liste als `failed` und blockiert keinen neuen.

### GET /api/v1/g/{slug}/export/{module}/{module_export_id}/download

Lädt einen fertigen Export des Teils herunter.

- **Rolle:** Mitglied mit Einrichtungs- und Leserecht des Teils. **Modul:** der Teil (`allgemein`: Kern).
- **Pfad:** `module`, Modulschlüssel oder `allgemein`; `module_export_id` ist die `id` aus der Liste.
- **Antwort `200`:** das ZIP (`application/zip`, Dateiname `tutti-<teil>-<gruppe>.zip`), `Cache-Control: no-store`
- **Fehler:** `403` und `404` wie oben; `404` außerdem bei einem Export einer anderen Gruppe oder eines anderen Teils, einem unfertigen, fehlgeschlagenen oder abgelaufenen und einem, der mit Rechten gebaut wurde, die das Mitglied nicht (mehr) hält

### Ausleihen

Module können Objekte verleihen lassen, derzeit `noten` (Art `noten.score_set`, ein Notensatz) und `inventar` (Art `inventar.item`, ein Gegenstand; ein Bestand mit `quantity` über 1 geht in Teilen aus, siehe [Inventar: Ausgabe](#inventar-ausgabe)). Die Routen sind Kern und gelten für alle Module der Gruppe, die etwas verleihen. Die **Berechtigung** kommt aus der Art des Objekts, für `noten.score_set` ist es `noten.ausleihen` (Standardrolle Notenwart), für `inventar.item` `inventar.ausgeben`. Für Gegenstände gibt es zusätzlich Routen mit Pfaden des Moduls, siehe [Inventar: Ausgabe](#inventar-ausgabe). Eine Art kann die Ausgabe ablehnen: mit `409`, wenn sie den Gegenstand gerade nicht herausgibt (für `inventar.item`: Gegenstand ausgesondert, Freigabe der Stufe `read`), mit `422` bei einer Menge, die nicht passt (über 1 bei einem Einzelstück oder über den freien Einheiten). Ereignisse der Ausleihe eines freigegebenen Gegenstands stehen im Protokoll der primären Gruppe. Verleiht kein eingeschaltetes Modul der Gruppe etwas, antworten alle Routen mit `404`. Wer keine Art ausleihen darf, bekommt `403`. Ein Objekt oder eine Ausleihe einer fremden Gruppe ergibt `404`. Ein Einzelstück kann höchstens einmal zugleich ausgeliehen sein, ein Bestand an mehrere Empfänger zugleich, solange Einheiten frei sind. Jede Ausgabe, Verlängerung, Rückgabe und Ausbuchung steht im Protokoll des Objekts (bei Notensätzen `GET …/events`, Ereignisse `loaned`, `extended`, `returned`, bei ausgebuchten Einheiten `written_off`) und erhöht bei Notensätzen und bei Gegenständen die Änderungsnummer (`change_seq`) für den [Offline-Abgleich](#get-apiv1gslugsync).

**Empfänger:** Passt der Name in `recipient` genau auf ein Mitglied der Gruppe (Anzeigename, Groß- und Kleinschreibung egal), ist `recipient_kind` = `member` und `recipient_membership_id` gesetzt. Sonst ist es `text`, eine Person ohne Konto, optional mit `contact`. Mit `register_person_id` (Person des Mitgliederregisters, Modul Mitgliederverwaltung, #721) ist `recipient_kind` = `register` und `recipient_register_person_id` gesetzt; das gilt auch, wenn `recipient` genau auf eine Person des Registers passt. Ist das Modul aus oder gehört die Person zu einem anderen Verein, antwortet die Ausgabe mit `422`.

### GET /api/v1/g/{slug}/loans

Listet die offenen Ausleihen der Gruppe (oder die zurückgegebenen) über alle Arten, die der Benutzer ausleihen darf.

- **Rolle:** Mitglied mit der Berechtigung mindestens einer Art (für Noten `noten.ausleihen`). **Modul:** Kern.
- **Query:**

| Parameter | Typ | Bedeutung |
|---|---|---|
| `module` | Text | nur Ausleihen dieses Moduls, zum Beispiel `noten` |
| `recipient` | Text | nur Empfänger, deren Name diesen Text enthält |
| `overdue` | Wahrheitswert | nur überfällige, Standard `false` |
| `returned` | Wahrheitswert | zurückgegebene statt offene, neueste zuerst, Standard `false` |

- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`LoanPage`](modelle.md#loanpage)
- **Fehler:** `404`, wenn kein Modul der Gruppe etwas verleiht, `403` ohne Ausleihrecht, `422` bei Werten außerhalb des Bereichs

### POST /api/v1/g/{slug}/loans

Gibt ein Objekt aus. Bei einem Bestand gibt `quantity` die Einheiten an (Standard 1).

- **Rolle:** Mitglied mit der Berechtigung der Art (für Noten `noten.ausleihen`). **Modul:** Kern.
- **Body:** [`LoanInput`](modelle.md#loaninput)
- **Antwort `201`:** [`LoanOut`](modelle.md#loanout)
- **Fehler:** `404` (Art unbekannt, Modul ausgeschaltet oder Objekt einer fremden Gruppe), `403` ohne Recht, `409`, wenn das Objekt im Zeitraum von einem Projekt vorgemerkt ist (#453, `message` nennt Projekt und Zeitraum; `override_reservation: true` überspringt das nur für Nutzer mit `organisation.schreiben` oder `inventar.schreiben`), `409`, wenn das Einzelstück schon ausgeliehen ist oder kein Einheit eines Bestands mehr frei ist (bei Beständen „Alle Einheiten sind schon ausgegeben.“), `409` mit `conflict`, wenn jemand den Notensatz im selben Moment löscht („Das gibt es nicht mehr.“), `422` bei falschen Werten (weder `recipient` noch `register_person_id`: „Bitte angeben, wer es bekommt.“, `register_person_id` bei ausgeschaltetem Modul Mitgliederverwaltung oder einer Person eines anderen Vereins, Rückgabetermin vor der Ausgabe, Ausgabe in der Zukunft, `quantity` über 1 für ein Einzelstück, `quantity` über den freien Einheiten: „Es sind nur noch N <Einheit> frei.“, ein leerer Bestand mit Menge 0: „Der Bestand ist leer. Trag erst wieder eine Menge ein.“), einem unbekannten `condition` (nur Werte von [`Condition`](modelle.md#condition) oder ihre deutsche Bedeutung) oder Schema-Verstößen

### POST /api/v1/g/{slug}/loans/batch

Gibt mehrere Objekte einer Art an denselben Empfänger aus, zum Beispiel Gegenstände oder Notensätze. Jedes Objekt bekommt eine eigene Ausleihe mit eigenem Zustand (`condition`), alle zusammen bilden eine Übergabe und damit einen Schein. Alles oder nichts, wie bei `POST /g/{slug}/inventory/loans/batch`: Geht ein gesendetes Objekt nicht, wird nichts gespeichert, und `problems` nennt alle, die nicht gehen. Diese Route gilt für jede ausleihbare Art. Die Seite „Mehrere ausgeben“ gibt die übrigen Objekte trotzdem aus.

- **Rolle:** Mitglied mit der Berechtigung der Art (`inventar.ausgeben` für `inventar.item`, `noten.ausleihen` für Notensätze). **Modul:** Kern, das Modul der Art muss eingeschaltet sein.
- **Body:** [`LoanManyInput`](modelle.md#loanmanyinput). `items` hat 1 bis 200 Einträge. Empfänger ist `recipient` (Name) oder `membership_id`, eines von beiden ist Pflicht; mit `membership_id` wird `recipient` ignoriert.
- **`with_parts: true`:** Die Teile von Sätzen gehen mit ihrem Hauptobjekt aus (`parts` in der Antwort). Steht ein Teil auch selbst in `items`, geht es nur einmal aus, mit seinem eigenen Zustand. Teile, die niemand gesendet hat und die nicht mitgehen können, stehen mit Grund in `skipped`, der Rest geht.
- **Gründe in `problems`:** schon ausgegeben, ausgesondert, von einem Projekt vorgemerkt (#453, `reserved` ist `true`, wenn der Nutzer es mit `override_reservation` trotzdem ausgeben dürfte) und Ähnliches. Eine unbekannte ID und die ID eines Objekts einer fremden Gruppe antworten gleich: `error` „Nicht gefunden.“, `label` „Unbekanntes Objekt“.
- **Antwort `201`:** [`LoanBatchOut`](modelle.md#loanbatchout)
- **Fehler:** `404` für ein Nicht-Mitglied und wenn kein eingeschaltetes Modul der Gruppe die Art verleiht, `403` ohne Ausleihrecht der Art. `422` bei falschen gemeinsamen Daten (Empfänger fehlt oder ist leer, Rückgabetermin vor der Ausgabe, Ausgabe in der Zukunft, `membership_id` unbekannt oder einer fremden Gruppe). `422` mit `detail.problems` = `[{"object_id", "label", "error", "reserved"}]`, wenn mindestens ein Objekt nicht geht. `errors` nennt dazu das Feld mit seiner Stelle in der Liste, etwa `items.1.quantity` oder `items.1.object_id`. In beiden Fällen wird nichts gespeichert. `422` mit den Feldern in `errors` bei keinem oder mehr als 200 Einträgen, einem unbekannten `condition` (nur Werte von [`Condition`](modelle.md#condition) oder ihre deutsche Bedeutung) und wenn weder `recipient` noch `membership_id` gesendet wird.

### GET /api/v1/g/{slug}/loans/people

Listet alle Personen mit offenen Ausleihen der Gruppe, nach Name, mit Zählern. Es zählen nur Arten, die der Benutzer ausleihen darf (Noten nur mit `noten.ausleihen`, Inventar nur mit `inventar.ausgeben`). Partnergruppen sehen nur ihre eigenen Ausleihen.

- **Rolle:** Mitglied mit der Berechtigung mindestens einer Art. **Modul:** Kern.
- **Query:**

| Parameter | Typ | Bedeutung |
|---|---|---|
| `q` | Text | nur Personen, deren Name diesen Text enthält (höchstens 200 Zeichen) |
| `overdue` | Wahrheitswert | nur Personen mit einer überfälligen Ausleihe, Standard `false` |

- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`PersonPage`](modelle.md#personpage)
- **Fehler:** `404`, wenn kein Modul der Gruppe etwas verleiht oder der Benutzer kein Mitglied ist, `403` ohne Ausleihrecht, `422` bei Werten außerhalb des Bereichs

Ein Mitglied wird über die Mitgliedschaft zusammengefasst (`name` ist der aktuelle Anzeigename). Freitext-Empfänger und ausgetretene Mitglieder gelten als eine Person je Art, Name und Kontakt. Eine Person ohne Mitgliedschaft wird über `anchor_loan_id` und `GET …/loans/people/loans/{loan_id}` angesprochen.

### GET /api/v1/g/{slug}/loans/people/members/{membership_id}

Die offenen Ausleihen eines Mitglieds der Gruppe, in den Arten, die der Benutzer ausleihen darf. Hat das Mitglied keine, ist `loans` leer und `total` 0.

- **Rolle:** Mitglied mit der Berechtigung mindestens einer Art. **Modul:** Kern.
- **Antwort `200`:** [`PersonLoansOut`](modelle.md#personloansout)
- **Fehler:** `404` (kein Modul verleiht, Benutzer kein Mitglied, Mitgliedschaft unbekannt oder einer fremden Gruppe), `403` ohne Ausleihrecht

### GET /api/v1/g/{slug}/loans/people/loans/{loan_id}

Die offenen Ausleihen der Person, an die eine Ausleihe ging (der Anker, offen oder schon zurückgegeben). So lässt sich eine Person ohne Mitgliedschaft ansprechen. Bei einem Mitglied antwortet die Route direkt wie die Mitglieds-Route, ohne Umleitung.

- **Rolle:** Mitglied mit der Berechtigung der Art des Ankers. **Modul:** Kern.
- **Antwort `200`:** [`PersonLoansOut`](modelle.md#personloansout)
- **Fehler:** `404` (Ausleihe unbekannt oder einer fremden Gruppe, kein Modul verleiht), `403` ohne Recht für die Art des Ankers (wie `GET /loans/{loan_id}`) oder ohne jedes Ausleihrecht

### GET /api/v1/g/{slug}/loans/people/members/{membership_id}/statement

Zeichnet den Gesamtschein eines Mitglieds: alle offenen Ausleihen der Person in den Arten, die der Benutzer ausleihen darf (Noten nur mit `noten.ausleihen`, Inventar nur mit `inventar.ausgeben`), ein Abschnitt je Art. Bei Gegenständen des Inventars steht klein darunter Hersteller und Modell, Seriennummer bzw. Größe, soweit eingetragen, nie Kaufdaten. Die Leihbedingungen jedes Bereichs stehen einmal (siehe [Leihbedingungen](#leihbedingungen)), die Unterschriftszeilen richten sich nach den Schaltern der Gruppe (`slip_signatures`, `slip_guardian_line`, siehe [Unterschriften auf dem Schein](#unterschriften-auf-dem-schein)). Der Schein wird bei jedem Aufruf neu gezeichnet und nie gespeichert.

- **Rolle:** Mitglied mit der Berechtigung mindestens einer Art. **Modul:** Kern.
- **Antwort `200`:** das PDF (`application/pdf`), `Content-Disposition: inline` mit dem Dateinamen `Gesamtschein-<Datum>.pdf` (ohne Namen der Person), `Cache-Control: private, no-store`
- **Fehler:** `404` (kein Modul verleiht, Aufrufer kein Mitglied, Mitgliedschaft unbekannt oder einer fremden Gruppe), `403` ohne jedes Ausleihrecht, `409` ohne offene Ausleihe in den erlaubten Arten, `429` über der Grenze `slips` (mit Ausgabeschein und Rücknahmebeleg geteilt, 30 je 60 Sekunden und Benutzer)

### GET /api/v1/g/{slug}/loans/people/loans/{loan_id}/statement

Zeichnet den Gesamtschein der Person, an die eine Ausleihe ging (der Anker, offen oder schon zurückgegeben), für Personen ohne Mitgliedschaft. Inhalt und Aufbau wie bei `GET …/loans/people/members/{membership_id}/statement`. Ist der Anker die Ausleihe eines aktuellen Mitglieds, liefert die Route den Schein dieses Mitglieds. Der Schein wird bei jedem Aufruf neu gezeichnet und nie gespeichert.

- **Rolle:** Mitglied mit der Berechtigung der Art des Ankers. **Modul:** Kern.
- **Antwort `200`:** das PDF (`application/pdf`), Dateiname `Gesamtschein-<Datum>.pdf`, sonst wie oben
- **Fehler:** `404` (Ausleihe unbekannt oder einer fremden Gruppe, kein Modul verleiht, Aufrufer kein Mitglied), `403` ohne Recht für die Art des Ankers oder ohne jedes Ausleihrecht, `409` ohne offene Ausleihe, `429` über der Grenze `slips`

### GET /api/v1/g/{slug}/loans/{loan_id}

Eine Ausleihe der Gruppe, offen oder zurückgegeben.

- **Rolle:** Mitglied mit der Berechtigung der Art. **Modul:** Kern.
- **Antwort `200`:** [`LoanOut`](modelle.md#loanout)
- **Fehler:** `404` (unbekannt oder fremd), `403` ohne Recht

### POST /api/v1/g/{slug}/loans/{loan_id}/extend

Ändert den geplanten Rückgabetermin einer offenen Ausleihe.

- **Rolle:** Mitglied mit der Berechtigung der Art. **Modul:** Kern.
- **Body:** [`ExtendInput`](modelle.md#extendinput)
- **Antwort `200`:** [`LoanOut`](modelle.md#loanout)
- **Fehler:** `404`, `403`, `422`, wenn der Termin vor der Ausgabe liegt, `409`, wenn die Ausleihe schon zurückgegeben ist (`already_done`) oder der neue Termin später liegt und in eine Vormerkung eines Projekts reicht (#453, auch ohne Termin = offen; `message` nennt Projekt und Zeitraum, `override_reservation: true` übergeht sie nur für Nutzer mit `organisation.schreiben` oder `inventar.schreiben` in der vormerkenden Gruppe). Ein früherer oder gleicher Termin wird nicht geprüft

### POST /api/v1/g/{slug}/loans/{loan_id}/return

Nimmt das Objekt zurück. Bei einem Bestand nimmt `quantity` nur einen Teil zurück: Der Rest bleibt als offene Ausleihe unter der Id aus dem Pfad, die Antwort ist die neue, geschlossene Ausleihe mit den zurückgekommenen Einheiten (eigene Id, `quantity` = zurückgenommene Menge). Ohne `quantity` kommen alle Einheiten der Ausleihe zurück.

- **Rolle:** Mitglied mit der Berechtigung der Art. **Modul:** Kern.
- **Body:** [`ReturnInput`](modelle.md#returninput)
- **Antwort `200`:** [`LoanOut`](modelle.md#loanout)
- **Fehler:** `404`, `403`, `409` (`already_done`), wenn die Ausleihe schon zurückgegeben ist, `422`, wenn `returned_on` vor der Ausgabe oder in der Zukunft liegt oder `quantity` die ausgegebenen Einheiten der Ausleihe übersteigt („Es sind nur N Einheiten ausgegeben.“) oder bei einem unbekannten `condition` (nur Werte von [`Condition`](modelle.md#condition) oder ihre deutsche Bedeutung)

### POST /api/v1/g/{slug}/loans/{loan_id}/write-off

Bucht verlorene Einheiten eines Bestands aus (Ereignis `written_off`): Die Einheiten gelten als zurückgegeben (`written_off` = `true`), die Menge des Gegenstands sinkt um sie. Nur für Bestände.

- **Rolle:** Mitglied mit der Berechtigung der Art, wie bei der Rücknahme, und nur die Gruppe, die ausgegeben hat. **Modul:** Kern.
- **Body:** [`WriteOffInput`](modelle.md#writeoffinput). Ohne `quantity` sind es alle Einheiten der Ausleihe, bei weniger bleibt der Rest als offene Ausleihe unter der Id aus dem Pfad.
- **Antwort `200`:** [`LoanOut`](modelle.md#loanout) der ausgebuchten, geschlossenen Ausleihe (bei einem Teil die neue Ausleihe)
- **Fehler:** `404` (Ausleihe unbekannt oder einer fremden Gruppe, Modul aus), `403` ohne Ausleihrecht der Art oder ohne das Recht, das Objekt zu ändern (Inventar: `inventar.schreiben` am Gegenstand, bei einem freigegebenen Stufe `write`), `409` mit `already_done` für eine schon abgeschlossene Ausleihe, `422` für ein Einzelstück („Nur Bestände lassen sich als verloren ausbuchen.“), `quantity` über den ausgegebenen Einheiten der Ausleihe oder mehr Einheiten, als der Bestand hat. Der Bestand darf dabei auf 0 sinken

### GET /api/v1/g/{slug}/loans/{loan_id}/handover

Zeigt, was von einer Übergabe noch offen ist (#925): die offenen Ausleihen, die zusammen mit der Ausleihe aus dem Pfad ausgegeben wurden (dieselbe Art, derselbe Tag, derselbe Empfänger, dieselbe ausgebende Person, wie beim Ausgabeschein). Das ist die Liste hinter dem QR-Code des Scheins. Die Ausleihe aus dem Pfad darf offen oder schon zurückgenommen sein.

- **Rolle:** Mitglied mit der Berechtigung der Art (für Noten `noten.ausleihen`, für Gegenstände `inventar.ausgeben`). **Modul:** Kern.
- **Antwort `200`:** Liste von [`LoanOut`](modelle.md#loanout), in der Reihenfolge der Ausgabe, höchstens 500. Ist alles zurück, ist die Liste leer.
- **Fehler:** `404` (Ausleihe unbekannt oder einer fremden Gruppe, Aufrufer kein Mitglied), `403` ohne Recht der Art

### POST /api/v1/g/{slug}/loans/{loan_id}/handover

Nimmt die gewählten Objekte einer Übergabe zurück, jedes mit eigenem Zustand (#925). Es zählen nur Ausleihen, die in der Übergabe noch offen sind (siehe `GET …/handover`), andere Ids in `lines` werden übergangen. `returned_on` und `note` gelten für alle Zeilen. Bei einem Bestand nimmt `quantity` nur einen Teil zurück (wie bei `…/return`). Wird eine Rückgabe abgelehnt, wird nichts zurückgenommen.

- **Rolle:** Mitglied mit der Berechtigung der Art, wie bei `…/return`. **Modul:** Kern.
- **Body:** [`HandoverReturnInput`](modelle.md#handoverreturninput)
- **Antwort `200`:** Liste von [`LoanOut`](modelle.md#loanout) der zurückgenommenen Ausleihen in der Reihenfolge der Ausgabe, bei einem Teil eines Bestands die neue, geschlossene Ausleihe mit den zurückgekommenen Einheiten
- **Fehler:** `404` (Ausleihe unbekannt oder einer fremden Gruppe), `403` ohne Recht der Art, `422`, wenn keine Zeile eine offene Ausleihe der Übergabe nennt („Wähle mindestens eine Zeile.“), `returned_on` vor der Ausgabe oder in der Zukunft liegt, `quantity` die ausgegebenen Einheiten übersteigt, ein `condition` unbekannt ist (nur Werte von [`Condition`](modelle.md#condition) oder ihre deutsche Bedeutung) oder `lines` leer ist bzw. über 500 Zeilen hat. `errors` nennt das Feld, in einer Zeile mit ihrer Stelle in der Liste (`lines.1.quantity`)

### GET /api/v1/g/{slug}/loans/{loan_id}/slip

Zeichnet den Leihschein bzw. Ausgabeschein für den Empfänger. Er listet alle offenen Ausleihen derselben Art, die am selben Tag von derselben Person an denselben Empfänger gingen (Teile eines Satzes, Ausgabe per Scan), mit Gruppe (Logo nur PNG, JPEG oder WebP), Empfänger, Kontakt, Ausgabedatum, Ausgebendem, der Liste (Bezeichnung, Zustand bei Ausgabe, Rückgabe; bei Gegenständen des Inventars darunter klein Hersteller und Modell, Seriennummer bzw. Größe, soweit eingetragen, nie Kaufdaten), Notizen, den Leihbedingungen der beteiligten Bereiche (siehe [Leihbedingungen](#leihbedingungen), klein gesetzt, bei Bedarf auf weiteren Seiten, nie gekürzt), bei eingeschalteten Unterschriftszeilen einer Empfangsbestätigung mit Zeilen zum Unterschreiben (siehe [Unterschriften auf dem Schein](#unterschriften-auf-dem-schein)) und einem QR-Code mit der Adresse der Rücknahme im Web (`<BASE_URL>/g/<slug>/loans/<loan_id>/handover`). Der Schein wird bei jedem Aufruf neu gezeichnet und nie gespeichert.

- **Rolle:** Mitglied mit der Berechtigung der Art (für Noten `noten.ausleihen`, für Gegenstände `inventar.ausgeben`). **Modul:** Kern.
- **Antwort `200`:** das PDF (`application/pdf`), `Content-Disposition: inline`, `Cache-Control: private, no-store`
- **Fehler:** `404` (Ausleihe unbekannt oder einer fremden Gruppe, Aufrufer kein Mitglied), `403` ohne Recht der Art, `409` bei einer bereits zurückgenommenen Ausleihe, `429` über der Grenze `slips` (30 je 60 Sekunden und Benutzer)

### GET /api/v1/g/{slug}/loans/{loan_id}/receipt

Zeichnet den Rücknahmebeleg einer zurückgenommenen Ausleihe. Er listet alle Ausleihen derselben Übergabe (wie beim Schein: dieselbe Art, derselbe Tag, derselbe Empfänger, dieselbe ausgebende Person), die am selben Tag von derselben Person zurückgenommen wurden, die angefragte zuerst. Darauf stehen Gruppe (Logo nur PNG, JPEG oder WebP), Empfänger, Kontakt, Ausgabe- und Rückgabedatum, wer zurückgenommen hat, ob alles zurück ist, die Liste mit Zustand bei Ausgabe und bei Rückgabe (bei Gegenständen des Inventars darunter klein Hersteller und Modell, Seriennummer bzw. Größe, nie Kaufdaten), unter „Noch nicht zurück“ die Gegenstände derselben Übergabe, die noch offen sind (mit geplanter Rückgabe, Stand beim Abruf), und die Notizen. Sind die Unterschriftszeilen der Gruppe eingeschaltet (siehe [Unterschriften auf dem Schein](#unterschriften-auf-dem-schein)), folgt eine Rückgabebestätigung mit Zeilen für „Ort, Datum“, „Unterschrift Rückgebender“ und „Unterschrift Zurücknehmender“, ohne Zeile für Erziehungsberechtigte. Leihbedingungen und QR-Code stehen nicht darauf. Der Beleg wird bei jedem Aufruf neu gezeichnet und nie gespeichert.

- **Rolle:** Mitglied mit der Berechtigung der Art (für Noten `noten.ausleihen`, für Gegenstände `inventar.ausgeben`). **Modul:** Kern.
- **Antwort `200`:** das PDF (`application/pdf`), `Content-Disposition: inline` mit dem Dateinamen `Rücknahmebeleg-<Rückgabedatum>.pdf` (als `filename*`), `Cache-Control: private, no-store`
- **Fehler:** `404` (Ausleihe unbekannt oder einer fremden Gruppe, auch einer Partnergruppe, Aufrufer kein Mitglied), `403` ohne Recht der Art, `409` bei einer noch offenen Ausleihe, `429` über der Grenze `slips` (mit den Scheinen geteilt, 30 je 60 Sekunden und Benutzer)

### Leihbedingungen

Jede Gruppe kann je Bereich einen eigenen Text mit Leihbedingungen hinterlegen, den der Leih- bzw. Ausgabeschein unter der Liste druckt. Die Bereiche kommen aus den eingeschalteten Modulen: `noten` (Notensätze, Recht `noten.schreiben`) und je Bereich des Inventars `inventar.<bereich>` (`inventar.instrument`, `inventar.clothing`, `inventar.office`, `inventar.technology`, `inventar.event`, `inventar.other`, Recht `inventar.schreiben`). Der Vorstand hat alle Rechte. Der Text ist schlichter Text ohne HTML: Leerzeilen trennen Absätze, einfache Zeilenumbrüche bleiben, eine Zeile, die mit `# ` beginnt, ist eine Überschrift. Ein leerer Text heißt: keine Bedingungen. Tutti liefert keinen Mustertext, den Inhalt verantwortet der Verein. Auf einem Schein stehen die Texte aller Bereiche seiner Objekte, jeder einmal; die Texte der ausleihenden Gruppe gelten, auch für freigegebene Gegenstände.

### GET /api/v1/g/{slug}/loan-terms

Listet alle Bereiche der eingeschalteten Module mit ihrem Text, auch die ohne Text. Mitglieder lesen sie, weil die Bedingungen sie betreffen.

- **Rolle:** Mitglied. **Modul:** Kern (Bereiche nur aus eingeschalteten Modulen; ohne solche ist die Liste leer).
- **Antwort `200`:** Liste von [`LoanTermsOut`](modelle.md#loantermsout), Noten vor den Bereichen des Inventars, diese in der Reihenfolge der Bereiche

### PUT /api/v1/g/{slug}/loan-terms/{scope}

Ersetzt den Text eines Bereichs. Leerraum am Anfang, am Ende und am Zeilenende fällt weg, Zeilenumbrüche werden zu `\n`, mehr als eine Leerzeile wird zu einer. Ein leerer Text löscht die Bedingungen, der Schein sieht dann aus wie ohne. Ein schreibgeschütztes Konto lehnt mit `403` ab.

- **Rolle:** Mitglied mit dem Recht des Bereichs (`noten.schreiben` für `noten`, `inventar.schreiben` für `inventar.<bereich>`). **Modul:** Kern, der Bereich muss zu einem eingeschalteten Modul gehören.
- **Pfad:** `scope` Schlüssel des Bereichs, zum Beispiel `inventar.clothing`
- **Body:** [`LoanTermsIn`](modelle.md#loantermsin)
- **Antwort `200`:** [`LoanTermsOut`](modelle.md#loantermsout) mit dem gespeicherten Text (leer und `updated_at` `null` nach dem Löschen)
- **Fehler:** `404` für einen unbekannten Bereich oder einen Bereich eines ausgeschalteten Moduls, `403` ohne das Recht des Bereichs (auch bei zu langem Text, das Recht wird zuerst geprüft), `422`, wenn der Text nach dem Kürzen länger als 20.000 Zeichen oder schon gesendet länger als 80.000 Zeichen ist

### GET /api/v1/g/{slug}/shops

Liest die Shop-Liste der Gruppe (#490). Der Shop in den Kaufdaten eines Notensatzes und eines Gegenstands wird aus dieser einen Liste gewählt, sie gilt für alle Module. Die Liste ist geschlossen: Ein Shop, der nicht darin steht, wird abgelehnt (`422` bei `purchase.purchase_shop`), außer er ist der Shop, den das Objekt schon hatte (alte Werte bleiben, bis jemand sie ändert). Importe (Excel, Bestandsimport der Noten, Kontoimport) lehnen nie ab, sie tragen unbekannte Shops in die Liste ein. Wer einen Shop aus der Liste entfernt, ändert damit kein Objekt.

- **Rolle:** Mitglied. **Modul:** Kern.
- **Antwort `200`:** [`ShopsOut`](modelle.md#shopsout), die Shops in ihrer Reihenfolge, leer ohne Liste

### PUT /api/v1/g/{slug}/shops

Ersetzt die Shop-Liste. Leerzeichen am Rand fallen weg, mehrfache Leerzeichen werden eins, ein Wert, der sich nur in der Groß- und Kleinschreibung unterscheidet, zählt einmal (die erste Schreibweise gilt). Eine leere Liste löscht die Liste. Ein schreibgeschütztes Konto lehnt mit `403` ab.

- **Rolle:** Mitglied mit `noten.schreiben` oder `inventar.schreiben`, je nachdem, welche Module die Gruppe eingeschaltet hat. **Modul:** Kern.
- **Body:** [`ShopsIn`](modelle.md#shopsin)
- **Antwort `200`:** [`ShopsOut`](modelle.md#shopsout) mit der gespeicherten Liste
- **Fehler:** `403` ohne das Recht, `422` bei einem Wert über 200 Zeichen oder mehr als 200 Shops

### GET /api/v1/g/{slug}/addresses

Listet das Adressbuch der Gruppe nach Name: andere Vereine, Firmen und Stellen, an die sie schreibt. Ausschuss und Buchhaltung teilen es sich (#1435); es ist da, solange die Gruppe mindestens eines der beiden Module eingeschaltet hat, und ein Recht zählt nur, solange sein Modul an ist. Die Kontakte der Organisation sind eine eigene Liste.

- **Rolle:** Mitglied mit `ausschuss.lesen` oder `buchhaltung.buchen`. **Modul:** Kern.
- **Parameter:** `q` (Text, nein): Text in Name, Ansprechperson, Anschrift oder E-Mail-Adresse.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`AddressPage`](modelle.md#addresspage)
- **Fehler:** `403` ohne das Recht, `404` wenn beide Module aus sind, oder bei fremder Gruppe, `422` bei einem ungültigen Parameter.

### POST /api/v1/g/{slug}/addresses

Legt einen Eintrag im Adressbuch an, höchstens 1000 je Gruppe.

- **Rolle:** Mitglied mit `ausschuss.lesen` und `ausschuss.schreiben` oder mit `buchhaltung.buchen`. **Modul:** Kern.
- **Body:** [`AddressInput`](modelle.md#addressinput)
- **Antwort `201`:** [`AddressOut`](modelle.md#addressout)
- **Fehler:** `403` ohne das Recht, `404`, wenn beide Module aus sind, `422` bei einer verletzten Regel: mehr als sechs Zeilen Anschrift, keine E-Mail-Adresse, zu viele Einträge.

### PATCH /api/v1/g/{slug}/addresses/{address_id}

Ändert einen Eintrag; nur gesendete Felder ändern sich, `null` leert alle außer `name`. Entwürfe von Schreiben an diesen Eintrag folgen, verschickte Schreiben bleiben, wie sie waren.

- **Rolle:** Mitglied mit `ausschuss.lesen` und `ausschuss.schreiben` oder mit `buchhaltung.buchen`. **Modul:** Kern.
- **Body:** [`AddressPatch`](modelle.md#addresspatch)
- **Antwort `200`:** [`AddressOut`](modelle.md#addressout)
- **Fehler:** `403` ohne das Recht, `404` für einen unbekannten oder fremden Eintrag, `422` bei einer verletzten Regel.

### DELETE /api/v1/g/{slug}/addresses/{address_id}

Löscht einen Eintrag. Schreiben behalten die Anschrift, die sie bekommen haben.

- **Rolle:** Mitglied mit `ausschuss.lesen` und `ausschuss.schreiben` oder mit `buchhaltung.buchen`. **Modul:** Kern.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne das Recht, `404` für einen unbekannten oder fremden Eintrag.

### Unterschriften auf dem Schein

Eine Gruppe kann ihren Leih- und Ausgabeschein mit Zeilen zum Unterschreiben drucken lassen (#420), Standard ist aus. Dann steht nach den Leihbedingungen eine Empfangsbestätigung: „Mit meiner Unterschrift bestätige ich, die oben aufgeführten Gegenstände (bzw. Notensätze) erhalten zu haben.“, mit Leihbedingungen auf dem Schein „… erhalten und die Leihbedingungen zur Kenntnis genommen zu haben.“ Darunter Zeilen für „Ort, Datum“, „Unterschrift Empfänger“ und „Unterschrift Ausgebender“, mit `guardian_line` zusätzlich „Unterschrift Erziehungsberechtigte/r (bei Minderjährigen)“. Tutti speichert kein Geburtsdatum, diese Zeile steht deshalb auf jedem Schein, solange sie eingeschaltet ist, und nur zusammen mit den anderen Zeilen. Der Block steht immer ganz auf einer Seite. Der unterschriebene Schein wird nicht in Tutti gespeichert.

### GET /api/v1/g/{slug}/slip-settings

Liest, ob der Schein der Gruppe Unterschriftszeilen druckt.

- **Rolle:** Mitglied. **Modul:** Kern.
- **Antwort `200`:** [`SlipSettingsOut`](modelle.md#slipsettingsout)
- **Fehler:** `404`, wenn der Aufrufer kein Mitglied ist

### PUT /api/v1/g/{slug}/slip-settings

Setzt beide Schalter. `guardian_line` wird gespeichert wie gesendet, auch wenn `signatures` aus ist; gedruckt wird die Zeile erst, wenn auch `signatures` an ist (`guardian_line_printed`). Ein schreibgeschütztes Konto lehnt mit `403` ab.

- **Rolle:** Gruppenverwalter (Berechtigung `gruppe.verwalten`, Vorstand) oder wer das Schreibrecht eines eingeschalteten Moduls mit Leihbedingungen hat (`noten.schreiben`, `inventar.schreiben`, #666; die Einstellung gilt für die ganze Gruppe). **Modul:** Kern.
- **Body:** [`SlipSettingsIn`](modelle.md#slipsettingsin)
- **Antwort `200`:** [`SlipSettingsOut`](modelle.md#slipsettingsout) mit den gespeicherten Werten
- **Fehler:** `404`, wenn der Aufrufer kein Mitglied ist, `403` ohne die Berechtigung oder im schreibgeschützten Konto, `422`, wenn ein Feld fehlt oder kein Wahrheitswert ist

### PUT /api/v1/g/{slug}/modules/order

Setzt die Reihenfolge der Module der Gruppe (#738), wie in der Verwaltung im Web. Sie gilt für Seitenleiste, Startseite, Verwaltungsmenüs und Statistik. Apps lesen sie aus `modules` in `GET /me` (Anzeigereihenfolge der eingeschalteten Module).

- **Rolle:** Gruppenverwalter (Berechtigung `gruppe.verwalten`). **Modul:** Kern.
- **Body:** [`ModuleOrderIn`](modelle.md#moduleorderin). Schlüssel ausgeschalteter Module sind erlaubt, die Reihenfolge bleibt, solange ein Modul aus ist. Nicht genannte Module folgen in der Standardreihenfolge.
- **Antwort `200`:** [`ModuleOrderOut`](modelle.md#moduleorderout): die eingeschalteten Module in der neuen Anzeigereihenfolge.
- **Fehler:** `401`, `403` ohne die Berechtigung oder im schreibgeschützten Konto, `404` ohne Zugang zur Gruppe, `422` bei einem unbekannten oder doppelten Schlüssel oder mehr Einträgen, als es Module gibt; gespeichert wird dann nichts. `errors` nennt die Stelle in der Liste (`modules.1`), bei zu vielen Einträgen `modules`.

### DELETE /api/v1/g/{slug}/modules/order

Setzt die Reihenfolge der Module der Gruppe auf den Standard zurück (#738).

- **Rolle:** Gruppenverwalter (Berechtigung `gruppe.verwalten`). **Modul:** Kern.
- **Antwort `200`:** [`ModuleOrderOut`](modelle.md#moduleorderout) in der Standardreihenfolge. Ohne gespeicherte Reihenfolge ändert sich nichts.
- **Fehler:** `401`, `403`, `404` wie bei `PUT`.

### GET /api/v1/g/{slug}/settings

Liest die Einstellungen der Gruppe wie unter Verwaltung → Allgemein (#918): Name, Kurzname, Druckdesign, jedes Modul mit seinem Zustand, Logo und Schmuckschrift.

- **Rolle:** Gruppenverwalter (Berechtigung `gruppe.verwalten`). **Modul:** Kern.
- **Antwort `200`:** [`GroupSettingsOut`](modelle.md#groupsettingsout).
- **Fehler:** `401`, `403` ohne die Berechtigung, `404` ohne Zugang zur Gruppe.

### PUT /api/v1/g/{slug}/settings

Speichert Name und Druckdesign der Gruppe (#918).

- **Rolle:** Gruppenverwalter. **Modul:** Kern.
- **Body:** [`GroupSettingsIn`](modelle.md#groupsettingsin), alle Felder sind Pflicht.
- **Antwort `200`:** [`GroupSettingsOut`](modelle.md#groupsettingsout) mit den gespeicherten Werten.
- **Fehler:** `401`, `403` ohne die Berechtigung oder im schreibgeschützten Konto, `404`, `422` bei leerem Namen, einer Farbe ohne die Form `#rrggbb` oder einer unbekannten Schrift; gespeichert wird dann nichts. `errors` nennt das erste falsche Feld.

### PUT /api/v1/g/{slug}/settings/slug

Ändert den Kurznamen der Gruppe (#830, #918). Die alte Adresse leitet weiter. Danach gelten alle Pfade der Gruppe unter dem neuen `slug` aus der Antwort.

- **Rolle:** Gruppenverwalter. **Modul:** Kern.
- **Body:** [`GroupSlugIn`](modelle.md#groupslugin), normalisiert wie beim Anlegen.
- **Antwort `200`:** [`GroupSettingsOut`](modelle.md#groupsettingsout) mit dem neuen `slug`.
- **Fehler:** `401`, `403`, `404`, `422`, wenn kein Buchstabe oder keine Ziffer übrig bleibt, `409`, wenn eine andere Gruppe den Namen oder ihn als alte Adresse hat.

### PUT /api/v1/g/{slug}/settings/modules

Schaltet die Module der Gruppe ein oder aus (#918). Ausgeschaltet wird nur die Sichtbarkeit, die Daten bleiben. Die Reihenfolge setzt `PUT /g/{slug}/modules/order`.

- **Rolle:** Gruppenverwalter. **Modul:** Kern.
- **Body:** [`GroupModulesIn`](modelle.md#groupmodulesin): die Schlüssel der Module, die danach an sind.
- **Antwort `200`:** [`GroupSettingsOut`](modelle.md#groupsettingsout), `modules` zeigt den neuen Zustand.
- **Fehler:** `401`, `403` für ein neu angefordertes Modul, das das Kontingentprofil des Kontos nicht enthält (`available` ist dort `false`; ein schon eingeschaltetes, nicht mehr enthaltenes Modul wird still ausgeschaltet, das Inventar erst, wenn keine andere Gruppe mehr freigegebene Gegenstände ausgegeben hat, bis dahin bleibt es an und steht weiter in `modules`) und, nur über den MCP-Server (KI-Assistent, #1078), für ein Modul, das im Konto nur eine Gruppe führen darf (Buchhaltung), solange es noch keine führt, `404`, `409` für ein Modul, das eine andere Gruppe des Kontos führt (`leading_group` nennt sie, #691), `409` mit `already_lent` beim Ausschalten des Inventars, solange eine andere Gruppe freigegebene Gegenstände ausgegeben hat (#1110, `message` nennt nur die Anzahl), `409` mit `conflict`, wenn die Gruppe gerade in ein anderes Konto umgezogen ist, `422` bei einem unbekannten Schlüssel; gespeichert wird dann nichts.

### PUT /api/v1/g/{slug}/settings/logo

Ersetzt das Logo der Gruppe (#918), das alte wird gelöscht. Die Prüfung ist die der Verwaltung im Web.

- **Rolle:** Gruppenverwalter. **Modul:** Kern.
- **Body:** `multipart/form-data` mit der Datei im Feld `file`: PNG, JPEG, WebP oder SVG bis 2 MB.
- **Antwort `200`:** [`GroupSettingsOut`](modelle.md#groupsettingsout).
- **Fehler:** `401`, `403`, `404`, `409` mit `quota_exceeded`, wenn der Speicher des Kontos voll ist, `422` bei einer zu großen oder keiner unterstützten Bilddatei.

### DELETE /api/v1/g/{slug}/settings/logo

Entfernt das Logo der Gruppe (#918).

- **Rolle:** Gruppenverwalter. **Modul:** Kern.
- **Antwort `200`:** [`GroupSettingsOut`](modelle.md#groupsettingsout). Ohne Logo ändert sich nichts.
- **Fehler:** `401`, `403`, `404` wie bei `PUT`.

### PUT /api/v1/g/{slug}/settings/heading-font

Ersetzt die Schmuckschrift für Überschriften im Druck (#918). Die Datei wird geprüft und als WOFF2 neu geschrieben, die Datei des Clients bleibt nicht erhalten.

- **Rolle:** Gruppenverwalter. **Modul:** Kern.
- **Body:** `multipart/form-data` mit der Datei im Feld `file`: WOFF2, WOFF, TTF oder OTF bis 2 MB.
- **Antwort `200`:** [`GroupSettingsOut`](modelle.md#groupsettingsout), `heading_font_name` nennt die Schrift.
- **Fehler:** `401`, `403`, `404`, `409` mit `quota_exceeded` bei vollem Speicher, `422`, wenn die Datei keine brauchbare Schrift ist (auch bei einer Lizenz, die das Einbetten verbietet).

### DELETE /api/v1/g/{slug}/settings/heading-font

Entfernt die Schmuckschrift, der Druck nutzt für Überschriften wieder die Druckschrift (#918).

- **Rolle:** Gruppenverwalter. **Modul:** Kern.
- **Antwort `200`:** [`GroupSettingsOut`](modelle.md#groupsettingsout).
- **Fehler:** `401`, `403`, `404` wie bei `PUT`.

### Kontingent

Ein Konto kann Grenzen haben (Speicher, Mitglieder, Gruppen, Importseiten und Seiten der Bildanalyse je Monat). Die Grenzen gelten nur, wenn der Betreiber sie eingeschaltet hat (`QUOTAS_ENABLED`), die Zähler laufen immer. Ab 80 Prozent steht `level` auf `warning`, bei 100 Prozent auf `full`: Dann lehnt der Server neue Uploads und Importe mit `409` und dem Fehlercode `quota_exceeded` ab (siehe [README, Fehler](README.md#fehler)). Lesen, Löschen und Export gehen weiter, Mitglieder, die schon drin sind, sperrt keine Grenze aus.

### GET /api/v1/g/{slug}/usage

Zeigt den Verbrauch des Kontos der Gruppe, damit die App vor dem Erreichen der Grenze warnen kann. Gezählt wird für das ganze Konto.

- **Rolle:** Gruppenverwalter (Berechtigung `gruppe.verwalten`). **Modul:** Kern.
- **Antwort `200`:** Liste von [`UsageOut`](modelle.md#usageout), ein Eintrag je Zähler
- **Fehler:** `403` ohne die Berechtigung

### Statistik

Die Statistik zählt nur: Bestand, Nutzung, Downloads und Importe je Gruppe. Wer was geladen hat, speichert Tutti nicht. „Aktiv“ stammt aus dem letzten Nutzungstag je Mitglied, auf den Tag genau; er wird höchstens einmal am Tag gesetzt, nie ausgegeben und mit der Mitgliedschaft gelöscht. Als Download zählt der Abruf einer Stimme als Datei (kein bloßes Ansehen im Browser). Die Werte werden täglich erneuert und sind höchstens einen Tag alt. Tage rechnen in UTC. Die Seiten und die API lesen nur diese Tabelle.

### GET /api/v1/g/{slug}/stats

Die Statistik der Gruppe.

- **Rolle:** Gruppenverwalter (Berechtigung `gruppe.verwalten`) oder wer in mindestens einem eingeschalteten Modul ein Schreibrecht hat (jedes Recht des Moduls außer Leserecht, Rechten der Standardrolle Mitglied und rein persönlichen Rechten wie `inventar.eigene`, #666). **Modul:** Kern.
- **Antwort `200`:** [`StatsOut`](modelle.md#statsout). Vor der ersten Nacht ist `snapshot_day` `null` und die Werte sind leer. `modules` enthält Kennzahlen der eingeschalteten Module, die welche anmelden (derzeit melden `noten`, `inventar`, `organisation` und `ausschuss` welche an, siehe [Kennzahlen des Moduls noten](#kennzahlen-des-moduls-noten), [Kennzahlen des Moduls inventar](#kennzahlen-des-moduls-inventar), [Kennzahlen des Moduls organisation](#kennzahlen-des-moduls-organisation) und [Kennzahlen des Moduls ausschuss](#kennzahlen-des-moduls-ausschuss)); `current` und `last_30_days` bleiben die Kernkennzahlen. Wer die Gruppe nicht verwaltet, bekommt nur die Zahlen der Module, in denen er schreiben darf: `modules` ohne die anderen, Bestand und Downloads der Noten (`sets_*`, `parts`, `storage_bytes`, `setlists`, `downloads`, `top_score_sets`) nur mit einem Schreibrecht im Modul `noten`, die `import_*`-Zahlen nur mit einem im Modul `import`; Mitglieder- und Aktivitätszahlen bekommen alle.
- **Fehler:** `403` ohne die Berechtigung (Mitglieder und reine Leser)

#### Kennzahlen des Moduls noten

In `modules` der Statistik meldet `noten` (Art `snapshot`, außer wo „zählend“ steht, das sind Summen der letzten 30 Tage):

| Schlüssel | Bedeutung |
|---|---|
| `noten.loans_open` | Notensätze, die gerade ausgeliehen sind |
| `noten.loans_overdue` | davon überfällige |
| `noten.loans_out` | Ausleihen (zählend) |
| `noten.loans_returned` | Rückgaben (zählend) |
| `noten.purchase_cost_year` | Ausgaben für Noten im laufenden Jahr, Euro, gerundet |
| `noten.with_purchase` | Notensätze mit Kaufdaten |
| `noten.without_purchase` | Notensätze ohne Kaufdaten |
| `noten.link_opens` | Aufrufe über QR-Code (zählend): Abrufe von `GET /links/{code}` und der Seite `/l/{code}`, nicht das Zeichnen des QR-Codes |

#### Kennzahlen des Moduls inventar

In `modules` der Statistik meldet `inventar` (Art `snapshot`, außer wo „zählend“ steht, das sind Summen der letzten 30 Tage). Gezählt werden nur die eigenen Gegenstände der Gruppe, ein Eintrag mit Menge (20 Stühle) zählt als ein Gegenstand. Freigegebene Gegenstände anderer Gruppen zählen bei ihrer primären Gruppe und hier nur als `inventar.items_shared`. Importe zählen nicht als neu aufgenommen. Die Bereiche sind fest (`<bereich>` ist `instrument`, `clothing`, `office`, `technology`, `event` oder `other`), die Schlüssel enthalten keine Namen, die eine Gruppe vergeben hat. Ist das Modul ausgeschaltet, fehlt es in `modules`.

| Schlüssel | Bedeutung |
|---|---|
| `inventar.items_total` | Gegenstände in Benutzung (nicht ausgesondert) |
| `inventar.items_<bereich>` | Gegenstände in Benutzung im Bereich |
| `inventar.items_available` | Gegenstände in Benutzung, die weder ausgegeben noch in Reparatur sind |
| `inventar.items_issued` | eigene Gegenstände, die gerade ausgegeben sind (in Reparatur: `inventar.repairs_open`) |
| `inventar.items_retired_total` | ausgesonderte Gegenstände insgesamt |
| `inventar.items_shared` | Gegenstände anderer Gruppen, die für diese Gruppe freigegeben sind |
| `inventar.items_with_photos` | Gegenstände in Benutzung mit mindestens einem Foto |
| `inventar.value_purchase` | Summe der Anschaffungspreise der Gegenstände in Benutzung, ganze Euro |
| `inventar.value_<bereich>` | dasselbe je Bereich, ganze Euro |
| `inventar.value_replacement` | Summe der Wiederbeschaffungswerte, ganze Euro |
| `inventar.items_added` | neu aufgenommene Gegenstände (zählend) |
| `inventar.items_retired` | ausgesonderte Gegenstände (zählend) |
| `inventar.loans_open` | ausgegebene Gegenstände (auch freigegebene, die die Gruppe ausgegeben hat) |
| `inventar.loans_overdue` | davon überfällige |
| `inventar.loans_out` | Ausgaben (zählend) |
| `inventar.loans_returned` | Rückgaben (zählend) |
| `inventar.checks_overdue` | überfällige Prüfungen |
| `inventar.checks_due` | fällige Prüfungen |
| `inventar.repairs_open` | Gegenstände in Reparatur |
| `inventar.counts_open` | offene Inventuren |
| `inventar.counts_finished_year` | im laufenden Jahr abgeschlossene Inventuren |
| `inventar.count_missing` | Gegenstände, die die letzte Inventur des Jahres nicht gefunden hat |
| `inventar.sizes_free` | freie Bekleidungsteile (weder ausgegeben noch in Reparatur, Bestände mit ihrer Menge) |
| `inventar.link_opens` | Aufrufe über QR-Code (zählend) |

#### Kennzahlen des Moduls organisation

In `modules` der Statistik meldet `organisation` (#450, alle Art `snapshot`). Gezählt werden nur Projekte, Aufgaben und Meilensteine, nie Personen: Wer eine Aufgabe trägt oder erledigt hat, steht in keiner Kennzahl. Offene und überfällige Aufgaben und kommende Meilensteine zählen nur in Projekten, die nicht abgeschlossen oder abgesagt sind; entfallene Aufgaben zählen nie. Ist das Modul ausgeschaltet, fehlt es in `modules`.

| Schlüssel | Bedeutung |
|---|---|
| `organisation.projects_open` | laufende und geplante Projekte (Entwurf, in Planung, läuft) |
| `organisation.projects_done_year` | im laufenden Jahr abgeschlossene Projekte (ohne abgesagte) |
| `organisation.tasks_open` | offene Aufgaben (offen oder in Arbeit) |
| `organisation.tasks_overdue` | davon überfällige (Fälligkeit vor heute) |
| `organisation.milestones_next` | nicht erreichte Meilensteine von heute bis in 30 Tagen |
| `organisation.tasks_done_month` | im laufenden Monat erledigte Aufgaben |

#### Kennzahlen des Moduls mitglieder

In `modules` der Statistik meldet `mitglieder` (#725, alle Art `snapshot`). Gezählt werden nur Personen der Kartei, nie ihre Daten: Kein Name, kein Geburtsdatum steht in einer Kennzahl. Als Mitglied zählt eine Person mit einem laufenden Status, dessen Bedeutung nicht `external`, `guest`, `helper`, `left` oder `deceased` ist (sein Name spielt keine Rolle, #1066). Alle Gruppen eines Vereins mit eingeschaltetem Modul melden dieselbe Kartei. Ist das Modul ausgeschaltet, fehlt es in `modules`.

| Schlüssel | Bedeutung |
|---|---|
| `mitglieder.members` | Mitglieder heute |
| `mitglieder.active` | davon mit einem Status der Bedeutung `active` |
| `mitglieder.joined_year` | Personen, deren erster Mitgliedschaftsstatus im laufenden Jahr beginnt |
| `mitglieder.left_year` | Personen mit einem Status der Bedeutung `left` oder `deceased`, der im laufenden Jahr beginnt |
| `mitglieder.average_age` | Durchschnittsalter der Mitglieder mit Geburtsdatum in ganzen Jahren, 0 bei weniger als drei Geburtsdaten |

#### Kennzahlen des Moduls ausschuss

In `modules` der Statistik meldet `ausschuss` (#600, alle Art `snapshot`). Gezählt werden nur Sitzungen, Aufgaben und Beschlüsse, nie Personen: Wer eine Aufgabe trägt oder wie jemand abgestimmt hat, steht in keiner Kennzahl. Vertrauliches zählt nicht mit: Aufgaben und Beschlüsse vertraulicher Punkte fehlen für alle. Abgesagte Sitzungen zählen nie. Ist das Modul ausgeschaltet, fehlt es in `modules`.

| Schlüssel | Bedeutung |
|---|---|
| `ausschuss.meetings_year` | Sitzungen im laufenden Jahr (ohne abgesagte) |
| `ausschuss.tasks_open` | offene Aufgaben aus Sitzungen (offen oder in Arbeit) |
| `ausschuss.tasks_overdue` | davon überfällige (Frist vor heute) |
| `ausschuss.decisions_year` | Beschlüsse im laufenden Jahr |

### GET /api/v1/accounts/{account_id}/stats

Die Statistik aller Gruppen eines Kontos und der Verlauf der letzten 90 Tage gegen das Kontingent.

- **Rolle:** Konto-Besitzer. **Modul:** Kern.
- **Antwort `200`:** [`AccountStatsOut`](modelle.md#accountstatsout). Die eingebettete Statistik je Gruppe enthält wie oben `modules`.
- **Fehler:** `404` für ein Konto, dessen Besitzer man nicht ist

### GET /api/v1/g/{slug}/accounting-status

Sagt, was in der Buchhaltung des Vereins aus Käufen, Reparaturen und Kassenabrechnungen der Gruppe geworden ist (#697, #698). Die Gruppe muss nicht die sein, die die Bücher führt. Wer den Kauf bearbeiten darf, sieht den Stand; Nummer, Ids, Grund und Link kommen nur mit `buchhaltung.lesen` in der führenden Gruppe.

**Brechende Änderung (#1285):** `source_id` heißt `source_ids`.

- **Rolle:** Mitglied mit `noten.schreiben` (für `noten.score_set`) `inventar.schreiben` (für `inventar.item` und `inventar.maintenance`) oder `organisation.kasse` (für `organisation.cash_register`). **Modul:** das der Art (`noten`, `inventar` oder `organisation`), nicht `buchhaltung`.
- **Parameter:** `kind` ([`SourceKind`](modelle.md#sourcekind), Pflicht), `source_ids` (UUID, Pflicht, mehrfach möglich, höchstens 200).
- **Antwort `200`:** [`AccountingStatusOut`](modelle.md#accountingstatusout). Objekte, die die Gruppe nicht hat, fehlen. Führt der Verein keine Bücher, ist `keeps_books` `false`.
- **Fehler:** `403` ohne das Recht der Art, `404` bei ausgeschaltetem Modul der Art, `422` bei unbekannter Art, ohne oder mit mehr als 200 Ids.

### Rollen und Rechte der Gruppe

Die Endpunkte dieses Abschnitts braucht, wer die Rollen der Gruppe pflegt: Sie verlangen die Berechtigung `gruppe.rollen` („Besitzer“). Wer sie nicht hat, bekommt `403`. Die Berechtigungen des Benutzers stehen in `GET /me` (`groups[].permissions`). Die Standardrollen `member`, `board`, `committee`, `editor`, `inventar` und `organisation` verwaltet die App, sie lassen sich weder ändern noch löschen (`409`). Die Gruppe behält immer mindestens einen Besitzer: Eine Änderung, nach der niemand mehr `gruppe.rollen` hätte, lehnt der Server mit `409` ab. Jede Änderung steht im Änderungsprotokoll.

### GET /api/v1/g/{slug}/permissions

Listet die Berechtigungen, die eine Rolle der Gruppe vergeben kann: die des Kerns und die der eingeschalteten Module.

- **Rolle:** Besitzer. **Modul:** Kern.
- **Antwort `200`:** Liste von [`PermissionOut`](modelle.md#permissionout)

### GET /api/v1/g/{slug}/roles

Listet die Rollen der Gruppe, Standardrollen zuerst, dann die eigenen nach Name.

- **Rolle:** Besitzer. **Modul:** Kern.
- **Antwort `200`:** Liste von [`RoleOut`](modelle.md#roleout)

### POST /api/v1/g/{slug}/roles

Legt eine eigene Rolle an.

- **Rolle:** Besitzer. **Modul:** Kern.
- **Body:** [`RoleInput`](modelle.md#roleinput). Der Name darf nicht leer und höchstens 60 Zeichen lang sein, Groß- und Kleinschreibung zählt beim Vergleich nicht.
- **Antwort `201`:** [`RoleOut`](modelle.md#roleout)
- **Fehler:** `403` immer für einen Aufruf über den MCP-Server (KI-Assistent, #865: Rollen und Rechte ändert eine Person), `422` bei leerem oder zu langem Namen oder unbekannter Berechtigung, `409`, wenn es den Namen in der Gruppe schon gibt. `errors` nennt `name` oder die Stelle der Berechtigung (`permissions.1`)

### PUT /api/v1/g/{slug}/roles/{role_id}

Benennt eine eigene Rolle um und ersetzt ihre Berechtigungen.

- **Rolle:** Besitzer. **Modul:** Kern.
- **Body:** [`RoleInput`](modelle.md#roleinput)
- **Antwort `200`:** [`RoleOut`](modelle.md#roleout)
- **Fehler:** `403` immer für einen Aufruf über den MCP-Server (KI-Assistent, #865), `422` wie beim Anlegen, `404` bei einer Rolle einer fremden Gruppe, `409` bei einer Standardrolle, bei doppeltem Namen oder wenn die Gruppe danach keinen Besitzer mehr hätte

### DELETE /api/v1/g/{slug}/roles/{role_id}

Löscht eine eigene Rolle, die kein Mitglied trägt.

- **Rolle:** Besitzer. **Modul:** Kern.
- **Antwort `204`** ohne Inhalt
- **Fehler:** `403` immer für einen Aufruf über den MCP-Server (KI-Assistent, #865), `404`, `409` bei einer Standardrolle oder einer Rolle, die noch Mitgliedern zugewiesen ist

### GET /api/v1/g/{slug}/roles/log

Das Änderungsprotokoll: wer wann welche Rolle oder Zuweisung geändert hat.

- **Rolle:** Besitzer. **Modul:** Kern.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`RoleLogPage`](modelle.md#rolelogpage), der neueste Eintrag zuerst

### GET /api/v1/g/{slug}/change-log

Die Änderungen aller Module der Gruppe in einer Liste (#1458): wer hat wann was geändert. Ein Eintrag erscheint nur, wenn der Aufrufer den Verlauf seines Objekts lesen darf, `total` zählt nur diese. Von Objekten des ganzen Vereins (Mitgliederkartei, Buchhaltung) stehen die Änderungen da, die in dieser Gruppe gemacht wurden. Was keinem Modul gehört, hat als `module` den Schlüssel `gruppe`: `gruppe.settings` (Einstellungen, Wertelisten, Leihbedingungen), `gruppe.address` (Adressbuch) und `gruppe.role` (dieselben Einträge wie [`GET …/roles/log`](#get-apiv1gslugroleslog), hier ist `object_id` die Id des Eintrags).

- **Rolle:** Mitglied mit `gruppe.protokoll`. **Modul:** Kern.
- **Query-Parameter**, alle frei kombinierbar; ein unbekannter oder für den Aufrufer nicht sichtbarer Wert ergibt eine leere Liste:
  - `starts_on`, `ends_on`: erster und letzter Tag (`JJJJ-MM-TT`)
  - `person`: Id eines Benutzers, `name:<Name>` für jemanden, dessen Konto gelöscht ist, `none` für Einträge ohne Person
  - `module`: Schlüssel eines Moduls
  - `kind`: Art des Objekts, zum Beispiel `inventar.item`
  - `event`: was geschah, zum Beispiel `deleted`
  - `origin`: `web`, `app`, `assistant` oder `none` für Einträge ohne Herkunft
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`ChangeLogPage`](modelle.md#changelogpage), der neueste Eintrag zuerst
- **Fehler:** `422` bei einem ungültigen Tag oder einem unbekannten `origin`

### GET /api/v1/g/{slug}/change-log.csv

Das Änderungsprotokoll als CSV-Datei (Semikolon, UTF-8 mit BOM), mit denselben Filtern und denselben Einschränkungen wie die Liste. Spalten: Datum, Uhrzeit (beide Ortszeit), Person, Herkunft, Modul, Art des Objekts, Objekt, Zustand („nicht mehr vorhanden“ oder leer), Ereignis, Einzelheiten und Notiz, alles in der Sprache der Anfrage. Die Datei enthält höchstens die neuesten 10.000 Treffer; wie viele es gibt, sagt `total` der Liste.

- **Rolle:** Mitglied mit `gruppe.protokoll`. **Modul:** Kern.
- **Query-Parameter:** `starts_on`, `ends_on`, `person`, `module`, `kind`, `event`, `origin` wie bei der Liste, ohne Seiten
- **Antwort `200`:** `text/csv`
- **Fehler:** `422` bei einem ungültigen Tag oder einem unbekannten `origin`, `429` bei zu vielen Exporten (Begrenzung „export“)

### GET /api/v1/g/{slug}/change-log/filters

Was die Filter des Änderungsprotokolls annehmen, mit Namen in der Sprache der Anfrage. Auch hier steht nur, was der Aufrufer sehen darf: Wer nur in einem verborgenen Modul gearbeitet hat, fehlt unter den Personen.

- **Rolle:** Mitglied mit `gruppe.protokoll`. **Modul:** Kern.
- **Antwort `200`:** [`ChangeLogFiltersOut`](modelle.md#changelogfiltersout)

### GET /api/v1/g/{slug}/members

Listet die Mitglieder der Gruppe mit ihren Rollen, nach Name (deutsche Sortierung).

- **Rolle:** Besitzer. **Modul:** Kern.
- **Antwort `200`:** Liste von [`MemberOut`](modelle.md#memberout)

### PUT /api/v1/g/{slug}/members/{membership_id}/roles

Legt fest, welche Rollen ein Mitglied trägt. Die Berechtigungen aller Rollen addieren sich.

- **Rolle:** Besitzer. **Modul:** Kern.
- **Body:** [`MemberRolesInput`](modelle.md#memberrolesinput)
- **Antwort `200`:** [`MemberOut`](modelle.md#memberout)
- **Fehler:** `403` immer für einen Aufruf über den MCP-Server (KI-Assistent, #865), `422` ohne Rolle, `404` bei einem Mitglied oder einer Rolle einer fremden Gruppe, `409`, wenn die Gruppe danach keinen Besitzer mehr hätte oder wenn die Liste eine Rolle aus `register_role_ids` des Mitglieds weglässt (die Rolle kommt aus einer Funktion der Mitgliederverwaltung und endet mit ihr, #714). `errors` nennt `role_ids`, bei einer Rolle einer fremden Gruppe mit der Stelle in der Liste (`role_ids.1`)

### GET /api/v1/g/{slug}/members/candidates

Listet die angemeldeten Benutzer, die noch kein Mitglied der Gruppe sind und aufgenommen werden können, nach Name. Dieselbe Auswahl wie auf der Mitgliederseite der Weboberfläche (#919).

**Brechende Änderung (23.12.2026, #1125):** Gibt es in der Installation mehrere Konten (mehrere Vereine), fehlen Benutzer, die ohne Gruppe warten, in der Liste. Sie erscheinen nur noch, wenn `email` ihre genaue Adresse nennt, oder für einen App-Admin. Mit nur einem Konto bleibt alles, wie es war.

- **Rolle:** Gruppenverwalter (`gruppe.verwalten`). **Modul:** Kern.
- **Query:** `email` = genaue E-Mail-Adresse (höchstens 254 Zeichen, Groß- und Kleinschreibung egal): nur Benutzer mit dieser Adresse, leer für alle.
- **Antwort `200`:** Liste von [`MemberCandidateOut`](modelle.md#membercandidateout)
- **Fehler:** `403` immer für einen Aufruf über den MCP-Server (KI-Assistent): Mitglieder nimmt nur eine Person auf

### POST /api/v1/g/{slug}/members

Nimmt einen angemeldeten Benutzer in die Gruppe auf, wie der Dialog „Mitglied aufnehmen“ (#919). Ohne `role_ids` startet das Mitglied als `Mitglied`.

- **Rolle:** Gruppenverwalter (`gruppe.verwalten`). Rollen mitgeben darf nur, wer Rollen verwalten darf (`gruppe.rollen`, Besitzer). **Modul:** Kern.
- **Body:** [`MemberAddInput`](modelle.md#memberaddinput)
- **Antwort `201`:** [`MemberOut`](modelle.md#memberout)
- **Fehler:** `403` für einen Aufruf über den MCP-Server und wenn `role_ids` ohne `gruppe.rollen` gesendet werden, `404` für einen unbekannten Benutzer, auch einen, den `GET /members/candidates` nicht anbietet (ohne Gruppe bei mehreren Konten: `email` mitschicken, #1125), oder eine Rolle einer fremden Gruppe, `409`, wenn der Benutzer schon Mitglied ist, `409` mit dem Kontingent-Fehler (`code` `quota_exceeded`), wenn die Grenze für Mitglieder erreicht ist

### DELETE /api/v1/g/{slug}/members/{membership_id}

Entfernt ein Mitglied aus der Gruppe. Offene Ausleihen bleiben mit dem Namen des Mitglieds bestehen (#919).

- **Rolle:** Gruppenverwalter (`gruppe.verwalten`). Einen Besitzer entfernt nur ein Besitzer. **Modul:** Kern.
- **Parameter:** `confirm` (Bool, Standard `false`): entfernt auch dann, wenn das Mitglied noch Ausleihen hat
- **Antwort `204`:** leer
- **Fehler:** `403` für einen Aufruf über den MCP-Server und wenn ein Gruppenverwalter ohne `gruppe.rollen` einen Besitzer entfernen will, `404` bei einem Mitglied einer fremden Gruppe, `409` mit `last_owner` beim letzten Besitzer, `409` mit `open_loans` und den Feldern `total` und `phrase`, solange das Mitglied offene Ausleihen hat und `confirm` fehlt (`phrase` ist der Satzteil der Weboberfläche, etwa „2 Notensätze und 1 Gegenstand“)

### PUT /api/v1/g/{slug}/roles/{role_id}/members/{membership_id}

Gibt einem Mitglied eine weitere Rolle. Trägt es sie schon, bleibt alles, wie es war (#919).

- **Rolle:** Besitzer. **Modul:** Kern.
- **Antwort `200`:** [`MemberOut`](modelle.md#memberout)
- **Fehler:** `403` immer für einen Aufruf über den MCP-Server, `404` bei einer Rolle oder einem Mitglied einer fremden Gruppe

### DELETE /api/v1/g/{slug}/roles/{role_id}/members/{membership_id}

Nimmt einem Mitglied eine Rolle. Trägt es sie nicht, bleibt alles, wie es war (#919).

- **Rolle:** Besitzer. **Modul:** Kern.
- **Antwort `200`:** [`MemberOut`](modelle.md#memberout) mit den übrigen Rollen
- **Fehler:** `403` immer für einen Aufruf über den MCP-Server, `404` bei einer Rolle oder einem Mitglied einer fremden Gruppe, `422` bei der letzten Rolle des Mitglieds, `409`, wenn die Gruppe danach keinen Besitzer mehr hätte

### POST /api/v1/g/{slug}/leave

Das aufrufende Mitglied tritt aus der Gruppe aus (#919). Offene Ausleihen halten den Austritt nicht auf, die Antwort nennt sie.

- **Rolle:** Mitglied. Geht auch in einem schreibgeschützten Konto, wie im Web. **Modul:** Kern.
- **Antwort `200`:** [`LeaveOut`](modelle.md#leaveout)
- **Fehler:** `403` immer für einen Aufruf über den MCP-Server, `404` für Nicht-Mitglieder (auch App-Admins ohne Mitgliedschaft), `409` für den letzten Besitzer

---

## Noten: Notensätze

Ein **Notensatz** gehört einer Gruppe und hat ein **Stück** (Titel, Komponist …), das sich mehrere Gruppen teilen können, sowie **Stimmen** (PDF-Dateien) und **Kommentare**.

### GET /api/v1/g/{slug}/music/overview

Die Startseite des Moduls Noten als Daten (#969): die aktuellen Kennzahlen (Notensätze nach Status, Stimmen, Setlists, mit dem Recht dazu auch Ausleihen und Ausgaben), die Diagramme und die Hinweise (Notensätze mit Lücken, überfällige Ausleihen, nächste Setlists). Dieselben Zahlen wie die Seite `/g/{slug}/music`, nach den Rechten des Lesers, ohne HTML, Symbole und Farben. Jedes `path` ist eine Seite unterhalb von `/g/{slug}` der Web-App. Überfällige Ausleihen mit dem Namen des Empfängers erscheinen nur mit `noten.ausleihen`; auch die Kennzahlen zu Ausleihen und Geld brauchen ihr Recht (`noten.ausleihen`, `noten.schreiben`).

- **Rolle:** Mitglied mit `noten.lesen`. **Modul:** `noten`.
- **Antwort `200`:** [`ModuleOverviewOut`](modelle.md#moduleoverviewout)
- **Fehler:** `403` ohne `noten.lesen`, `404` bei ausgeschaltetem Modul oder für ein Token ohne Mitgliedschaft in der Gruppe.

### GET /api/v1/g/{slug}/scores

Sucht und listet die Notensätze der Gruppe, seitenweise.

- **Rolle:** Mitglied. **Modul:** `noten`.
- **Query:**

| Parameter | Typ | Bedeutung |
|---|---|---|
| `q` | Text | Suchbegriff über Titel, Komponist und Arrangeur. Groß- und Kleinschreibung und Akzente zählen nicht, kleine Tippfehler werden toleriert (Teilwort oder Trigramm-Ähnlichkeit). |
| `composer` | Text | Nur Notensätze mit genau diesem Komponisten |
| `genre` | Text | Nur Notensätze mit genau diesem Genre |
| `status` | `complete`, `incomplete`, `missing` | Nur Notensätze mit diesem Status |
| `loan` | `lent`, `overdue` | Nur ausgeliehene bzw. überfällige Notensätze |
| `sort` | `title`, `purchase_date` | Reihenfolge, Standard `title`. `purchase_date` (Kaufdatum, neueste zuerst) nur mit `noten.schreiben`, sonst gilt `title` |

- **Reihenfolge:** mit `q` die besten Treffer zuerst, sonst nach `sort` (Titel mit deutscher Sortierung).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`ScoreSetPage`](modelle.md#scoresetpage). `total` ist die Zahl aller Treffer über alle Seiten. `items[].loan` zeigt die offene Ausleihe, Empfänger und Id nur mit `noten.ausleihen`.
- **Fehler:** `422` bei ungültigem `status`, `loan` oder `sort` oder `page` unter 1.

### POST /api/v1/g/{slug}/scores

Legt einen Notensatz an, mit neuem Stück oder einem vorhandenen.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Body:** [`ScoreSetInput`](modelle.md#scoresetinput). Mit `piece_id` wird das vorhandene Stück verwendet und alle Stückfelder (`title`, `composer` …) werden ignoriert. Ohne `piece_id` ist `title` Pflicht. `purchase` (Kaufdaten) ist optional, ebenso `tempo_bpm`, `time_signature` und `musical_key` (nur Code) sowie die Links `publisher_url` und `recording_url` (#530). `tags` werden ohne Doppelte und alphabetisch gespeichert (#1312).
- **Antwort `201`:** [`ScoreSetDetail`](modelle.md#scoresetdetail)
- **Fehler:** `404` (`piece_id` gibt es nicht), `422` (kein Titel, falsche Kaufdaten (`errors` nennt das Feld in `purchase`, etwa `purchase.purchase_date`), ein `purchase.purchase_shop` außerhalb der Shop-Liste der Gruppe (#490), Tempo außerhalb 1 bis 400, Dauer über 59999 Sekunden, unbekannter Tonartcode oder ein Link, der keine `http`- oder `https`-Adresse ist), `409` (Archivnummer in der Gruppe vergeben)

### POST /api/v1/g/{slug}/scores/labels

Zeichnet Etiketten mit QR-Code (Kurzlink), Archivnummer und Titel für eine Auswahl von Notensätzen und liefert sie als PDF. Legt fehlende Kurzlinks an.

**Brechende Änderung (#1285):** `query` heißt `q`.

- **Rolle:** Notenwart (Berechtigung `noten.schreiben`). **Modul:** `noten`.
- **Body:** [`LabelInput`](modelle.md#labelinput). Die Auswahl besteht aus `score_set_ids`; sind keine angegeben, gelten die Filter der Notenliste (`q`, `composer`, `genre`, `status`, `loan`), eingegrenzt durch `archive_from` und `archive_to` (beide inklusive, nur zusammen mit den Filtern). Die Etiketten kommen in natürlicher Reihenfolge der Archivnummern (`A-9` vor `A-10`).
- **Antwort `200`:** `application/pdf`, `Content-Disposition: attachment; filename="etiketten-<slug>.pdf"`
- **Fehler:** `403` ohne die Berechtigung oder in einem nur lesbaren Konto, `429` bei mehr als 30 PDFs pro Minute, `422` bei unbekanntem `layout`, `start` über `per_page` des Formats, leerer Auswahl oder mehr als 1000 Notensätzen

### GET /api/v1/g/{slug}/scores/{score_set_id}

Ein Notensatz mit allen Stimmen und Kommentaren.

- **Rolle:** Mitglied. **Modul:** `noten`.
- **Antwort `200`:** [`ScoreSetDetail`](modelle.md#scoresetdetail). `files` sind in der Reihenfolge einer Partitur sortiert (Partitur zuerst, dann nach Instrumentenreihenfolge und Stimmnummer, Sonstiges zuletzt). `own` markiert die Stimmen der eigenen Instrumente (Profil in der Weboberfläche). `comments` stehen in zeitlicher Reihenfolge. `loan` zeigt die offene Ausleihe (Empfänger und Id nur mit `noten.ausleihen`), `purchase` die Kaufdaten, nur mit `noten.schreiben`, sonst `null`. `short_code` ist der Code des Kurzlinks: Dieser Abruf legt ihn beim ersten Mal an (nicht in einem nur lesbaren Konto), andere Antworten (Anlegen, Ändern) zeigen ihn erst, wenn er existiert, sonst `null`.
- **Fehler:** `404`

### PUT /api/v1/g/{slug}/scores/{score_set_id}

Ersetzt die Angaben eines Notensatzes **und seines Stücks**. Felder, die fehlen, werden leer (`null`, `[]`) beziehungsweise bekommen den Standard (`status` wird `complete`). Die App schickt deshalb immer alle Felder.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Body:** [`ScoreSetUpdate`](modelle.md#scoresetupdate), `title` und `version` (aus dem gelesenen Notensatz) sind Pflicht, `piece_id` wird ignoriert. Eine Ausnahme vom Ersetzen ist `purchase`: Weggelassen (oder `null`) bleiben die gespeicherten Kaufdaten unverändert, gegeben ersetzt es alle vier Felder. Der Beleg bleibt immer (siehe `PUT …/receipt`). Eine zweite Ausnahme sind `tempo_bpm`, `time_signature`, `musical_key`, `publisher_url` und `recording_url` (#530): Sie ändern sich nur, wenn sie im Body stehen (`null` löscht sie), fehlen sie, bleibt der alte Wert. `tags` werden ohne Doppelte und alphabetisch gespeichert, wie auf der Seite; unverändert zurückgeschickt bleiben sie, wie sie sind (#1312).
- **Antwort `200`:** [`ScoreSetDetail`](modelle.md#scoresetdetail)
- **Status:** Hat der Notensatz eine Besetzung (`lineup` nicht leer), wird `status` **ignoriert**: Der Status folgt dann aus den Stimmen (siehe `PUT …/lineup`). So darf die App den gelesenen `status` unverändert zurückschicken.
- **Fehler:** `404`, `422` (kein Titel, falsche Kaufdaten, Tempo außerhalb 1 bis 400, Dauer über 59999 Sekunden, unbekannter Tonartcode oder ein Link, der keine `http`- oder `https`-Adresse ist), `409` (Archivnummer vergeben, oder `version_conflict`: Jemand hat seit dieser `version` gespeichert, nichts wird geändert)
- **Achtung:** Das Stück kann auch anderen Gruppen gehören, eine Änderung gilt für alle, die es verwenden.

### DELETE /api/v1/g/{slug}/scores/{score_set_id}

Löscht den Notensatz samt Stimmen und Kommentaren. Das Stück bleibt im Katalog, solange eine andere Gruppe es nutzt, sonst wird es mit gelöscht.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Antwort `204`**
- **Fehler:** `409`, wenn der Notensatz noch auf einer Setlist steht (`message` nennt die Setlists, erst dort entfernen) oder wenn er ausgeliehen ist (erst zurücknehmen).

### GET /api/v1/g/{slug}/scores/{score_set_id}/events

Das Protokoll des Notensatzes: wer wann was geändert hat. Einträge sind unveränderlich, ein Irrtum wird mit einer Korrektur als neuem Eintrag richtiggestellt.

- **Rolle:** Notenwart (`noten.schreiben`). **Modul:** `noten`.
- **Query:** `event` (Text, nur dieses Ereignis).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`EventPageOut`](modelle.md#eventpageout). Ereignisse (`event`): `created`, `updated` (`data.changes` = `{Feld: [alt, neu]}`), `deleted`, `files_added`, `files_removed`, `files_changed` (`data.files`), `lineup_changed`, `loaned`, `extended`, `returned`, `correction`. Ohne `noten.ausleihen` enthalten `loaned`, `extended` und `returned` nur die Daten (`issued_on`, `due_on`, `returned_on`), Empfänger, Kontakt, Zustand und `note` fehlen.
- **Fehler:** `404` (fremder Notensatz), `403` ohne `noten.schreiben`

### POST /api/v1/g/{slug}/scores/{score_set_id}/events

Fügt dem Protokoll eine Korrektur hinzu (`event` = `correction`). Frühere Einträge bleiben unverändert.

- **Rolle:** Notenwart (`noten.schreiben`). **Modul:** `noten`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Antwort `201`:** [`EventOut`](modelle.md#eventout)
- **Fehler:** `404`, `403`, `422` bei leerer Notiz oder mehr als 2000 Zeichen

### PUT /api/v1/g/{slug}/scores/{score_set_id}/receipt

Speichert den Beleg (Rechnung) des Notensatzes und ersetzt einen früheren.

- **Rolle:** Notenwart (`noten.schreiben`). **Modul:** `noten`.
- **Body:** `multipart/form-data` mit `file` (PDF, JPEG oder PNG, höchstens 10 MB). Der Server prüft den Inhalt, nicht den Namen.
- **Antwort `200`:** [`PurchaseOut`](modelle.md#purchaseout) mit den Angaben des neuen Belegs
- **Fehler:** `404`, `403`, `409` mit Fehlercode `quota_exceeded` (Speicher des Kontos voll), `422` bei falscher Datei (Typ, Größe), `429` beim Limit „upload“

### GET /api/v1/g/{slug}/scores/{score_set_id}/receipt

Lädt den Beleg herunter.

- **Rolle:** Notenwart (`noten.schreiben`). **Modul:** `noten`.
- **Antwort `200`:** die Datei mit ihrem Medientyp (`application/pdf`, `image/jpeg` oder `image/png`)
- **Fehler:** `404` ohne Beleg oder bei fremdem Notensatz, `403`

### DELETE /api/v1/g/{slug}/scores/{score_set_id}/receipt

Löscht den Beleg, die übrigen Kaufdaten bleiben.

- **Rolle:** Notenwart (`noten.schreiben`). **Modul:** `noten`.
- **Antwort `204`**
- **Fehler:** `404` ohne Beleg oder bei fremdem Notensatz, `403`

### POST /api/v1/g/{slug}/scores/{score_set_id}/files

Lädt eine Stimme (PDF) hoch.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Body:** `multipart/form-data`

| Feld | Pflicht | Bedeutung |
|---|---|---|
| `file` | ja | das PDF |
| `instrument_id` | nein | Instrument der Stimme. Ohne Angabe ist es „Sonstiges“ (`role` = `other`) |
| `part` | nein | Stimmbezeichnung (`2`, `Solo`, `1+2`), höchstens 20 Zeichen, bei der Partitur ignoriert (neu, #282) |
| `tuning` | nein | Stimmung (`B`, `Es`), höchstens 20 Zeichen, bei der Partitur ignoriert (neu, #282) |

Die `role` ergibt sich aus dem Instrument (`score` für die Partitur, sonst `part`). Der Server prüft Inhalt (kein Dateiname) und Größe und vergibt den Namen selbst.
- **Antwort `201`:** [`ScoreFileOut`](modelle.md#scorefileout)
- **Fehler:** `404` (Instrument unbekannt, oder der Notensatz wurde während des Hochladens gelöscht), `409` mit `already_exists` (dieselbe Datei ist in diesem Notensatz schon vorhanden) oder `quota_exceeded` (Speicher des Kontos voll), `413`, `422` (kein gültiges PDF, verschlüsselt, zu groß, `part` oder `tuning` zu lang)

### GET /api/v1/g/{slug}/scores/{score_set_id}/files/{file_id}

Lädt eine Stimme herunter.

- **Rolle:** Mitglied (jedes Mitglied darf jede Stimme der Gruppe laden). **Modul:** `noten`.
- **Antwort `200`:** `application/pdf` als Anhang. Der Name steht in `Content-Disposition` (`filename*=utf-8''…`) und entsteht erst beim Ausliefern aus Archivnummer, Titel und Stimme: `<Archivnr>_<Titel>_<Stimme>.pdf`. Ohne Archivnummer entfällt der erste Teil. Dieselbe Angabe steht in `ScoreFileOut.filename`.
- **Query:** `metadata` (Wahrheitswert, Standard `false`, neu, #345). Ohne Angabe liefert der Server die gespeicherten Bytes unverändert: `sha256` und `size_bytes` aus `SyncFile`, `ScoreFileOut` und `FolderFile` beschreiben genau diese Datei, die App darf die Prüfsumme des Downloads damit vergleichen.
- **Metadaten (`metadata=true`):** Der Server liefert eine Kopie des PDFs, in deren Info-Dictionary die Daten des Notensatzes stehen: `Title` = Titel des Stücks, `Author` = Komponist und Arrangeur (kommagetrennt), `Subject` = Genre, `Keywords` = Stimmbezeichnung (Instrument, Stimmung, Stimme), die Tags des Stücks und, wenn eine Dauer gesetzt ist, `duration:<Sekunden>` (der Sonderschlüssel von forScore). Kommas innerhalb eines Werts werden zu Leerzeichen. Die gespeicherte Datei bleibt unverändert. Die Kopie hat eine andere Prüfsumme und meist eine andere Größe als die gespeicherte Datei: `Content-Length` kann von `size_bytes` abweichen (größer durch das angehängte Update, bei einer reparierten Datei, die der Server ganz neu schreibt, auch gleich oder kleiner) und `sha256` gilt nicht für die Kopie. Kann der Server die Metadaten nicht schreiben (Passwortschutz, nicht lesbare Datei), liefert er die gespeicherte Datei unverändert. Der `ETag` ist ein stabiler Schlüssel der Kopie, er ändert sich nur, wenn sich Datei oder Metadaten ändern, eine unterbrochene Ladung lässt sich mit `If-Range` fortsetzen.
- **Range:** `Range: bytes=<start>-` funktioniert (Antwort `206`), bezogen auf die gelieferten Bytes, also mit `metadata=true` auf die Kopie.
- **Fehler:** `404` (unbekannt, die Datei fehlt im Speicher des Servers, fremde Gruppe oder das Modul `noten` ist für die Gruppe ausgeschaltet)

### PUT /api/v1/g/{slug}/scores/{score_set_id}/lineup

Setzt die Besetzung des Notensatzes, also welche Instrumente mit wie vielen Stimmen ein vollständiger Notensatz hat (Trompete in B mit 3 erwartet die Stimmen 1 bis 3). Ein Instrument darf mehrmals vorkommen, aber nur einmal je Stimmung (Klarinette in B und Klarinette in Es). Die Stimmen einer Zeile nennt `parts` (auch `Solo` oder `1+2`), ohne `parts` heißen sie `1` bis `part_count`. Ersetzt die bisherige Besetzung vollständig.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Body:** [`LineupInputBody`](modelle.md#lineupinputbody), `lines` als vollständige Liste und die `version` des Notensatzes. Eine leere Liste entfernt die Besetzung, der Status bleibt dann wie er ist und wird wieder von Hand gesetzt.
- **Antwort `200`:** [`ScoreSetDetail`](modelle.md#scoresetdetail) mit `lineup` und dem neu berechneten `status`
- **Berechnung:** `complete`, wenn jede Zeile der Besetzung erfüllt ist. `missing`, wenn keine Datei eines Instruments der Besetzung existiert. Sonst `incomplete`. Eine Zeile mit einer Stimme ist erfüllt, sobald es eine Datei des Instruments gibt, gleich mit welcher Nummer. Bei mehreren Stimmen muss jede Bezeichnung aus `parts` vorhanden sein, eine Datei ohne Stimmbezeichnung gilt für alle Stimmen ihres Instruments in derselben Stimmung. Was fehlt, steht in `missing_parts`. Die Partitur zählt immer als eine Stimme. Der Status wird bei jeder Änderung neu berechnet: Besetzung setzen, Datei hochladen oder löschen, Import bestätigen.
- **Fehler:** `422`, wenn ein Instrument unbekannt ist oder mit derselben Stimmung zweimal vorkommt; `part_count` außerhalb von 1 bis 99 meldet die Eingabeprüfung ebenfalls mit `422`. `errors` nennt das Feld mit der Stelle der Zeile (`lines.1.instrument_id`). `404` für einen fremden Notensatz, `409` `version_conflict`, wenn jemand seit dieser `version` gespeichert hat

### POST /api/v1/g/{slug}/scores/{score_set_id}/lineup/from-files

Macht die vorhandenen Stimmen zur Besetzung: je Instrument die höchste Stimmnummer (1 ohne Nummer und bei der Partitur), Dateien ohne Instrument bleiben außen vor. Ersetzt eine vorhandene Besetzung.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Antwort `200`:** [`ScoreSetDetail`](modelle.md#scoresetdetail)

### PATCH /api/v1/g/{slug}/scores/{score_set_id}/files/{file_id}

Ändert Instrument, Stimmung oder Stimme einer vorhandenen Datei, etwa um einen falschen Import zu korrigieren. Das PDF bleibt unberührt.

- **Rolle:** Notenwart (`noten.schreiben`). **Modul:** `noten`.
- **Body:** [`ScoreFilePatch`](modelle.md#scorefilepatch). Nur gesendete Felder ändern sich, ein nicht gesendetes Feld bleibt wie es ist.
- **Regeln:** Die `role` folgt dem Instrument (`score`, `part`, oder `other` bei `instrument_id` = `null`, „Sonstiges“). Partitur und Sonstiges verlieren Stimmung und Stimme. Hat der Notensatz eine Besetzung, wird der `status` neu berechnet. Protokoll und Offline-Abgleich (`GET /sync`) enthalten die Änderung.
- **Antwort `200`:** [`ScoreFileOut`](modelle.md#scorefileout)
- **Fehler:** `404` (Instrument unbekannt, Datei oder Notensatz gehört einer anderen Gruppe, kein Mitglied oder Modul ausgeschaltet), `403` (Mitglied ohne Recht), `422` (ungültiger Body, etwa `tuning` oder `part` länger als 20 Zeichen)

### DELETE /api/v1/g/{slug}/scores/{score_set_id}/files/{file_id}

Löscht eine Stimme.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Antwort `204`**

### POST /api/v1/g/{slug}/scores/{score_set_id}/comments

Schreibt einen Kommentar an den Notensatz.

- **Rolle:** Mitglied. **Modul:** `noten`.
- **Body:** [`CommentInput`](modelle.md#commentinput), höchstens 2000 Zeichen
- **Antwort `201`:** [`CommentOut`](modelle.md#commentout)
- **Fehler:** `422` bei leerem Text oder mehr als 2000 Zeichen

### DELETE /api/v1/g/{slug}/scores/{score_set_id}/comments/{comment_id}

Löscht einen Kommentar.

- **Rolle:** der Autor, oder ein Notenwart. **Modul:** `noten`.
- **Antwort `204`**
- **Fehler:** `403` für andere Mitglieder

### GET /api/v1/g/{slug}/pieces/suggest

Findet Stücke im Katalog, damit der Notenwart ein vorhandenes verwendet statt ein Duplikat anzulegen. Der Katalog gehört dem Konto der Gruppe: Treffer sind die Stücke des eigenen Kontos (auch die anderer Gruppen desselben Kontos) und die Stücke des Referenzkatalogs des Betreibers, nie Stücke anderer Konten.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Query:** `title` (Text), die Eingabe bis jetzt. Unter zwei Zeichen kommt eine leere Liste.
- **Antwort `200`:** Liste von [`PieceOut`](modelle.md#pieceout), höchstens 8, die besten zuerst (Tippfehler werden toleriert). Die `id` kann als `piece_id` beim Anlegen eines Notensatzes dienen.
- **Referenzstücke:** Ändert ein `PUT /scores/{score_set_id}` ein Referenzstück, bekommt der Notensatz eine Kopie im Konto der Gruppe (Copy-on-Write), das Original und die Notensätze anderer Gruppen bleiben unverändert. `PieceOut.id` des Notensatzes wechselt dabei auf die Kopie.

### GET /api/v1/g/{slug}/suggest/{field}

Schlägt vorhandene Werte für ein Eingabefeld vor, damit eine Schreibweise nicht in Varianten zerfällt (zum Beispiel ein Komponist in drei Schreibweisen).

- **Rolle:** Mitglied mit der Berechtigung, die das Feld verlangt. Für die Felder des Moduls `noten` ist das `noten.schreiben`, nur `noten.loan_recipient` verlangt `noten.ausleihen` und `noten.part_request_piece` `noten.lesen`. **Modul:** das Modul des Feldes.
- **Pfad:** `field` ist `<modul>.<feld>`. Derzeit: `noten.composer`, `noten.arranger`, `noten.publisher`, `noten.genre`, `noten.storage_location`, `noten.loan_recipient` (Mitglieder der Gruppe und frühere Freitext-Empfänger), `noten.part_request_person` (Mitglieder der Gruppe, #1467) und `noten.part_request_piece` (Notensätze der Gruppe, #1467). Der Shop hat keine Vorschläge mehr, er wird aus der Shop-Liste gewählt (`GET /g/{slug}/shops`, #490). Im Modul `inventar` unter anderem `inventar.maintenance_provider` (Firmen früherer Wartungen und Reparaturen, Berechtigung `inventar.schreiben`). Im Modul `organisation` (Berechtigung `organisation.schreiben`): `organisation.location` (Orte der Projekte der Gruppe) und `organisation.person` (Namen von Personen ohne Konto, die als Leitung eines Projekts oder bei Arbeitspaketen und Aufgaben als Text eingetragen sind; Mitglieder wählt man aus der Mitgliederliste, sie stehen nicht darin).
- **Query:** `q` (Text, optional, höchstens 200 Zeichen), die Eingabe bis jetzt.
- **Antwort `200`:** Liste von [`SuggestionOut`](modelle.md#suggestionout), höchstens 10. Reihenfolge: Treffer, die mit `q` beginnen, zuerst, dann ähnliche Schreibweisen, dann häufigere. Ohne `q` kommen die meistgenutzten Werte. Komponist, Arrangeur, Verlag und Genre stammen aus den Stücken des eigenen Kontos und des Referenzkatalogs, der Lagerort aus den Notensätzen der Gruppe.
- **Fehler:**
  - `404` bei unbekanntem Feld, ausgeschaltetem Modul oder fehlendem Leserecht des Moduls (das Feld wird nur unter den nutzbaren Modulen gesucht)
  - `403` ohne die Berechtigung des Feldes
  - `422` bei einem `q` über 200 Zeichen
  - `429` bei Überschreiten des Limits „suggest“ (600 je Minute und Nutzer, über `RATE_LIMITS` einstellbar)

---

## Noten: Setlists

Eine **Mappe** (`kind` = `repertoire`) ist eine Setlist für das aktuelle Repertoire: ohne Datum und Ort, sie wird nie gespielt, jeder Notensatz steht nur einmal darin, und ihre Art lässt sich nach dem Anlegen nicht ändern. Mit `sort_mode` = `alphabetical` hält der Server die Stücke zwischen zwei Überschriften nach Titel sortiert. Der Sync (`GET /sync`) liefert Mappen im selben Modell wie Setlists.

Eine **Setlist** ist die geordnete Liste der Stücke für einen Auftritt, mit Zwischenüberschriften. Sie ist **geplant** (`planned`) oder **gespielt** (`played`). Eine gespielte Setlist zeigt den Stand von damals (Snapshot) und ist schreibgeschützt, bis ein Notenwart sie wieder öffnet.

Der **Typ** einer Setlist (Konzert, Probe, Umzug oder eigene, #853) ist eine Liste je Gruppe. Eine Gruppe ohne Typen bekommt beim ersten Gebrauch Konzert, Probe und Umzug. Eine Mappe hat keinen Typ (`type_id` = `null`).

### GET /api/v1/g/{slug}/setlist-types

Listet die Setlist-Typen der Gruppe in ihrer Reihenfolge.

- **Rolle:** Mitglied. **Modul:** `noten`.
- **Antwort `200`:** Liste von [`SetlistTypeOut`](modelle.md#setlisttypeout)

### POST /api/v1/g/{slug}/setlist-types

Legt einen Typ an, am Ende der Liste.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Body:** [`SetlistTypeInput`](modelle.md#setlisttypeinput) mit `name` (Pflicht); `position` setzt den Typ gleich an diese Stelle.
- **Antwort `201`:** [`SetlistTypeOut`](modelle.md#setlisttypeout)
- **Fehler:** `409`, wenn die Gruppe schon einen Typ mit diesem Namen hat (Groß- und Kleinschreibung zählen nicht), `422` bei leerem oder zu langem Namen (über 100 Zeichen).

### PUT /api/v1/g/{slug}/setlist-types/{type_id}

Benennt einen Typ um und/oder verschiebt ihn (Reihenfolge ändern: nur `position` senden). Die Setlists folgen, weil sie auf den Typ zeigen.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Body:** [`SetlistTypeInput`](modelle.md#setlisttypeinput). Was fehlt, bleibt. Eine `position` hinter dem Ende heißt „ans Ende“, die übrigen Typen rücken nach.
- **Antwort `200`:** [`SetlistTypeOut`](modelle.md#setlisttypeout)
- **Fehler:** `404` (unbekannt oder in einer anderen Gruppe), `409` (anderer Typ mit diesem Namen), `422` (leerer oder zu langer Name).

### DELETE /api/v1/g/{slug}/setlist-types/{type_id}

Löscht einen Typ, den keine Setlist benutzt. Die Lücke in der Reihenfolge schließt sich.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Antwort `204`**
- **Fehler:** `404` (unbekannt oder in einer anderen Gruppe), `409` (Setlists benutzen den Typ noch, ihre Zahl steht im `message`, oder es ist der letzte Typ der Gruppe).

### GET /api/v1/g/{slug}/setlists

Listet alle Setlists und Mappen der Gruppe, ohne Zeilen.

- **Rolle:** Mitglied. **Modul:** `noten`.
- **Parameter:** `kind` (optional, [`SetlistKind`](modelle.md#setlistkind)): nur diese Art, `event` für Auftritte und Proben oder `repertoire` für die Mappen, ein anderer Wert ergibt `422`. Weggelassen: alle.
- **Reihenfolge:** das jüngste Datum der Veranstaltung zuerst, Setlists ohne Datum zuletzt, bei gleichem Datum die zuletzt angelegte zuerst.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`SetlistPage`](modelle.md#setlistpage)

### POST /api/v1/g/{slug}/setlists

Legt eine Setlist an, wahlweise gleich mit Einträgen oder aus einer Vorlage (#854).

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Body:** [`SetlistInput`](modelle.md#setlistinput). Mit `entries` entstehen die Einträge in der angegebenen Reihenfolge, ohne bleibt die Setlist leer. Mit `template_id` startet sie mit den Einträgen der Vorlage (eine Setlist-Vorlage für eine Setlist, eine Mappen-Vorlage für eine Mappe), nicht zusammen mit `entries`. Stücke der Vorlage, deren Notensatz inzwischen gelöscht ist, fehlen und stehen in `dropped_pieces`. Der Verlauf nennt die Vorlage.
- **Antwort `201`:** [`SetlistCreated`](modelle.md#setlistcreated) (ein `SetlistDetail` mit `dropped_pieces`)
- **Fehler:** `422` bei ungültigen Einträgen (Überschrift ohne Text, Stück ohne `score_set_id`, Notensatz gehört nicht zur Gruppe oder gibt es nicht). Dann wird **nichts** angelegt. Bei einer Mappe zusätzlich `422`, wenn ein Notensatz mehrfach vorkommt. `422` (kein Name, auch nur Leerzeichen, oder `type_id` ist kein Typ der Gruppe). Außerdem `422` bei einer unbekannten Vorlage, einer Vorlage der anderen Art oder `template_id` zusammen mit `entries`, und bei `recordings` mit einer ungültigen Adresse oder bei einer Mappe. `errors` nennt das Feld, bei einem Eintrag oder einer Aufnahme mit der Stelle in der Liste (`entries.1.score_set_id`, `recordings.0.url`). Ohne `type_id` bekommt ein Auftritt den ersten Typ der Gruppe.

### GET /api/v1/g/{slug}/setlists/{setlist_id}

Eine Setlist mit allen Zeilen.

- **Rolle:** Mitglied. **Modul:** `noten`.
- **Antwort `200`:** [`SetlistDetail`](modelle.md#setlistdetail). Geplante Setlists zeigen den aktuellen Stand (Titel und Angaben der Stücke können sich ändern), gespielte den eingefrorenen: dort ist `RowOut.score_set_id` immer `null`, und `tempo_bpm`, `time_signature` und `musical_key` sind bei Snapshots von vor diesen Feldern `null`. Nur Stücke sind nummeriert (`number` ab 1), Überschriften haben `number` = `null`. `total_duration_seconds` zählt Stücke ohne Dauer als 0, `missing_durations` sagt, wie viele das sind. `sections` nennt die Dauer je Abschnitt (Überschrift bis zur nächsten, vor der ersten Überschrift ein Abschnitt ohne Überschrift), leer ohne Überschriften.
- **Fehler:** `404`

### PUT /api/v1/g/{slug}/setlists/{setlist_id}

Speichert Angaben und, wenn mitgeschickt, **alle** Einträge und **alle** Aufnahmen in einem Schritt. Bei einer gespielten Setlist gehen nur die Aufnahmen (siehe `409`).

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Body:** [`SetlistUpdate`](modelle.md#setlistupdate). `entries` weggelassen (oder `null`) lässt die Einträge unverändert, eine leere Liste entfernt alle, eine Liste ersetzt alle (Reihenfolge = Reihenfolge der Liste). `recordings` weggelassen (oder `null`) lässt die Aufnahmen unverändert, eine leere Liste löscht alle, eine Liste ersetzt alle (höchstens 10). Alles wird ganz oder gar nicht gespeichert. Jede Änderung erhöht den Sync-Stand (`GET /sync` liefert die Setlist neu).
- **Gleichzeitige Änderung:** `version` aus der letzten Antwort ist Pflicht. Der Server speichert nur, wenn seitdem niemand gespeichert hat, sonst `409` `version_conflict` (#1083).
- **Gespielte Setlist:** Erlaubt sind nur die Aufnahmen. `name`, `kind`, `type_id` (falls angegeben), `event_date`, `location` (und `sort_mode`, falls angegeben) müssen den gespeicherten Werten entsprechen, `entries` muss fehlen. So kann die App die gelesenen Angaben unverändert zurückschicken und nur `recordings` ändern, ohne vorher `reopen` aufzurufen.
- **Antwort `200`:** [`SetlistDetail`](modelle.md#setlistdetail)
- **Fehler:** `422` (ungültiger Eintrag, nichts wird geändert), `409` (die Setlist ist gespielt und die Anfrage ändert mehr als die Aufnahmen: andere Angaben, auch ein anderer Typ, oder `entries`, sonst erst `reopen`, oder die mitgeschickte `version` ist nicht mehr die aktuelle, nichts wird geändert), `422` (kein Name, auch nur Leerzeichen, eine Aufnahme ohne gültige Webadresse (nur `http` oder `https` mit Host), mehr als 10 Aufnahmen, eine Bezeichnung über 100 Zeichen, nicht leere `recordings` bei einer Mappe (Aufnahmen gibt es nur für Auftritte), oder die Setlist würde zur Mappe bzw. eine Mappe zur Setlist: `kind` ist fest, oder `type_id` ist kein Typ der Gruppe). Bei einer Mappe `422` auch bei Dubletten (ein Notensatz doppelt in `entries`). `errors` nennt das Feld wie beim Anlegen

### PUT /api/v1/g/{slug}/setlists/{setlist_id}/recordings

Ersetzt nur die Aufnahmen einer Setlist (#778). Der schmale Weg für Clients, die nur Aufnahmen bearbeiten: Angaben und Einträge werden nicht mitgeschickt und so auch nicht überschrieben, wenn sie sich gleichzeitig geändert haben.

- **Rolle:** Notenwart. **Modul:** `noten` (ausgeschaltet: `404`).
- **Body:** JSON-Liste von [`RecordingInput`](modelle.md#recordinginput), höchstens 10, in Anzeigereihenfolge. Die Liste ersetzt alle gespeicherten Aufnahmen, eine leere Liste löscht alle. Funktioniert auch bei einer gespielten Setlist. Gilt nur für Auftritte, nicht für Mappen (`kind` = `repertoire`). Die Änderung erhöht den Sync-Stand (`GET /sync` liefert die Setlist neu).
- **Query:** `version` (Text, nein): `version` der Setlist, von der die Liste ausgeht (#1304). Hat seitdem jemand gespeichert, antwortet der Server mit `409`. Ohne die Angabe ersetzt die Liste, was gespeichert ist.
- **Antwort `200`:** [`SetlistDetail`](modelle.md#setlistdetail)
- **Fehler:** `404` (Setlist unbekannt oder einer anderen Gruppe), `409` `version_conflict` (die mitgeschickte `version` ist nicht mehr die aktuelle), `422` (eine Aufnahme ohne gültige Webadresse (nur `http` oder `https` mit Host), mehr als 10 Aufnahmen, eine Bezeichnung über 100 Zeichen, oder die Setlist ist eine Mappe). `errors` nennt bei einer Aufnahme ihre Stelle in der Liste (`1.url`). Bei einem Fehler bleibt alles unverändert.

### DELETE /api/v1/g/{slug}/setlists/{setlist_id}

Löscht die Setlist mit allen Einträgen, auch eine gespielte.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Antwort `204`**

### GET /api/v1/g/{slug}/setlists/{setlist_id}/share

Zeigt den öffentlichen Freigabelink einer Setlist (#925). Der Link ist ein Geheimnis derer, die teilen, deshalb sehen ihn nur Notenwarte.

- **Rolle:** Notenwart (`noten.schreiben`). **Modul:** `noten` (ausgeschaltet: `404`).
- **Antwort `200`:** [`SetlistShareOut`](modelle.md#setlistshareout), `active` = `false` ohne Link
- **Fehler:** `404` (Setlist unbekannt oder einer anderen Gruppe), `403` ohne Schreibrecht

### PUT /api/v1/g/{slug}/setlists/{setlist_id}/share

Erzeugt einen öffentlichen Freigabelink (#925). Jeder Aufruf legt einen neuen Link an, ein früherer wird sofort ungültig.

- **Rolle:** Notenwart (`noten.schreiben`). **Modul:** `noten`.
- **Body:** [`SetlistShareIn`](modelle.md#setlistsharein), alle Felder optional
- **Antwort `200`:** [`SetlistShareOut`](modelle.md#setlistshareout) mit dem neuen Link
- **Fehler:** `404` (Setlist unbekannt oder einer anderen Gruppe), `403` ohne Schreibrecht, `422` bei ungültigen Werten (z. B. kein Datum)

### DELETE /api/v1/g/{slug}/setlists/{setlist_id}/share

Nimmt den Freigabelink zurück, die Seite ist danach nicht mehr erreichbar (#925). Ohne Link passiert nichts.

- **Rolle:** Notenwart (`noten.schreiben`). **Modul:** `noten`.
- **Antwort `204`**, auch wenn es keinen Link gab
- **Fehler:** `404` (Setlist unbekannt oder einer anderen Gruppe), `403` ohne Schreibrecht

### POST /api/v1/g/{slug}/setlists/{setlist_id}/played

Markiert die Setlist als gespielt und friert ihre Zeilen ein.

- **Rolle:** Notenwart. **Modul:** `noten`. **Body:** keiner.
- **Antwort `200`:** [`SetlistDetail`](modelle.md#setlistdetail) mit `status` = `played`, `played_at` und dem Snapshot in `rows`
- **Fehler:** `409`, wenn sie schon gespielt ist oder eine Mappe ist (Mappen werden nie gespielt)

### POST /api/v1/g/{slug}/setlists/{setlist_id}/reopen

Macht eine gespielte Setlist wieder bearbeitbar. Der Snapshot wird beim nächsten „gespielt“ durch den dann aktuellen Stand ersetzt.

- **Rolle:** Notenwart. **Modul:** `noten`. **Body:** keiner.
- **Antwort `200`:** [`SetlistDetail`](modelle.md#setlistdetail) mit `status` = `planned`. Bei einer ohnehin geplanten Setlist ändert sich nichts.

### GET /api/v1/g/{slug}/setlists/{setlist_id}/events

Liefert den Verlauf der Setlist oder Mappe (Protokollart `noten.setlist`), neueste Einträge zuerst. Dieselben Regeln und dieselben Modelle wie bei `GET /api/v1/g/{slug}/scores/{score_set_id}/events`.

- **Rolle:** Mitglied (`noten.lesen`). **Modul:** `noten`.
- **Query:** `event` (Text, höchstens 32 Zeichen, nur dieses Ereignis).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`EventPageOut`](modelle.md#eventpageout). Ereignis `correction` ist eine Korrektur, die übrigen Ereignisse beschreiben, was an dem Objekt geändert wurde (`data.changes` = `{Feld: [alt, neu]}`).
- **Fehler:** `404` für eine unbekannte oder fremde Setlist (auch bei ausgeschaltetem Modul), `403` ohne `noten.lesen`.

### POST /api/v1/g/{slug}/setlists/{setlist_id}/events

Fügt dem Verlauf der Setlist oder Mappe eine Korrektur hinzu (`event` = `correction`). Frühere Einträge bleiben unverändert.

- **Rolle:** Notenwart (`noten.schreiben`). **Modul:** `noten`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Antwort `201`:** [`EventOut`](modelle.md#eventout)
- **Fehler:** `404` und `403` wie oben (`403` ohne `noten.schreiben`), `422` bei leerer oder nur aus Leerraum bestehender Notiz („Bitte eine Notiz angeben.“) oder mehr als 2000 Zeichen.

### GET /api/v1/g/{slug}/setlist-templates

Listet die Vorlagen der Gruppe nach Name (#854). Eine Vorlage hält nur die Einträge (Stücke und Überschriften in Reihenfolge) einer Setlist oder einer Mappe, nicht Typ, Datum, Ort oder Sortierung.

- **Rolle:** Notenwart (wie beim Bearbeiten von Setlists). **Modul:** `noten`.
- **Parameter:** `kind` (optional, [`SetlistKind`](modelle.md#setlistkind)): `event` für Setlist-Vorlagen, `repertoire` für Mappen-Vorlagen. Weggelassen: beide.
- **Antwort `200`:** Liste von [`SetlistTemplateOut`](modelle.md#setlisttemplateout)

### PUT /api/v1/g/{slug}/setlist-templates/{setlist_template_id}

Benennt eine Vorlage um.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Body:** [`TemplateNameInput`](modelle.md#templatenameinput)
- **Antwort `200`:** [`SetlistTemplateOut`](modelle.md#setlisttemplateout)
- **Fehler:** `404` (unbekannt oder in einer anderen Gruppe), `409` (eine andere Vorlage derselben Art hat den Namen, Groß- und Kleinschreibung zählen nicht), `422` (leerer oder zu langer Name, über 100 Zeichen).

### DELETE /api/v1/g/{slug}/setlist-templates/{setlist_template_id}

Löscht eine Vorlage. Setlists, die aus ihr entstanden sind, bleiben unverändert.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Antwort `204`**
- **Fehler:** `404` (unbekannt oder in einer anderen Gruppe)

### POST /api/v1/g/{slug}/setlists/{setlist_id}/template

Speichert die Einträge einer Setlist oder Mappe als Vorlage derselben Art (`event` bzw. `repertoire`). Auch eine gespielte Setlist geht, es zählen ihre gespeicherten Einträge.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Body:** [`TemplateNameInput`](modelle.md#templatenameinput)
- **Antwort `201`:** [`SetlistTemplateOut`](modelle.md#setlisttemplateout)
- **Fehler:** `404` (Setlist unbekannt oder in einer anderen Gruppe), `409` (die Gruppe hat für diese Art schon eine Vorlage mit dem Namen), `422` (leerer oder zu langer Name).

### POST /api/v1/g/{slug}/setlists/{setlist_id}/copy

Kopiert eine Setlist oder Mappe in eine neue, geplante (#854), auch eine gespielte. Die Kopie übernimmt Einträge, Typ und Sortierung. Aufnahmen, Freigabelink, Gespielt-Stand und Datum und Ort des Originals übernimmt sie nicht. Eine Mappe bleibt eine Mappe und bekommt nur den Namen (`event_date` und `location` werden ignoriert). Der Verlauf der Kopie nennt das Original.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Body:** [`SetlistCopyInput`](modelle.md#setlistcopyinput), alle Felder optional (`{}` genügt). Ohne `name` heißt die Kopie `Kopie von <Name>`. Ohne `event_date` und `location` bleiben beide leer.
- **Antwort `201`:** [`SetlistDetail`](modelle.md#setlistdetail)
- **Fehler:** `404` (Setlist unbekannt oder in einer anderen Gruppe), `422`, wenn ein Notensatz daraus gerade gelöscht wird

### GET /api/v1/g/{slug}/setlists/{setlist_id}/gema.csv

Die Musikfolge für die GEMA als CSV.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Antwort `200`:** `text/csv; charset=utf-8` als Anhang (`GEMA_<Name>_<Datum>.csv`). UTF-8 mit Byte-Order-Mark, Trennzeichen Semikolon, Zeilenende CRLF, damit Excel Umlaute richtig öffnet. Kopfzeile `Titel;Komponist;Arrangeur;Verlag;GEMA-Werknummer;Dauer`, dann eine Zeile je Stück in Setlist-Reihenfolge. Dauer als `M:SS`. Zwischenüberschriften fehlen, es gibt keine Summenzeile. Eine gespielte Setlist liefert den eingefrorenen Stand. Zellen, die mit `=`, `+`, `-`, `@`, Tab oder Zeilenumbruch beginnen, bekommen ein vorangestelltes `'` (Schutz vor Formel-Einschleusung).
- **Fehler:** `404`

### GET /api/v1/g/{slug}/setlists/{setlist_id}/toc

Das Inhaltsverzeichnis einer Repertoire-Mappe als PDF (neu, #408). Andere Setlists haben keins.

- **Rolle:** Mitglied. **Modul:** `noten`.
- **Antwort `200`:** `application/pdf` als Anhang „Inhaltsverzeichnis <Name>.pdf“ (unsichere Zeichen im Namen werden zu `-`), A4, `Cache-Control: private, no-store`. Inhalt: Titel „Inhaltsverzeichnis“, Name der Mappe, Logo der Gruppe, die Stücke in zwei Spalten, je Überschrift der Setlist ein Abschnitt, unten „Stand <Monat Jahr>“.
- **Fehler:** `404` (Nicht-Mitglied, fremde Gruppe oder Setlist, Setlist ist keine Repertoire-Mappe, Modul aus), `429` bei mehr als 30 Abrufen je Minute und Nutzer (Begrenzung „toc“, gemeinsam mit der Seite, `Retry-After` nennt die Sekunden)

---

## Noten: Meine Mappe

„Meine Mappe“ sammelt für ein Mitglied die Stimmen **seiner** Instrumente (Profil in der Weboberfläche) für eine Setlist, in der Reihenfolge der Setlist. Dazu zählen Stimmen, deren Instrument passt und deren Nummer passt oder fehlt (eine Stimme ohne Nummer gehört zu jeder Nummer, und umgekehrt). Sie nutzt die aktuellen Einträge der Setlist, auch bei gespielten.

### PUT /api/v1/g/{slug}/folder/recordings

Zeigt oder verbirgt in „Meine Mappe“ den Link zur Aufnahme jedes Stücks (#530, #922). Die Wahl hängt am Benutzer, nicht an Gruppe oder Setlist, und gilt in jeder Mappe und auf jedem Gerät. `show_recordings` in `GET /me` zeigt sie.

- **Rolle:** Mitglied. **Modul:** `noten`.
- **Body:** [`ShowRecordingsIn`](modelle.md#showrecordingsin)
- **Antwort `200`:** [`ShowRecordingsIn`](modelle.md#showrecordingsin) mit der gespeicherten Wahl
- **Fehler:** `401`, `404` (keine Mitgliedschaft, fremde Gruppe, Modul `noten` aus), `422` (`show` fehlt oder ist kein Wahrheitswert)

### GET /api/v1/g/{slug}/sync

Was sich in der Gruppe seit dem letzten Abgleich geändert hat: neue und geänderte Notensätze (mit allen Dateien und deren Prüfsummen) und Setlists, dazu gelöschte. Die Grundlage der Offline-Mappe der App, siehe [Offline-Abgleich](ablaeufe.md#offline-abgleich).

- **Rolle:** Mitglied. **Modul:** `noten`.
- **Query:** `since` = Cursor aus der vorigen Antwort (weggelassen oder leer: vollständiger Abgleich), `limit` = Einträge je Seite, 1 bis 1000, Standard 200 (Notensätze, Setlists und Löschungen zusammen).
- **Antwort `200`:** [`ScoreSyncOut`](modelle.md#scoresyncout). Die Einträge kommen in der Reihenfolge ihrer Änderung, ein Objekt höchstens einmal je Seite mit seinem aktuellen Stand. Ein Notensatz zählt als geändert, wenn sich er selbst, eine seiner Dateien, sein Stück oder seine Ausleihe (Ausgabe, Verlängerung, Rückgabe) ändert oder er seinen Kurzlink bekommt (`short_code`, #1339: beim ersten Abruf des Notensatzes oder beim Druck eines Etiketts), eine Setlist, wenn sich sie selbst, ein Eintrag oder das Stück eines Eintrags ändert. `has_more` wahr heißt: sofort mit `cursor` weiter abfragen.
- **Fehler:** `410` mit dem Code `cursor_expired`, wenn der Cursor zu alt ist (Löschungen werden 90 Tage aufbewahrt), nicht zu dieser Gruppe passt oder unlesbar ist, und wenn sich seitdem die eigenen Rechte in der Gruppe oder die eigenen Instrumente geändert haben (#1062, davon hängen `loan` und `own` ab). Auch ein Update des Servers kann das einmal auslösen, wenn es ein Feld ergänzt, das für alle Notensätze gebraucht wird (`short_code`, #1339). Die App macht dann einen vollständigen Abgleich ohne `since`. `422` für ein `limit` außerhalb des Bereichs.

### GET /api/v1/g/{slug}/folder/{setlist_id}

Welche Stimmen in die Mappe gehören und zu welchen Stücken eine fehlt.

- **Rolle:** Mitglied (jedes Mitglied, für seine eigenen Instrumente). **Modul:** `noten`.
- **Query:** `part` (optional, neu, #392): Schlüssel einer Stimme aus `GET …/parts`. Dann gilt die Mappe dieser Stimme statt der eigenen Instrumente. Nur mit `noten.schreiben`.
- **Query:** `since` (Datum `YYYY-MM-DD`, optional, neu, #408): Nur Stücke, die am oder nach diesem Tag zur Setlist hinzugekommen sind (`added_at`, in Ortszeit). Die Nummern bleiben die der ganzen Setlist. `pieces`, `missing` und `page_count` betreffen dann nur diese Stücke, `since` steht in der Antwort.
- **Antwort `200`:** [`Folder`](modelle.md#folder), `part` nennt die gewählte Stimme (sonst `null`). Alle Stücke der Setlist stehen in `pieces`, nummeriert wie in der Setlist. Hat ein Stück keine passende Stimme, ist `files` leer und die Nummer steht in `missing`. Hat das Mitglied keine Instrumente eingetragen, ist `has_instruments` falsch und alle Stücke fehlen.
- Jede Stimme nennt ihren `download_path`. Das ist der Pfad des Einzel-Downloads (`GET /scores/{id}/files/{file_id}`), den die App mit demselben Token lädt. So lädt sie die Mappe stückweise und kann sie offline halten.
- **Fehler:** `404` (Nicht-Mitglied, fremde Gruppe oder Setlist, Modul aus, unbekannte `part`), `403` (`part` ohne `noten.schreiben`), `422` (`since` ist kein Datum)
- **Ablauf für neue Stücke (#408):** Die App holt erst die neuen Stücke mit PDFs (`GET …/forscore?since=<Datum>`), danach die ganze Mappe ohne PDFs (`GET …/forscore?pdfs=false`), damit forScore die Zeilen der alten Stücke mit den schon vorhandenen PDFs verbindet.

### GET /api/v1/g/{slug}/folder/{setlist_id}/parts

Die Stimmen einer Setlist, aus denen ein Notenwart die Mappe eines anderen Instruments laden kann (neu, #392).

- **Rolle:** Berechtigung `noten.schreiben`. **Modul:** `noten`.
- **Antwort `200`:** Liste von [`FolderPart`](modelle.md#folderpart). Der `key` ist der Wert für `part` bei `folder`, `download` und `forscore`.
- **Fehler:** `403` (ohne `noten.schreiben`), `404` (Nicht-Mitglied, fremde Gruppe oder Setlist, Modul aus)

### GET /api/v1/g/{slug}/folder/{setlist_id}/download

Die ganze Mappe als eine Datei.

- **Rolle:** Mitglied. **Modul:** `noten`.
- **Query:** `format` = `pdf` (Standard, ein zusammengeführtes PDF mit einem Lesezeichen je Stück) oder `zip` (einzelne PDFs, benannt `01_<Archivnr>_<Titel>_<Stimme>.pdf` mit der Nummer des Stücks vorn).
- **Query:** `part` (optional, neu, #392): wie bei `GET …/folder/{setlist_id}`, nur mit `noten.schreiben`.
- **Query:** `since` (Datum `YYYY-MM-DD`, optional, neu, #408): wie bei `GET …/folder/{setlist_id}`. Die Datei heißt dann `Mappe_<Setlist>_neu-seit-YYYY-MM-DD.pdf` bzw. `.zip`, auch bei Aufträgen mit `background=true`. Bei Repertoire-Mappen behält das Inhaltsverzeichnis die ganze Mappe.
- **Query:** `metadata` (Wahrheitswert, Standard `false`, neu, #345): Ohne Angabe enthalten PDF und ZIP die Stimmen, wie sie gespeichert sind. Mit `true` trägt das zusammengeführte PDF den Namen der Setlist als `Title` (mit `since` „<Setlist> – neu seit TT.MM.JJJJ“) und jedes PDF im ZIP die Metadaten seiner Stimme (siehe `metadata` beim Einzel-Download).
- **Query:** `background` (Wahrheitswert, Standard `false`, neu, #408): Mit `true` kann der Client auf einen Auftrag warten. Ist die Mappe groß (über 30 MB) und noch nicht gebaut, antwortet der Server mit `202` (siehe unten), und der Worker baut sie im Hintergrund. Mit `background=true` tragen die Dateien immer die Metadaten, wie mit `metadata=true`, auch wenn die Datei sofort kommt, weil sie schon im Zwischenspeicher liegt oder klein ist. Höchstens drei Aufträge eines Mitglieds sind gleichzeitig offen, ein weiterer bekommt `409`. Ohne `background` ändert sich nichts.
- **Antwort `202` (nur mit `background=true`, #408):** [`FolderExportOut`](modelle.md#folderexportout) und der Header `Location` mit dem Pfad des Auftrags (`status_path`). Ablauf: `status_path` abfragen, bis `status` = `done` und `file_path` gesetzt ist, dann die Datei von `file_path` holen.
- **Antwort `200`:** `application/pdf` oder `application/zip` als Anhang (`Mappe_<Setlist>.pdf` / `.zip`), `Cache-Control: private, no-store`, mit `Content-Length` und `ETag`. Eine Mappe mit denselben Stimmen baut der Server nur einmal und liefert sie danach aus einem Zwischenspeicher, ein abgebrochener Download lässt sich mit `Range: bytes=<start>-` fortsetzen (Antwort `206`).
- **Metadaten:** Nur mit `metadata=true` (siehe oben). Größe und `ETag` gelten dann für die gelieferte Datei, die Stimmen im ZIP können von `size_bytes` und `sha256` der gespeicherten Dateien abweichen. Ohne `metadata` entsprechen die Stimmen den gespeicherten Dateien.
- **Inhaltsverzeichnis (#408):** Nur bei Repertoire-Mappen (`kind` = `repertoire`) beginnt die Datei mit dem Inhaltsverzeichnis (siehe `GET …/setlists/{setlist_id}/toc`): das PDF hat es als erste Seiten mit einem Lesezeichen, das ZIP als Datei `00_<Name>.pdf`. Andere Setlists bleiben unverändert.
- **Fehler:** `409` (keine Stimme der eigenen Instrumente, nichts zu laden, oder die Stimmen sind zusammen größer als 500 MB und damit auch für den Worker zu groß), `404` (unbekannt, eine Datei fehlt im Speicher oder `part` unbekannt), `403` (`part` ohne `noten.schreiben`), `422` (unbekanntes `format` oder `since` ist kein Datum)

### GET /api/v1/g/{slug}/folder/{setlist_id}/forscore

Die Mappe als forScore-Setlist (`.4ss`) zum Öffnen in forScore (neu, #392).

- **Rolle:** Mitglied (für die eigenen Instrumente), mit `part` zusätzlich `noten.schreiben`. **Modul:** `noten`.
- **Query:** `pdfs` (Wahrheitswert, Standard `true`): Mit `true` enthält die Datei die PDFs, mehrere Dateien einer Stimme sind zusammengefügt. Das zählt als Download und unterliegt dem Rate-Limit `forscore` (10 Aufrufe je 60 Sekunden und Benutzer, danach `429`). Mit `false` enthält sie nur die Zeilen, forScore verbindet sie über gleiche Dateinamen mit PDFs, die schon auf dem Gerät liegen.
- **Query:** `part` (optional): wie bei `GET …/folder/{setlist_id}`, nur mit `noten.schreiben`.
- **Query:** `since` (Datum `YYYY-MM-DD`, optional, neu, #408): wie bei `GET …/folder/{setlist_id}`. Die forScore-Setlist heißt dann „<Setlist> – neu seit TT.MM.JJJJ“ (`….4ss`) und ist in forScore eine eigene Setlist neben der ganzen Mappe. Überschriften ohne neue Stücke entfallen, bei Repertoire-Mappen bleibt das Inhaltsverzeichnis der ganzen Mappe der erste Eintrag.
- **Query:** `background` (Wahrheitswert, Standard `false`, neu, #408): wie bei `GET …/download`, wirkt nur mit `pdfs=true`. Ein großer Export, der noch nicht gebaut ist, antwortet mit `202` und [`FolderExportOut`](modelle.md#folderexportout) samt `Location`. Das Rate-Limit `forscore` gilt auch für diesen Aufruf.
- **Antwort `200`:** `application/octet-stream` als Anhang, `Content-Disposition` mit dem Namen der Setlist (`<Setlist>.4ss`, mit `part` `<Setlist> – <Stimme>.4ss`). Jede Stimme ist eine Zeile „<Stück> – <Stimme>“ mit Titel, Komponist, Genre, Stichwörtern, Schwierigkeit, Dauer, Tempo, Taktart, Tonart, Label (Instrument) und Bibliothek (Gruppe). Ein Stück ohne Stimme und jede Überschrift der Setlist stehen als Trenner darin. Bei gespielten Setlists kommen Titel und Angaben aus dem Snapshot.
- **Inhaltsverzeichnis (#408):** Bei Repertoire-Mappen (`kind` = `repertoire`) ist es der erste Eintrag der forScore-Setlist, andere Setlists bleiben unverändert.
- **Fehler:** `409` (keine Stimme, oder die PDFs sind zusammen größer als 100 MB, mit `background=true` erst über 500 MB), `404` (Datei fehlt im Speicher, Nicht-Mitglied, fremde Gruppe oder Setlist, Modul aus, unbekannte `part`), `403` (`part` ohne `noten.schreiben`), `422` (`since` ist kein Datum), `429` (Rate-Limit, nur mit `pdfs=true`)

### GET /api/v1/g/{slug}/folder/{setlist_id}/exports/{export_id}

Stand eines Auftrags, den ein Download mit `background=true` angelegt hat (neu, #408).

- **Rolle:** Mitglied, das den Auftrag angelegt hat. **Modul:** `noten`.
- **Antwort `200`:** [`FolderExportOut`](modelle.md#folderexportout). `file_path` ist erst gesetzt, wenn die Datei geholt werden kann (`status` = `done` und noch im Zwischenspeicher). Bei `failed` nennt `message` den Grund.
- **Fehler:** `404` (Auftrag eines anderen Mitglieds, einer anderen Setlist oder Gruppe, unbekannte Id, Nicht-Mitglied, Modul aus)

### GET /api/v1/g/{slug}/folder/{setlist_id}/exports/{export_id}/file

Die fertige Datei eines Auftrags (neu, #408).

- **Rolle:** Mitglied, das den Auftrag angelegt hat. **Modul:** `noten`.
- **Antwort `200`:** je nach Format des Auftrags `application/pdf`, `application/zip` oder `application/octet-stream` (`.4ss`) als Anhang, wie bei `download` und `forscore`. Das zählt als Download.
- **Fehler:** `404` (Auftrag fremd oder unbekannt, noch nicht fertig, oder die Datei ist aus dem Zwischenspeicher verschwunden: dann den Download neu anfordern, Nicht-Mitglied, Modul aus)

---

## Noten: Fehlende Noten

Wer eine Stimme auf Papier braucht, weil sie verloren ging oder weil jemand nicht selbst drucken kann (#1467). Der Notenwart sieht alle Anfragen der Gruppe und trägt selbst welche ein, ein Mitglied fragt unter `…/part-requests/mine` für sich an und liest dort, wie weit sie sind. Eine E-Mail verschickt Tutti dazu nicht: Was bereit liegt, steht in „Für mich“ (Block `my-part-requests` in [`GET …/mine/blocks`](#get-apiv1gslugmineblocks)). Erledigte und abgelehnte Anfragen löscht Tutti nach einem Jahr.

### GET /api/v1/g/{slug}/part-requests

Listet die fehlenden Noten der Gruppe, nach Person oder nach Stück geordnet.

- **Rolle:** Notenwart (`noten.schreiben`). **Modul:** `noten`.
- **Vorläufig:** kann sich noch ändern, siehe [Versionierung](README.md#versionierung).
- **Query:** `which` ([`PartRequestFilter`](modelle.md#partrequestfilter), Standard `pending`), `q` (Text im Namen oder Titel, höchstens 200 Zeichen), `membership_id` (nur dieses Mitglied), `score_set_id` (nur dieser Notensatz), `sort` ([`PartRequestSort`](modelle.md#partrequestsort), Standard `person`), `page`, `per_page`.
- **Antwort `200`:** [`PartRequestPage`](modelle.md#partrequestpage). `files` nennt die PDFs der Stimme im Archiv, ist die Liste leer, muss der Notenwart die Noten anders besorgen.
- **Fehler:** `403` ohne `noten.schreiben`, `404` (Nicht-Mitglied, fremde Gruppe, Modul aus), `422` für einen ungültigen Parameter.

### POST /api/v1/g/{slug}/part-requests

Trägt eine oder mehrere Stimmen ein, die jemand braucht. Entweder alle oder keine.

- **Rolle:** Notenwart (`noten.schreiben`). **Modul:** `noten`.
- **Vorläufig:** kann sich noch ändern, siehe [Versionierung](README.md#versionierung).
- **Body:** [`PartRequestsIn`](modelle.md#partrequestsin). Die Person ist `membership_id` oder `person_name`. Passt der Name auf genau ein Mitglied, gilt die Anfrage für das Mitglied, sonst bleibt er ein Text.
- **Antwort `201`:** Liste von [`PartRequestOut`](modelle.md#partrequestout) in der Reihenfolge von `items`.
- **Fehler:** `403` ohne `noten.schreiben`, `404` (Nicht-Mitglied, fremde Gruppe, Modul aus), `409` mit `already_exists`, wenn das Mitglied auf dieselbe Stimme desselben Notensatzes schon wartet, oder `limit_reached` bei mehr als 200 offenen Anfragen des Mitglieds, `422` ohne Person, ohne Stück oder mit unbekanntem Mitglied, Notensatz oder Instrument. `errors` nennt das Feld (`items.0.title`).

### POST /api/v1/g/{slug}/part-requests/status

Setzt den Status einer oder mehrerer Anfragen, etwa „liegt bereit“. Entweder alle oder keine. Jeder Wechsel ist erlaubt, auch zurück.

- **Rolle:** Notenwart (`noten.schreiben`). **Modul:** `noten`.
- **Vorläufig:** kann sich noch ändern, siehe [Versionierung](README.md#versionierung).
- **Body:** [`PartRequestStatusIn`](modelle.md#partrequeststatusin). `answer` gehört zum neuen Status: Fehlt sie, verschwindet die frühere. Beim Ablehnen ist sie Pflicht.
- **Antwort `200`:** Liste von [`PartRequestOut`](modelle.md#partrequestout), nach Person und Stück.
- **Fehler:** `403` ohne `noten.schreiben`, `404` (eine Anfrage ist unbekannt oder gehört einer fremden Gruppe, Nicht-Mitglied, Modul aus), `409` mit `already_exists`, wenn eine erledigte Anfrage wieder geöffnet wird und das Mitglied dieselbe Stimme inzwischen neu angefragt hat, `422` ohne `answer` bei `declined` oder bei zu langem Text.

### GET /api/v1/g/{slug}/part-requests/print.pdf

Fügt die PDFs der gewählten Anfragen zu einer Datei zum Drucken zusammen, nach Person und Stück. Anfragen ohne PDF im Archiv fehlen darin. Das zählt als Download.

- **Rolle:** Notenwart (`noten.schreiben`). **Modul:** `noten`.
- **Vorläufig:** kann sich noch ändern, siehe [Versionierung](README.md#versionierung).
- **Query:** `request_ids` (UUID, mehrfach, 1 bis 100).
- **Antwort `200`:** `application/pdf`, im Browser angezeigt (`inline`).
- **Fehler:** `403` ohne `noten.schreiben`, `404` (eine Anfrage ist unbekannt oder gehört einer fremden Gruppe, Nicht-Mitglied, Modul aus), `409` mit `nothing_to_download`, wenn keine Anfrage eine PDF hat, oder `limit_reached`, wenn die Stimmen zusammen mehr als 30 MB haben, `422` ohne `request_ids` oder mit zu vielen, `429` über der Grenze `slips` (`Retry-After` nennt die Sekunden).

### DELETE /api/v1/g/{slug}/part-requests/{request_id}

Löscht eine Anfrage in jedem Status, zum Beispiel eine versehentlich eingetragene.

- **Rolle:** Notenwart (`noten.schreiben`). **Modul:** `noten`.
- **Vorläufig:** kann sich noch ändern, siehe [Versionierung](README.md#versionierung).
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `noten.schreiben`, `404` (Anfrage unbekannt oder einer fremden Gruppe, Nicht-Mitglied, Modul aus).

### GET /api/v1/g/{slug}/part-requests/mine

Listet, was das Mitglied angefragt hat oder was der Notenwart für das Mitglied eingetragen hat: zuerst, was bereit liegt, dann das Offene, dann das Erledigte.

- **Rolle:** Mitglied. **Modul:** `noten`.
- **Vorläufig:** kann sich noch ändern, siehe [Versionierung](README.md#versionierung).
- **Query:** `page`, `per_page`.
- **Antwort `200`:** [`PartRequestPage`](modelle.md#partrequestpage).
- **Fehler:** `404` (Nicht-Mitglied, auch ein App-Admin ohne Mitgliedschaft, fremde Gruppe, Modul aus).

### POST /api/v1/g/{slug}/part-requests/mine

Fragt eine oder mehrere Stimmen auf Papier an. Entweder alle oder keine.

- **Rolle:** Mitglied. **Modul:** `noten`.
- **Vorläufig:** kann sich noch ändern, siehe [Versionierung](README.md#versionierung).
- **Body:** [`MyPartRequestsIn`](modelle.md#mypartrequestsin). Ohne `instrument_id` gilt das Instrument aus dem Profil, samt seiner Stimmung und Stimme, wo `tuning` und `part` fehlen, bei mehreren Instrumenten zuerst eines, zu dem der Notensatz eine PDF hat. Für ein Stück, das nicht im Archiv steht, reicht `title`.
- **Antwort `201`:** Liste von [`PartRequestOut`](modelle.md#partrequestout) in der Reihenfolge von `items`.
- **Fehler:** `404` (Nicht-Mitglied, auch ein App-Admin ohne Mitgliedschaft, fremde Gruppe, Modul aus), `409` mit `already_exists` für eine schon angefragte Stimme oder `limit_reached` bei mehr als 200 offenen Anfragen, `422` ohne Stück oder mit unbekanntem Notensatz oder Instrument. `errors` nennt das Feld.

### DELETE /api/v1/g/{slug}/part-requests/mine/{request_id}

Zieht eine eigene Anfrage zurück, solange sie offen ist.

- **Rolle:** Mitglied. **Modul:** `noten`.
- **Vorläufig:** kann sich noch ändern, siehe [Versionierung](README.md#versionierung).
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `404` (Anfrage unbekannt oder eines anderen Mitglieds, Nicht-Mitglied, Modul aus), `409` mit `closed`, sobald der Notenwart sie bearbeitet hat.

---

## Noten: Bestandsimport

### POST /api/v1/g/{slug}/stock-import

Prüft eine Tabelle mit dem vorhandenen Bestand (CSV oder Excel) und legt auf Wunsch die Notensätze an. Die Datei wird nicht gespeichert.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Body:** `multipart/form-data`

| Feld | Pflicht | Bedeutung |
|---|---|---|
| `file` | ja | CSV (Trennzeichen Semikolon, Komma, Tab oder `\|`, UTF-8 oder Windows-1252) oder Excel (`.xlsx`, nur das erste Blatt). Die Art folgt der Endung. Die erste Zeile enthält die Überschriften |
| `mapping` | nein | JSON-Objekt: Feldschlüssel auf Spaltenindex (ab 0) oder Spaltenüberschrift. Ohne Angabe rät der Server die Zuordnung aus den Überschriften |
| `dry_run` | nein | `true` (Standard) prüft nur, `false` legt an |

Feldschlüssel: `title` (Pflicht), `composer`, `arranger`, `publisher`, `genre`, `archive_number`, `storage_location`, `duration` (Minuten oder `M:SS`), `gema_work_number`, `difficulty`, `tags` (kommagetrennt).
- **Grenzen:** höchstens 2000 Zeilen (ohne Überschrift), 40 Spalten, 500 Zeichen je Zelle. Leere Zeilen zählen nicht.
- **Prüfung je Zeile** (`rows[].action`):

| Wert | Bedeutung |
|---|---|
| `create` | Neues Stück und neuer Notensatz |
| `reuse` | Das Stück gibt es im Katalog (gleicher Titel, Komponist und Arrangeur, ohne Groß-/Kleinschreibung und Akzente), es wird verwendet statt ein Duplikat anzulegen |
| `skip` | Wird nicht angelegt: dasselbe Stück steht ohne Archivnummer schon einmal in der Datei, oder die Gruppe hat es schon und die Zeile hat keine Archivnummer |
| `error` | Wird nicht angelegt: Titel fehlt, Dauer ungültig, Archivnummer in der Gruppe oder in der Datei doppelt |

`messages` nennt die Gründe (deutsch), `row` ist die Zeilennummer wie in einer Tabellenkalkulation (Überschrift = Zeile 1).
- **Antwort `200`:** [`ImportResult`](modelle.md#importresult). `importable` zählt `create` und `reuse`. Mit `dry_run=false` legt der Server alle diese Zeilen in **einer Transaktion** an (`created`), Zeilen mit `error` oder `skip` bleiben draußen. Neue Notensätze haben den Status `missing`, weil noch keine Stimmen da sind.
- **Fehler:** `422` (Datei nicht lesbar, leer oder zu groß, `mapping` kein JSON-Objekt oder mit unbekanntem Feld oder unbekannter Spalte, Pflichtfeld `title` nicht zugeordnet, Grenzen überschritten), `409` (eine Archivnummer wurde während des Anlegens vergeben, nichts wurde angelegt), `413`, `429` bei zu vielen Uploads desselben Nutzers (Begrenzung „upload“, gemeinsam mit den übrigen Uploads, `Retry-After` nennt die Sekunden)

## Noten: forScore-Abgleich

Gleicht ein forScore-Backup (`.4sb`) oder einen Setlist-Export (`.4ss`) mit dem Bestand der Gruppe ab (#391). Es entstehen **keine Notensätze**: Werke ohne Notensatz werden nur gemeldet. Geschrieben werden leere Felder vorhandener Stücke und, auf Wunsch, Setlists als Entwurf. Ablauf für die App: [forScore-Backup mit dem Bestand abgleichen](ablaeufe.md#forscore-backup-mit-dem-bestand-abgleichen).

Allgemeine Regeln für beide Endpunkte:

- **Rechte:** Berechtigung `noten.schreiben` (Notenwart). Ohne sie `403`, für Nicht-Mitglieder `404`. Ist das Modul `noten` in der Gruppe ausgeschaltet, antworten beide mit `404`. In einem nur lesbaren Konto (`read_only`) ist Schreiben gesperrt.
- **Begrenzung:** beide zählen zur Begrenzung „upload“ (gemeinsam mit den übrigen Uploads), bei Überschreitung `429` mit `Retry-After`.
- **Fehlerformat:** `422`, `message` kann die App anzeigen.

### POST /api/v1/g/{slug}/forscore-sync/read

Liest die forScore-Datei in JSON. Die Datei wird nicht gespeichert, PDFs eines Exports werden verworfen.

- **Rolle:** Notenwart (`noten.schreiben`). **Modul:** `noten`.
- **Body:** `multipart/form-data` mit dem Feld `file` (`.4sb` oder `.4ss`).
- **Antwort `200`:** [`SourceRead`](modelle.md#sourceread). `source` wird unverändert an `POST /forscore-sync` zurückgegeben. `library` und `setlists` sind Vorschläge: die Bibliothek, die wie die Gruppe heißt, sonst die größte; bei einem Setlist-Export dessen Setlist, bei einem Backup keine.
- **Fehler:** `422`, wenn die Datei keine forScore-Datei oder zu groß ist, `429` beim Limit. Ein Backup mit PDFs ist hier kein Fehler, anders als bei `POST /g/{slug}/imports`, das Backups mit `422` ablehnt.

### POST /api/v1/g/{slug}/forscore-sync

Vergleicht die gelesene Datei mit dem Bestand und schreibt auf Wunsch. Der Body ist reines JSON, der Aufruf geht deshalb auch über `call_api` des MCP-Servers.

- **Rolle:** Notenwart (`noten.schreiben`). **Modul:** `noten`.
- **Body:** [`SyncRequest`](modelle.md#syncrequest) (JSON)

| Feld | Pflicht | Bedeutung |
|---|---|---|
| `source` | ja | `source` aus der Antwort von `…/read`. Der Server prüft es wie eine Datei, Änderungen umgehen die Prüfungen nicht |
| `library` | nein | Bibliothek, deren PDFs zählen, `null` für alle |
| `setlists` | nein | Indexe der Setlists (aus `source.setlists`), die angelegt werden sollen |
| `decisions` | nein | Entscheidungen je Werk, Schlüssel ist `works[].key` eines früheren Berichts (siehe unten) |
| `prefer_forscore` | nein | `true` übernimmt für jedes Feld forScores Wert, auch wenn Tutti einen abweichenden hat. Standard `false` |
| `seen` | nein | `seen` aus dem Bericht, nach dem entschieden wurde (siehe unten) |
| `dry_run` | nein | `true` (Standard) berichtet nur, `false` schreibt |

- **Gleichzeitige Änderung** (#1304): Mit `seen` aus dem letzten Bericht bleibt ein Wert, den seitdem jemand geändert oder geleert hat, stehen, auch bei `take` und `prefer_forscore`. Die Antwort kennzeichnet ihn in `changes` mit `changed` = `true`, alles andere wird geschrieben. Ohne `seen` zählen die Werte, die beim Schreiben gespeichert sind.
- **Entscheidung je Werk** ([`WorkDecision`](modelle.md#workdecision)): `score_set_id` weggelassen behält die automatische Zuordnung, `null` ordnet das Werk keinem Notensatz zu, eine UUID wählt einen Notensatz der Gruppe. `take` nennt die Feldnamen, deren forScore-Wert einen abweichenden Wert in Tutti ersetzt. Leere Felder werden immer gefüllt, abweichende bleiben sonst unberührt.
- **Schreiben (`dry_run: false`):** Alles in einer Transaktion. Die gewählten Setlists entstehen als **Entwurf** (Status `geplant`, erster Typ der Gruppe), Zeilen zu Werken mit Notensatz verweisen darauf, die übrigen werden Hinweiszeilen (Überschriften): „Nicht zugeordnet: <Titel>“ für ein unsicheres Werk (Kandidaten, aber keine Wahl), „Nicht im Bestand: <Titel>“ für ein Werk ohne Kandidaten. Werke ohne Notensatz bleiben unberührt.
- **Antwort `200`:** [`SyncResultOut`](modelle.md#syncresultout). Mit `dry_run` sind `pieces_changed` = 0 und `created_setlist_ids` leer, der Bericht zeigt, was geschehen würde.
- **Fehler:** `422` bei kaputtem `source`, unbekannter Bibliothek, einer Setlist, die es in der Datei oder der gewählten Bibliothek nicht gibt, oder einem Notensatz einer anderen Gruppe (auch in `decisions`) oder einer Quelle über den Grenzen (höchstens 5000 Dateien, 500 Setlists, 1000 Zeilen je Setlist und 20000 Zeilen über alle Setlists zusammen). `errors` nennt das Feld, etwa `setlists.0` oder `decisions.<key>.score_set_id`. `429` beim Limit.

---

## Import-Assistent

Der Import-Assistent zerlegt PDFs (einzelne Stimmen oder ein Gesamt-PDF) in Stimmen. Das Hochladen erzeugt einen **Auftrag**, der im Hintergrund läuft: Text der Seitenköpfe lesen (Textebene oder OCR), Seiten Stimmen zuordnen, Titel, Komponist und Arrangeur vorschlagen. Danach prüft ein Notenwart das Ergebnis und bestätigt es. Erst die Bestätigung speichert Notensätze und Stimmen. Ablauf: [ablaeufe.md](ablaeufe.md#import-assistent).

### GET /api/v1/g/{slug}/imports

Listet die Aufträge der Gruppe, den neuesten zuerst.

- **Rolle:** Notenwart. **Modul:** `import`.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`ImportJobPage`](modelle.md#importjobpage)

### POST /api/v1/g/{slug}/imports

Lädt ein oder mehrere PDFs oder forScore-Setlist-Exporte hoch, je PDF entsteht ein Auftrag in der Warteschlange.

- **Rolle:** Notenwart. **Modul:** `import`.
- **Body:** `multipart/form-data` mit dem Feld `files` (mehrfach für mehrere Dateien). Jede Datei muss ein gültiges, nicht verschlüsseltes PDF oder ein forScore-Setlist-Export sein (siehe unten). Optional das Feld `target_score_set_id` (UUID eines Notensatzes der Gruppe): Alle Aufträge dieses Aufrufs merken sich den Notensatz als Ziel, `ImportJobOut.target_score_set_id` nennt ihn und `target_score_sets` der Prüfung bietet ihn zuerst an. Für die PDFs eines forScore-Exports gilt `target_score_set_id` nicht.
- **forScore-Setlist-Export (`.4ss`, #390):** Erkannt wird er an der Endung `.4ss` oder an gzip-Daten. Je `.4ss` entsteht eine **geplante Setlist** (erster Typ der Gruppe, Name = Dateiname ohne `.4ss`): Trenner werden Überschriften, jedes Stück zunächst eine Hinweiszeile „Noch nicht importiert: <Titel>“, Zeilen ohne PDF im Export heißen „Ohne PDF im Export: <Titel>“. Je PDF im Export entsteht ein Auftrag mit `source` = `forscore` und `setlist_id` der Setlist. Die Aufträge stehen in der Antwortliste. Wer einen Export hochlädt, braucht zusätzlich die Berechtigung `noten.schreiben`.
- **Antwort `201`:** Liste von [`ImportJobOut`](modelle.md#importjobout) mit `status` = `queued`, in der Reihenfolge der Dateien (bei einem Export die Aufträge seiner PDFs an der Stelle der Datei)
- **Fehler:** `422`, wenn eine Datei kein gültiges PDF oder zu groß ist (`message` nennt den Dateinamen, `errors` die Stelle der Datei, etwa `files.1`). Dateien davor bleiben angenommen, ab der fehlerhaften wird nichts mehr verarbeitet. `404`, wenn `target_score_set_id` kein Notensatz der Gruppe ist (dann wird nichts angenommen). `422` auch für ein forScore-Backup (`.4sb`, wird nicht angenommen, nur Setlist-Exporte `.4ss`; der Text verweist auf den [forScore-Abgleich](#noten-forscore-abgleich)), für einen kaputten `.4ss`-Export und für einen Export mit mehr als 200 PDFs (dann entsteht keine Setlist). `403`, wenn ein Setlist-Export ohne `noten.schreiben` hochgeladen wird (aus dem Export wird nichts angelegt, Dateien davor bleiben angenommen). `409` mit Fehlercode `quota_exceeded`, wenn der Speicher oder die Importseiten des Monats aufgebraucht sind (Dateien davor bleiben angenommen; ist das Kontingent schon vor einem Export voll, entsteht keine Setlist, läuft es mitten im Export aus, bleiben die Setlist und die bis dahin angelegten Aufträge bestehen). `413` bei zu großer Gesamtanfrage.

### GET /api/v1/g/{slug}/imports/{job_id}

Ein Auftrag, zum Abfragen des Fortschritts (alle paar Sekunden, solange `status` `queued` oder `running` ist). Solange er wartet, nennt `queue_position` seinen Platz in der Warteschlange der Gruppe.

- **Rolle:** Notenwart. **Modul:** `import`.
- **Antwort `200`:** [`ImportJobOut`](modelle.md#importjobout)
- **Fehler:** `404`

### DELETE /api/v1/g/{slug}/imports/{job_id}

Verwirft einen Auftrag samt hochgeladenem PDF und allen Zwischenergebnissen. Der Weg für „Abbrechen“ und für fehlgeschlagene Aufträge.

- **Rolle:** Notenwart. **Modul:** `import`.
- **Antwort `204`**
- **Fehler:** `409`, solange der Auftrag läuft (`running`)

### GET /api/v1/g/{slug}/imports/{job_id}/review

Alles, was die Prüfung eines fertigen Auftrags braucht: gefundene Stimmen, Vorschläge und die Auswahlmöglichkeiten.

**Brechende Änderung (#1275):** `suggestion_confidence` und `confidence` sind Text statt einer Zahl.

- **Rolle:** Notenwart. **Modul:** `import`.
- **Antwort `200`:** [`Review`](modelle.md#review). Die `parts` stehen in der Reihenfolge im PDF. Eine Stimme ohne `instrument_id` wurde nicht erkannt (zum Beispiel ein Titelblatt) und muss zugeordnet oder verworfen werden. `uncertain` markiert Stimmen, die ein Mensch ansehen soll (Sicherheitswert unter 0,9 oder kein Instrument). `instruments` ist die vollständige Instrumentenliste für die Auswahl. `target_score_sets` nennt Notensätze der Gruppe, zu denen die Stimmen hinzugefügt werden können: zuerst das beim Hochladen gewählte Ziel (`target_score_set_id` des Auftrags), danach die Notensätze des Stücks, das der Katalog schon kennt (`suggested_piece_id`). Bei Aufträgen aus einem forScore-Export (`job.source` = `forscore`) werden `suggested_piece_id` und `target_score_sets` bei jedem Abruf neu im Katalog gesucht: Die zweite Stimme eines Stücks findet so das Stück, das mit der ersten angelegt wurde. `forscore` nennt die Angaben aus forScore (sonst `null`). Jeden anderen Notensatz findet die App über `GET /g/{slug}/scores` und gibt ihn bei `confirm` als `target_score_set_id` an.
- **Fehler:** `409`, solange der Auftrag nicht `done` ist (auch bei `failed`), `404`

### GET /api/v1/g/{slug}/imports/{job_id}/pages/{page}/preview.png

Eine kleine Vorschau (60 dpi, Graustufen) einer Seite des hochgeladenen PDFs, für die Prüfung.

- **Rolle:** Notenwart. **Modul:** `import`.
- **Pfad:** `page` ist die Seitennummer ab 1.
- **Antwort `200`:** `image/png`, `Cache-Control: private, max-age=3600`
- **Fehler:** `404` (die Seite gibt es nicht)

### POST /api/v1/g/{slug}/imports/{job_id}/confirm

Speichert den geprüften Import als Notensatz mit Stimmen und löscht den Auftrag.

- **Rolle:** Notenwart. **Modul:** `import`.
- **Body:** [`ConfirmBody`](modelle.md#confirmbody). Die App schickt die Stimmen so, wie sie nach der Prüfung aussehen: Instrument und Nummer geändert, Seiten umgehängt, Stimmen mit `discard` verworfen.
- **Ziel:**
  - `target_score_set_id` gesetzt: Die Stimmen kommen in diesen vorhandenen Notensatz der Gruppe, `title` und die übrigen Angaben werden ignoriert.
  - sonst `piece_id` gesetzt: neuer Notensatz zu diesem vorhandenen Stück.
  - sonst neuer Notensatz mit neuem Stück aus `title` (Pflicht), `composer`, `arranger`. `archive_number` gilt für einen neuen Notensatz.
  Neue Notensätze bekommen den Status `incomplete`.
- **Regeln:** Es muss mindestens eine Stimme übrig bleiben. Jede behaltene Stimme braucht ein Instrument und mindestens eine Seite, die Seiten müssen im PDF existieren, eine Seite darf nur in einer Stimme stehen, die Nummer liegt zwischen 1 und 99 (bei der Partitur ignoriert). Seiten, die in keiner Stimme stehen, werden verworfen. Jede Stimme wird aus dem PDF herausgeschnitten und als eigene Datei gespeichert, eine Stimme, die der Notensatz schon genau so hat, wird nicht doppelt gespeichert.
- **forScore-Aufträge (#390):** Tonart, Taktart, Tempo, Dauer, Genre, Stichwörter und Schwierigkeit aus `forscore` kommen ins Stück. Bei einem vorhandenen Stück des Kontos werden nur leere Felder gefüllt, der Referenzkatalog bleibt unverändert. Gehört der Auftrag zu einer Entwurfs-Setlist (`setlist_id`), wird deren Hinweiszeile zum Notensatz, aber nur, solange die Setlist noch geplant ist.
- **Synonyme:** Gibt eine Stimme `learn_synonym` mit, wird der Text als Synonym des Instruments gemerkt (nicht, wenn es ihn schon gibt oder er ein Instrumentenname ist, höchstens 60 Zeichen). So liest der nächste Import dieselbe Kopfzeile richtig.
- **Antwort `201`:** [`Confirmed`](modelle.md#confirmed). Der Auftrag und das hochgeladene PDF sind danach gelöscht, weitere Aufrufe zu ihm ergeben `404`, auch wenn zwei Aufrufe gleichzeitig kommen. `404` mit `already_done` kommt auch, wenn jemand den Notensatz direkt nach dem Speichern gelöscht hat (#1304), `message` sagt das dann.
- **Fehler:** `422` bei ungültiger Eingabe oder fremdem Zielnotensatz (`errors` nennt das Feld, bei einer Stimme mit ihrer Stelle in der Liste, etwa `parts.1.pages`), `409` mit `already_exists` bei vergebener Archivnummer. Dann wird **nichts** gespeichert und der Auftrag bleibt für einen neuen Versuch erhalten. `409`, solange der Auftrag nicht `done` ist.

---

## Inventar: Gegenstände und Kategorien

Das Inventar einer Gruppe hat feste **Bereiche** (`instrument`, `clothing`, `office`, `technology`, `event`, `other`, siehe [`AreaOut`](modelle.md#areaout)), jeder mit eigenen Zusatzfeldern, die im Feld `details` eines Gegenstands stehen. Innerhalb eines Bereichs ordnen **Kategorien** die Gegenstände. Die API benutzt dieselben Dienste wie die Weboberfläche.

**Brechende Änderung (03.12.2026, #466):** Der Bereich `sheet_music` („Noten & Zubehör“, Pfad `sheet-music`, Zusatzfelder `kind`, `title`, `publisher`) heißt jetzt `office` („Büromaterial“, Pfad `office-supplies`, einziges Zusatzfeld `kind` „Art“, Standardkategorie „Büromaterial“ mit Präfix `BM`). Das gilt überall, wo ein Bereich vorkommt: `area` in Gegenständen und Filtern, Importrolle `area:office`, Zählungen, Export, Statistikschlüssel `inventar.items_office` und `inventar.value_office` sowie der Leihbedingungs-Bereich `inventar.office`. Tutti ist in der Alpha, die Änderung geschah mit ausdrücklicher Erlaubnis ausnahmsweise innerhalb von `/api/v1`. Die Migration hat vorhandene Gegenstände umgezogen (Titel und Verlag stehen jetzt in der Bemerkung) und erzwingt einen vollständigen Offline-Abgleich. Ältere Kontoexporte lassen sich weiter importieren, der frühere Schlüssel wird auf `office` abgebildet.

**Brechende Änderung (03.12.2026, #494):** Der Bereich `uniform` („Uniformen“, Pfad `uniforms`) heißt jetzt `clothing` („Bekleidung“, Pfad `clothing`), weil Polos, Shirts, Hosen und Helme dazukommen. Zusatzfelder (`size`, `colour`, `cut`), Kürzel `U` und Standardkategorie „Uniform“ bleiben. Das gilt überall, wo ein Bereich vorkommt: `area` in Gegenständen, Kategorien und Filtern (auch der Standard von `GET …/inventory/sizes`), Importrolle `area:clothing`, Zählungen, Export, Etiketten, Statistikschlüssel `inventar.items_clothing` und `inventar.value_clothing` sowie der Leihbedingungs-Bereich `inventar.clothing`. Der alte Schlüssel `uniform` wird in der API nicht mehr angenommen (`422` bzw. `404` wie jeder unbekannte Bereich). Tutti ist in der Alpha, die Änderung geschah mit ausdrücklicher Erlaubnis ausnahmsweise innerhalb von `/api/v1`. Die Migration 0064 hat alle gespeicherten Schlüssel umgezogen und erzwingt einen vollständigen Offline-Abgleich. Ältere Kontoexporte und Inventarlisten lassen sich weiter importieren, `uniform` wird auf `clothing` abgebildet. Alte Adressen der Weboberfläche unter `/g/{slug}/inventory/uniforms…` leiten mit `308` auf `…/clothing…` weiter.

**Brechende Änderung (03.12.2026, #490):** Hersteller, Modell und Standort eines Gegenstands und der Shop in den Kaufdaten von Gegenständen und Notensätzen sind kein Freitext mehr. Sie werden nur noch aus Listen gewählt, die die Gruppe pflegt (`GET` und `PUT /g/{slug}/inventory/value-lists`, `GET` und `PUT /g/{slug}/shops`). Wer beim Anlegen oder Ändern einen Wert außerhalb der Liste sendet, bekommt `422` (`POST` und `PATCH …/inventory/items`, `POST` und `PUT …/scores`); ein Wert, den das Objekt schon hatte, bleibt erlaubt, bis jemand ihn ändert. Ein Modell braucht einen Hersteller aus der Liste und muss in dessen Modellliste stehen. Importe lehnen nie ab, sie tragen unbekannte Werte in die Listen ein. Die Vorschlagsfelder `inventar.manufacturer`, `inventar.model`, `inventar.location`, `inventar.purchase_shop` und `noten.purchase_shop` von `GET /g/{slug}/suggest/{field}` entfallen (`404`). Die Migration 0065 füllt die Listen aus den vorhandenen Werten (höchstens 200 je Liste, die häufigsten), sodass nach dem Update niemand ausgesperrt ist. Kontoexporte tragen die Listen unter `value_lists`, ältere Exporte lassen sich weiter importieren. Tutti ist in der Alpha, die Änderung geschah mit ausdrücklicher Erlaubnis ausnahmsweise innerhalb von `/api/v1`.

**Brechende Änderung (04.12.2026, #512):** Kategorien haben kein Feld `size_label` („Größenangabe“) mehr. Es fehlt in den Antworten von `GET …/inventory/sizes` und den Kategorien unter `…/inventory/items`; in Eingaben wird es ignoriert. Größen heißen überall „Größe“. Die Migration 0067 verwirft die gespeicherten Werte, ältere Kontoexporte lassen sich weiter importieren. Tutti ist in der Alpha, die Änderung geschah mit ausdrücklicher Erlaubnis ausnahmsweise innerhalb von `/api/v1`.

**Brechende Änderung (05.12.2026, #527):** Die Einheit eines Gegenstands (`unit`) ist kein Freitext mehr, sondern eine geschlossene Liste je Kategorie (`value_options.unit`). „Stück“ (oder leer) ist immer erlaubt. Eine andere Einheit gibt beim Anlegen und Ändern (`POST` und `PATCH …/inventory/items`) `422` am Feld `unit`, außer die Kategorie nennt `unit` in `free_fields` („Andere Einheiten erlauben“) oder der Gegenstand hatte genau diese Einheit schon. Ohne Kategorie ist nur „Stück“ möglich. Der Server speichert die Einheit in der Schreibweise der Liste (`paar` wird `Paar`). Kontoexporte tragen die Liste mit, ältere Exporte lassen sich weiter importieren. Tutti ist in der Alpha, die Änderung geschah mit ausdrücklicher Erlaubnis ausnahmsweise innerhalb von `/api/v1`.

**Brechende Änderung (11.12.2026, #735):** Die Reihenfolge der Bereiche der Übersicht ist fest und folgt der Seitenleiste („Für mich“, die Module in Modulreihenfolge, „Ausleihe“, „Weiteres“); ein Mitglied kann sie nicht mehr ändern. Das Feld `areas` von `PUT /g/{slug}/overview/preferences` entfällt (`OverviewPreferencesIn`); ein weiterhin gesendetes Feld ist seit #1111 `422`, eine früher gespeicherte Reihenfolge der Bereiche wirkt nicht mehr. Kacheln lassen sich weiter ordnen und ausblenden. Neu ist der Bereich `loans` („Ausleihe“) mit den Kacheln `loans` und `loan-people`, sichtbar wie das Menü gleichen Namens. Tutti ist in der Alpha, die Änderung geschah ausnahmsweise innerhalb von `/api/v1`.

**Brechende Änderung (12.12.2026, #756):** Der Abschluss eines Protokolls (`POST /g/{slug}/committee/meetings/{meeting_id}/status` mit `final`) liefert jetzt `status: signing` statt `final`, wenn in der Sitzung eine Person für die Unterschriftszeile Leitung oder Protokollführung eingetragen ist; erst die letzte Unterschrift (`POST …/signatures`) setzt `final`. Ohne eingetragene Person bleibt es bei `final`. Clients, die nach dem Abschluss `final` erwarten, müssen `signing` als geschlossenen Stand behandeln (Änderungen antworten wie bisher mit `409`). Wieder öffnen geht auch aus `signing` und lässt alle Unterschriften verfallen. Neu sind die Routen unter `…/signatures`, `…/verify`, `…/versions`, `…/signing-settings` und `…/mine/signatures` sowie die frühere Fassung mit Status `superseded` im Kopf des Protokolls. Tutti ist in der Alpha, die Änderung geschah ausnahmsweise innerhalb von `/api/v1`.

**Brechende Änderung (14.12.2026, #853):** `kind` von Setlists kennt nur noch `event` (Auftritt oder Probe, mit Typ) und `repertoire` (Mappe). Die Werte `concert`, `rehearsal` und `parade` entfallen in `SetlistSummary`, `SetlistDetail`, `SetlistInput` und im Filter `GET /g/{slug}/setlists?kind=` (`422`). Was sie ausdrückten, steht im Typ der Gruppe: `type_id` und `type_name` in Antworten, `type_id` in `SetlistInput` (weggelassen: beim Anlegen der erste Typ, beim Ändern bleibt der Typ; bei Mappen ignoriert; ein Typ einer anderen Gruppe oder ein unbekannter `422`; ein anderer Typ bei einer gespielten Setlist `409`). Neu sind die Routen unter `/g/{slug}/setlist-types`. Die Migration hat die alten Arten in Typen umgezogen. Tutti ist in der Alpha, die Änderung geschah ausnahmsweise innerhalb von `/api/v1`.

**Brechende Änderung (23.12.2026, #1073):** `DELETE /g/{slug}/inventory/items/{item_id}` löscht einen ausgegebenen Gegenstand nicht mehr samt seiner offenen Ausleihe, sondern antwortet mit `409`. Erst zurücknehmen, dann löschen, wie schon beim Aussondern. Gespeicherte Daten ändern sich nicht. Tutti ist in der Alpha, die Änderung geschah ausnahmsweise innerhalb von `/api/v1`.

**Brechende Änderung (23.12.2026, #1113):** Helfer aus der Mitgliederkartei zu übernehmen oder zu verknüpfen (`GET …/organisation/helpers/register-candidates`, `POST …/helpers/from-register`, `PUT …/helpers/{helper_id}/register-person`) verlangt neben `organisation.helfer` jetzt auch `mitglieder.lesen`, sonst `403`. Eine Verknüpfung zu lösen geht weiter ohne das zweite Recht. Ausgetretene, Verstorbene und gelöschte Einträge werden nicht mehr angeboten. Tutti ist in der Alpha, die Änderung kam ausnahmsweise innerhalb von `/api/v1`.

**Brechende Änderung (23.12.2026, #1112):** `DELETE /g/{slug}/committee/meetings/{meeting_id}` antwortet jetzt auch bei einem wieder geöffneten Protokoll und bei einer Sitzung mit nummerierten Beschlüssen mit `409`; bisher ließ sich ein Protokoll nach dem Wieder-Öffnen löschen. `birthdays` ist in `GET …/minutes` und in den Rubriken einer Sitzung leer, sobald das Protokoll abgeschlossen ist; vorher abgeschlossene Protokolle bleiben unverändert. Tutti ist in der Alpha, die Änderung kam ausnahmsweise innerhalb von `/api/v1`.



Allgemeine Regeln für alle Endpunkte dieses Abschnitts:

- **Rechte:** Lesen braucht `inventar.lesen`, Schreiben `inventar.schreiben`. Fehlt die Berechtigung, antwortet der Server mit `403`. Ist das Modul `inventar` in der Gruppe ausgeschaltet, antworten alle Endpunkte mit `404`. Ein Nicht-Mitglied bekommt `404`. In einem nur lesbaren Konto (`read_only`) sind alle schreibenden Aufrufe `403`.
- **Eigene und freigegebene Gegenstände:** Die Gruppe sieht ihre eigenen Gegenstände und die, die andere Gruppen des Kontos ihr freigeben (siehe [Freigaben](#inventar-freigaben)). Freigegebene tragen `shared: true`, `owner_name` und `share_level`. Ein Gegenstand, den die Gruppe nicht sieht, auch ein Gegenstand einer fremden Gruppe, antwortet mit `404`. Was ein Mitglied mit einem freigegebenen Gegenstand tun darf, steht in `permissions` des Gegenstands (Stufe der Freigabe und eigene Rechte). Ändern, Aussondern und Wieder aufnehmen eines freigegebenen Gegenstands brauchen die Stufe `write` und `inventar.schreiben`, sonst `403`. Löschen kann nur die primäre Gruppe.
- **Kaufdaten:** `purchase` steht in der Ausgabe nur, wenn das Mitglied den Gegenstand ändern darf (`inventar.schreiben` in `permissions`), sonst ist es `null`.
- **Fehlerformat:** wie überall (siehe README): `message` kann die App anzeigen, `errors` nennt bei `422` die abgelehnten Felder. `409` heißt: Wert schon vergeben oder Zustand passt nicht.

### GET /api/v1/g/{slug}/inventory/overview

Die Startseite des Inventars als Daten (#969): die Zahl der Gegenstände je Bereich, mit dem Recht dazu weitere Kennzahlen und Diagramme (Zustand, Prüfungen, Ausgaben), und die Hinweise. Dieselben Zahlen wie die Seite `/g/{slug}/inventory`, aus derselben Funktion, ohne HTML, Symbole und Farben. Überfällige Ausgaben mit dem Namen des Empfängers erscheinen nur mit `inventar.ausgeben`, fällige Prüfungen und Reparaturen nur mit `inventar.schreiben`; wer nur lesen darf, bekommt die Zahlen je Bereich und keine Hinweise (`attention` ist leer).

- **Rolle:** Mitglied mit `inventar.lesen`. **Modul:** `inventar`.
- **Antwort `200`:** [`ModuleOverviewOut`](modelle.md#moduleoverviewout)
- **Fehler:** `403` ohne `inventar.lesen`, `404` bei ausgeschaltetem Modul oder für ein Token ohne Mitgliedschaft in der Gruppe.

### GET /api/v1/g/{slug}/inventory/items

Listet die Gegenstände, die die Gruppe sieht (eigene und freigegebene), seitenweise.

- **Rolle:** Mitglied mit `inventar.lesen`. **Modul:** `inventar`.
- **Query:**

| Parameter | Typ | Bedeutung |
|---|---|---|
| `area` | Text | Nur dieser Bereich (`AreaOut.key`). Ohne Angabe alle Bereiche |
| `q` | Text | Suchbegriff über Inventarnummer, Bezeichnung, Seriennummer, Hersteller und Modell, höchstens 200 Zeichen |
| `category_id` | UUID | Nur Gegenstände dieser Kategorie |
| `condition` | [`Condition`](modelle.md#condition) | Nur Gegenstände in diesem Zustand |
| `location` | Text | Nur Gegenstände an diesem Standort, Groß- und Kleinschreibung zählen nicht |
| `origin` | `own`, `shared` | Nur eigene bzw. von anderen Gruppen freigegebene. Weggelassen beide |
| `status` | `retired`, `all`, `issued`, `available`, `repair` | Weggelassen nur Gegenstände in Benutzung, `retired` nur ausgesonderte, `all` beide, `issued` nur Gegenstände in Benutzung mit offener Ausgabe, `available` nur solche ohne offene Ausgabe (jeweils egal, welche Gruppe ausgegeben hat), `repair` nur Gegenstände in Benutzung mit offener oder laufender Reparatur (`ItemOut.in_repair`) |
| `size` | Text | Nur Gegenstände mit dieser Größe (Zusatzfeld `size`, z. B. bei Bekleidung). Genauer Vergleich, Groß- und Kleinschreibung und Leerzeichen am Rand zählen nicht. Leer oder weggelassen alle Größen |
| `cut` | Text | Nur Gegenstände mit diesem Schnitt (Zusatzfeld `cut`, bei Bekleidung, z. B. `Herren`, #493). Vergleich wie bei `size`. Leer oder weggelassen alle Schnitte |
| `name` | Text | Nur Gegenstände mit genau dieser Bezeichnung (`SizeRowOut.name`). Groß- und Kleinschreibung und mehrfache Leerzeichen zählen nicht. Anders als `q` kein Teilstring. Leer oder weggelassen alle |
| `sort` | `number`, `name`, `category`, `condition`, `location`, `checked` | Reihenfolge, Standard `number` |

- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`ItemPage`](modelle.md#itempage). `total` ist die Zahl aller Treffer über alle Seiten.
- **Fehler:** `422` bei unbekanntem `area`, `origin`, `status` oder `sort`, `condition` oder `category_id`.

### GET /api/v1/g/{slug}/inventory/export

Lädt die Gegenstände, die die Gruppe sieht (eigene und freigegebene), als CSV- oder Excel-Datei herunter, zum Beispiel für die Versicherung, die Kassenprüfung oder die Hauptversammlung. Dieselbe Datei wie der Export der Weboberfläche.

- **Rolle:** Mitglied mit `inventar.lesen`. **Modul:** `inventar` (ausgeschaltet: `404`).
- **Query:**

| Parameter | Typ | Bedeutung |
|---|---|---|
| `format` | `csv`, `xlsx` | Dateiformat, Standard `xlsx` |
| `id` | UUID, wiederholbar | Nur diese ausgewählten Gegenstände (aus den Treffern der übrigen Filter), höchstens 20000. Ohne Angabe alle Treffer |
| `area` | Text | Nur dieser Bereich (`AreaOut.key`). Ohne Angabe alle Bereiche |
| `q` | Text | Suchbegriff wie bei `GET …/inventory/items`, höchstens 200 Zeichen |
| `category` | UUID | Nur Gegenstände dieser Kategorie. Wie in der Liste geht auch `category_id` |
| `condition` | [`Condition`](modelle.md#condition) | Nur Gegenstände in diesem Zustand |
| `location` | Text | Nur Gegenstände an diesem Standort |
| `size` | Text | Nur Gegenstände mit dieser Größe. Wirkt nur mit `area` eines Bereichs mit Größen, sonst wird er ignoriert |
| `cut` | Text | Nur Gegenstände mit diesem Schnitt (#493). Wirkt nur mit `area` eines Bereichs mit Schnitt (Bekleidung), sonst wird er ignoriert |
| `name` | Text | Nur Gegenstände mit genau dieser Bezeichnung |
| `origin` | `own`, `shared` | Nur eigene bzw. freigegebene |
| `status` | `retired`, `all`, `issued`, `available`, `repair` | Wie bei `GET …/inventory/items`, leer nur Gegenstände in Benutzung |
| `sort` | `number`, `name`, `category`, `condition`, `location`, `checked` | Reihenfolge, Standard `number` |

`page` und `per_page` gibt es nicht, die Datei enthält alle Treffer.

- **Antwort `200`:** die Datei (`text/csv; charset=utf-8` bzw. `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`) mit `Content-Disposition: attachment; filename="inventar-<slug>-<bereichspfad|alle>-<YYYY-MM-DD>.<csv|xlsx>"` und `Cache-Control: private, no-store` (Kaufdaten und Namen gehören in keinen gemeinsamen Cache). Eine Zeile je Gegenstand.
- **Spalten:** zuerst die Spalten, die der Excel-Import wiedererkennt, sodass die Datei unverändert wieder importiert werden kann: Inventarnummer, Bereich, Kategorie, Bezeichnung, Hersteller, Modell, Seriennummer, Anzahl, Einheit, Zustand, Standort, Letzte Prüfung, Wiederbeschaffungswert, Anschaffungsdatum, Anschaffungswert, Händler, Rechnungsnummer, Zugeordnet an, Ausgabedatum, Geplante Rückgabe, Bemerkungen. Danach die Zusatzfelder des Bereichs (ohne `area` die Zusatzfelder aller Bereiche, jedes einmal), zuletzt Status (`Verfügbar`, `Teilweise ausgegeben`, `Ausgegeben`, `Reparatur offen` (nur gemeldet), `In Reparatur` (läuft), `Leer` für einen Bestand mit Menge 0, `Ausgesondert`), Ausgesondert am, Grund der Aussonderung und Gehört zu (Gruppe, der ein freigegebener Gegenstand gehört).
- **Rechte im Inhalt:** Die Datei enthält nur, was auch die Liste zeigt. Anschaffungsdatum, Anschaffungswert, Händler und Rechnungsnummer sind nur mit Schreibrecht am Gegenstand gefüllt (bei freigegebenen Gegenständen zählt die Freigabestufe). „Zugeordnet an“, Ausgabedatum und Geplante Rückgabe nur mit Ausgaberecht und nur, wenn die eigene Gruppe den Gegenstand ausgegeben hat. Sonst sind die Zellen leer.
- **Fehler:** `403` ohne `inventar.lesen`, `404` für ein Nicht-Mitglied oder bei ausgeschaltetem Modul, `422` bei unbekanntem `format`, `area`, `category`, `condition`, `origin`, `status` oder `sort` (anders als die Weboberfläche, die unbekannte Werte ignoriert), bei ungültiger `id` und bei mehr als 20000 Gegenständen (`message` nennt die Grenze, dann filtern), `429` über der Begrenzung „export“ (30 je 60 Sekunden und Nutzer, gemeinsam mit dem Export der Weboberfläche, `Retry-After` nennt die Sekunden).

### GET /api/v1/g/{slug}/inventory/sizes

Zählt den Bestand je Kategorie, Bezeichnung und Größe, zum Beispiel für die Frage „Welche Uniformjacken sind in Größe 52 frei?“. Die Weboberfläche hat dafür keine eigene Seite, sie filtert die Liste der Bekleidung nach Größe und Status.

- **Rolle:** Mitglied mit `inventar.lesen`. **Modul:** `inventar` (ausgeschaltet: `404`).
- **Query:**

| Parameter | Typ | Bedeutung |
|---|---|---|
| `area` | Text | Bereich mit Größen, höchstens 32 Zeichen, Standard `clothing`. Bisher hat nur `clothing` Größen |

- **Antwort `200`:** [`SizesOut`](modelle.md#sizesout). Gezählt werden die Gegenstände in Benutzung, die die Gruppe sieht (eigene und freigegebene), ein Bestand mit seiner Menge. `free` ist, was verfügbar ist: weder ausgegeben noch in Reparatur und eigen oder mit Stufe `issue` oder `write` freigegeben (nur lesend freigegebene Stücke zählen nur in `total`). Ein Bestand (z. B. zehn Krawatten) zählt mit seiner Menge als frei, bis Einheiten ausgegeben sind. Die Zahlen hängen von den Rechten ab: `free` und `issued` sind ohne `inventar.ausgeben` `null`, `in_repair` ist ohne `inventar.ausgeben` und ohne `inventar.schreiben` `null`. `total` sieht jeder Leser.
- **Fehler:** `403` ohne `inventar.lesen`, `404` für ein Nicht-Mitglied. `422` für einen Bereich ohne Größen (auch unbekannt), `message` „In diesem Bereich gibt es keine Größen.“

### GET /api/v1/g/{slug}/inventory/items/by-number/{inventory_number}

Findet einen Gegenstand über die Inventarnummer auf seinem Etikett, zum Beispiel wenn ein Etikett keinen lesbaren QR-Code hat. Groß- und Kleinschreibung zählen nicht, Leerzeichen am Rand werden ignoriert.

- **Rolle:** Mitglied mit `inventar.lesen`. **Modul:** `inventar`.
- **Pfad:** `inventory_number` darf Schrägstriche enthalten (`A/12` ist ein gültiger Wert und steht unverändert im Pfad, Sonderzeichen sonst URL-kodiert). Inventarnummern haben höchstens 32 Zeichen, ein längerer Wert findet nichts und antwortet mit `404`.
- **Reihenfolge:** Passt ein eigener Gegenstand, kommt er zuerst und gewinnt, auch wenn andere Gruppen einen Gegenstand mit derselben Nummer freigeben. Nummern sind nur innerhalb einer Gruppe eindeutig.
- **Antwort `200`:** [`ItemOut`](modelle.md#itemout). Gesucht wird auch unter ausgesonderten Gegenständen, `retired_on` zeigt es.
- **Fehler:** `404`, wenn die Gruppe keinen Gegenstand mit der Nummer sieht (auch bei mehr als 32 Zeichen). `409`, wenn die Gruppe keinen eigenen Gegenstand mit der Nummer hat, aber freigegebene mehrerer Gruppen passen, die App soll dann in der Liste suchen (`q`).

### POST /api/v1/g/{slug}/inventory/labels

Zeichnet Etiketten mit QR-Code (Kurzlink), Inventarnummer und Name für eine Auswahl eigener Gegenstände und liefert sie als PDF. Legt fehlende Kurzlinks an. Formate wie bei `GET /labels/layouts`.

**Brechende Änderung (#1285):** `query` heißt `q`.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Body:** [`ItemLabelInput`](modelle.md#itemlabelinput). Die Auswahl besteht aus `item_ids`; sind keine angegeben, gelten Bereich und Filter der Gegenstandsliste, eingegrenzt durch `number_from` und `number_to`. Etiketten kommen nach Inventarnummer sortiert. Nur eigene Gegenstände bekommen eines, freigegebene und fremde Ids bleiben still weg.
- **Antwort `200`:** `application/pdf`, `Content-Disposition: attachment; filename="inventar-etiketten-<slug>.pdf"`
- **Fehler:** `403` ohne die Berechtigung oder in einem nur lesbaren Konto, `404` bei ausgeschaltetem Modul oder fremder Gruppe, `429` über der Begrenzung „labels“ (`Retry-After`), `422` bei unbekanntem `layout`, unbekanntem `area`, `start` über `per_page` des Formats, leerer Auswahl (keine eigenen Gegenstände) oder mehr Etiketten als erlaubt (1000)

### GET /api/v1/g/{slug}/inventory/items/{item_id}

Liefert einen Gegenstand, den die Gruppe sieht.

- **Rolle:** Mitglied mit `inventar.lesen`. **Modul:** `inventar`.
- **Antwort `200`:** [`ItemOut`](modelle.md#itemout)
- **Fehler:** `404` für einen unbekannten Gegenstand und für einen, den die Gruppe nicht sieht (auch eine fremde Gruppe)
- **Kurzlink:** Dieser Abruf legt für einen eigenen Gegenstand beim ersten Mal den Code des Kurzlinks an (`short_code`, nicht in einem nur lesbaren Konto). Liste und andere Antworten zeigen ihn, sobald er existiert, sonst `null`. Freigegebene Gegenstände haben keinen (`null`).

### POST /api/v1/g/{slug}/inventory/items

Legt einen Gegenstand in der Gruppe an. Er gehört der Gruppe des Pfads.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Body:** [`ItemInput`](modelle.md#iteminput). Ohne `number` vergibt der Server die nächste freie Nummer nach dem Präfix der Kategorie (oder des Bereichs), zum Beispiel `BL-0012`.
- **Antwort `201`:** [`ItemOut`](modelle.md#itemout)
- **Fehler:** `422` auch für `manufacturer`, `model`, `location` oder `purchase.purchase_shop` außerhalb der Listen der Gruppe (siehe `GET …/inventory/value-lists`, #490). `409`, wenn die Inventarnummer in der Gruppe schon vergeben ist (Groß- und Kleinschreibung zählen nicht). `422` bei unbekanntem `area`, einer Kategorie, die nicht zum Bereich oder zur Gruppe passt, einem Zusatzfeld, das der Bereich nicht kennt, einer letzten Prüfung oder einem Kaufdatum in der Zukunft, einem Instrument, das es nicht gibt (nur Bereich `instrument`), einer Größe (`details.size`) außerhalb der `size_options`, einer Farbe (`details.colour`) oder einem Schnitt (`details.cut`, #493) außerhalb von `value_options.colour` bzw. `value_options.cut` der Kategorie, solange das Feld nicht in `free_fields` der Kategorie steht (ohne Kategorie ist kein Wert möglich), einer Prüfart (`check_kind`) außerhalb der `check_kinds` oder einem Prüfintervall (`check_interval_months`) außerhalb der `check_intervals` der Kategorie (ohne Kategorie ist keines möglich), einer Einheit (`unit`) außer „Stück“, die nicht in `value_options.unit` der Kategorie steht, solange `unit` nicht in `free_fields` steht (ohne Kategorie nur „Stück“, #527), oder zu langen oder ungültigen Werten. Werte einer Werteliste und Prüfarten speichert der Server in der Schreibweise der Liste (Groß- und Kleinschreibung). Mit `parent_id` (neu, #631) kommt der neue Gegenstand direkt in den Satz des Hauptgegenstands, mit den Regeln von `parent_id` bei `PATCH`; lehnt der Satz ab (Hauptgegenstand unbekannt oder aus einer fremden Gruppe, selbst Teil, ausgesondert oder ein Bestand, `quantity` über 1), antwortet der Server mit `422` und legt nichts an. `409` kommt dabei nicht vor, ein neuer Gegenstand ist in keinem anderen Satz.

### PATCH /api/v1/g/{slug}/inventory/items/{item_id}

Ändert einen Gegenstand. Nur die gesendeten Felder ändern sich, was fehlt, bleibt.

- **Rolle:** Mitglied mit `inventar.schreiben`, bei einem freigegebenen Gegenstand zusätzlich Stufe `write` der Freigabe. **Modul:** `inventar`.
- **Body:** [`ItemPatch`](modelle.md#itempatch). Regeln:
  - Ein Feld, das fehlt, bleibt unverändert. Ein Feld mit `null` wird geleert. Das gilt nicht für `name`, `number`, `quantity`, `unit` und `details`: Dort ist `null` ein Fehler (`422`), `details` leert `{}`.
  - `number`: Eine leere Nummer (`""` oder nur Leerzeichen) und `null` behalten die bisherige Nummer, ein vorhandener Gegenstand verliert sein Etikett nie.
  - `unit`: `null` oder leer setzt wieder `Stück`. Sonst muss die Einheit in `value_options.unit` der Kategorie stehen, außer `unit` steht in `free_fields` oder der Gegenstand hatte genau diese Einheit schon (#527).
  - `manufacturer`, `model`, `location` und `purchase.purchase_shop` müssen in den Listen der Gruppe stehen, sonst `422` (#490). Ein Wert, den der Gegenstand schon hatte, bleibt erlaubt, ein Modell nur zusammen mit seinem Hersteller; ändert sich der Hersteller, ist auch ein Modell seiner Liste zu senden. Bei einem freigegebenen Gegenstand gelten die Listen seiner primären Gruppe.
  - `details` ersetzt **alle** Zusatzfelder auf einmal. Was nicht im gesendeten Objekt steht, wird geleert. `null` leert alle.
  - `purchase` ersetzt **alle vier** Kaufdatenfelder (`purchase_date`, `purchase_shop`, `invoice_number`, `purchase_cost`); fehlt in `purchase` ein Feld, wird es geleert. Fehlt `purchase` im Body oder ist es `null`, bleiben die Kaufdaten unverändert. Der Beleg bleibt in jedem Fall.
  - `category_id`: nur eine Kategorie desselben Bereichs, bei einem freigegebenen Gegenstand nur eine, die die Freigabe zulässt, sonst `422`. `null` entfernt die Kategorie.
  - `check_kind` und `check_interval_months`: nur Werte aus den Listen der Kategorie (`check_kinds`, `check_intervals`), sonst `422`. Ein Wert, den der Gegenstand schon hat, bleibt erlaubt, auch wenn die Liste ihn nicht mehr enthält.
  - Der Bereich (`area`) eines Gegenstands lässt sich nicht ändern und steht nicht im Body.
  - `parent_id` (neues optionales Feld, Sätze): Id des Hauptgegenstands, in dessen Satz der Gegenstand kommt. `null` nimmt ihn aus dem Satz heraus. Ein Satz hat genau eine Ebene (ein Hauptgegenstand, darunter Teile), nur Einzelstücke (Menge 1) und nur nicht ausgesonderte Gegenstände können Hauptgegenstand oder Teil sein. Nur die primäre Gruppe ändert den Satz. Eine Menge über 1 für einen Gegenstand eines Satzes ist ein Fehler. Mit `parent_id: null` und `quantity` im selben Request wird zuerst herausgenommen, dann die Menge gesetzt.
- **Antwort `200`:** [`ItemOut`](modelle.md#itemout)
- **Fehler:**
  - `403` bei einem freigegebenen Gegenstand ohne Stufe `write` („Die Freigabe erlaubt deiner Gruppe nicht, diesen Gegenstand zu ändern.“) und bei einem freigegebenen Gegenstand mit `parent_id` im Body („Nur die Gruppe, der der Gegenstand gehört, kann seinen Satz ändern.“).
  - `404` für einen Gegenstand, den die Gruppe nicht sieht.
  - `409` bei einer Inventarnummer, die in der Gruppe des Gegenstands schon vergeben ist, und wenn der Gegenstand schon zu einem anderen Satz gehört (erst mit `parent_id: null` herausnehmen, dann den neuen Hauptgegenstand setzen). Ebenso bei einer neuen Kategorie, wenn eine Partnergruppe den Gegenstand noch ausgegeben hat und ihn danach nicht mehr sehen könnte (#1074).
  - `422` am Feld `quantity` bei einer Menge unter den ausgegebenen Einheiten eines Bestands („N Stück sind ausgegeben, die Menge kann nicht darunter liegen. …“),
  - `422` bei `name`, `number`, `quantity`, `unit` oder `details` mit `null`, einer leeren `number`, einer Kategorie, in die die Gruppe den Gegenstand nicht verschieben darf („In diese Kategorie kann deine Gruppe den Gegenstand nicht verschieben.“), einer letzten Prüfung oder einem Kaufdatum in der Zukunft, bei `parent_id` eines Hauptgegenstands, den es in der Gruppe nicht gibt (auch einer fremden Gruppe), des Gegenstands selbst, eines Hauptgegenstands, der selbst Teil oder ausgesondert ist, eines Gegenstands, der selbst Teile hat, ausgesondert oder kein Einzelstück ist, bei `quantity` über 1 für einen Gegenstand eines Satzes, einer neuen Größe (`details.size`), Farbe (`details.colour`) oder einem neuen Schnitt (`details.cut`) außerhalb der Liste der Kategorie, solange das Feld nicht in `free_fields` steht (ohne Kategorie ist kein neuer Wert möglich; der unveränderte bisherige Wert des Gegenstands bleibt erlaubt), einer neuen Einheit (`unit`) außer „Stück“ außerhalb von `value_options.unit` unter derselben Bedingung (#527) und sonst ungültigen Werten. Werte einer Werteliste speichert der Server in der Schreibweise der Liste.

### GET /api/v1/g/{slug}/inventory/items/{item_id}/part-candidates

Listet die gesuchten Gegenstände der Gruppe, die Teil des Satzes dieses Hauptgegenstands werden können (neu, #631). Das sind genau die, die `POST …/items/{item_id}/parts` annimmt: Einzelstücke (Menge 1), nicht ausgesondert, in keinem Satz, selbst ohne Teile und nicht der Hauptgegenstand. Nur eigene Gegenstände der Gruppe, keine freigegebenen.

- **Rolle:** Mitglied mit `inventar.lesen`. **Modul:** `inventar`.
- **Query:** `q` (Suchtext in Inventarnummer, Name, Seriennummer, Hersteller und Modell, höchstens 200 Zeichen), `area` (Schlüssel eines Bereichs, ohne Angabe alle), `category_id`. Sortiert nach Inventarnummer.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`ItemPage`](modelle.md#itempage), die Seite wie bei `GET …/inventory/items`. Die Liste ist leer, wenn der Gegenstand selbst kein Hauptgegenstand sein kann (er ist selbst Teil eines Satzes, ausgesondert oder ein Bestand mit Menge über 1).
- **Fehler:** `403` bei einem freigegebenen Gegenstand („Nur die Gruppe, der der Gegenstand gehört, kann seinen Satz ändern.“, nur die primäre Gruppe bildet den Satz), `404` für einen unbekannten Gegenstand und einen der Gruppe nicht sichtbaren (auch einer fremden Gruppe), `422` bei unbekanntem `area`. Ein ausgeschaltetes Modul `inventar` antwortet mit `404`.

### POST /api/v1/g/{slug}/inventory/items/{item_id}/parts

Macht mehrere Gegenstände auf einmal zu Teilen des Satzes dieses Hauptgegenstands, alles oder nichts (neu, #631). Die Kandidaten liefert `GET …/items/{item_id}/part-candidates`.

- **Rolle:** Mitglied mit `inventar.schreiben`. Nur die primäre Gruppe des Hauptgegenstands bildet den Satz. **Modul:** `inventar`.
- **Body:** [`PartsInput`](modelle.md#partsinput), 1 bis 100 Ids. Eine Id, die doppelt vorkommt, zählt einmal. Es gelten die Regeln von `parent_id` bei `PATCH …/inventory/items/{item_id}`.
- **Antwort `200`:** [`ItemOut`](modelle.md#itemout) des Hauptgegenstands, `part_ids` nennt die Teile samt den neuen. Das Protokoll jedes Teils erhält einen Eintrag „Zum Satz hinzugefügt“.
- **Fehler:**
  - `403` bei einem freigegebenen Gegenstand („Nur die Gruppe, der der Gegenstand gehört, kann seinen Satz ändern.“) und ohne `inventar.schreiben`.
  - `404` für einen unbekannten Gegenstand und einen der Gruppe nicht sichtbaren.
  - `422` bei einer leeren Liste, mehr als 100 Ids oder einer Id, die keine UUID ist (Schema-Fehler wie überall).
  - `422` mit `detail.problems`, wenn der Satz mindestens eine Id ablehnt. `problems` hat je abgelehnter Id einen Eintrag `{object_id, label, error, reserved}`: `label` ist die Inventarnummer, bei einer unbekannten oder fremden Id leer, `error` die Begründung (zum Beispiel schon in einem Satz, selbst Hauptgegenstand mit Teilen, ausgesondert, kein Einzelstück, nicht der Hauptgegenstand selbst). Kann der Hauptgegenstand selbst kein Satz sein (selbst Teil, ausgesondert, Bestand), lehnt jede Id ab. Es wird nichts geändert. Auch ein Teil eines anderen Satzes ist ein `422` an dieser Id, nicht `409`.

### POST /api/v1/g/{slug}/inventory/items/{item_id}/retire

Sondert einen Gegenstand aus: Er verschwindet aus den Listen „in Benutzung“, sein Protokoll bleibt.

- **Rolle:** Mitglied mit `inventar.schreiben`, bei einem freigegebenen Gegenstand zusätzlich Stufe `write`. **Modul:** `inventar`.
- **Body:** [`RetireInput`](modelle.md#retireinput), beide Felder optional (leerer Body `{}`). Ohne `retired_on` gilt heute.
- **Antwort `200`:** [`ItemOut`](modelle.md#itemout) mit `retired_on` und `retired_reason`
- **Ausleihen:** Ein ausgegebener Gegenstand (offene Ausleihe) lässt sich nicht aussondern. Freitext-Empfänger der zurückgegebenen Ausleihen werden anonymisiert (der Name wird entfernt, auch im Protokoll), Mitglieder bleiben verknüpft.
- **Fehler:** `403` ohne Stufe `write`, `404` für einen Gegenstand, den die Gruppe nicht sieht, `409`, wenn der Gegenstand schon ausgesondert oder noch ausgegeben ist („Der Gegenstand ist ausgegeben. Nimm ihn vor dem Aussondern zurück.“), `422` bei einem Datum in der Zukunft.

### POST /api/v1/g/{slug}/inventory/items/{item_id}/restore

Nimmt ein Aussondern zurück, der Gegenstand ist wieder in Benutzung.

- **Rolle:** Mitglied mit `inventar.schreiben`, bei einem freigegebenen Gegenstand zusätzlich Stufe `write`. **Modul:** `inventar`.
- **Body:** keiner
- **Antwort `200`:** [`ItemOut`](modelle.md#itemout)
- **Fehler:** `403` ohne Stufe `write`, `404` für einen Gegenstand, den die Gruppe nicht sieht, `409`, wenn der Gegenstand nicht ausgesondert ist.

### DELETE /api/v1/g/{slug}/inventory/items/{item_id}

Löscht einen versehentlich angelegten Gegenstand endgültig. Alles andere wird ausgesondert (`…/retire`).

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Ausleihen:** Ein ausgegebener Gegenstand (offene Ausleihe, auch die einer Partnergruppe, oder ein Bestand mit ausgegebenen Einheiten) lässt sich nicht löschen, erst muss er zurück. Die zurückgegebenen Ausleihen werden mit gelöscht, ebenso die Freitext-Namen der Empfänger.
- **Anhänge:** Fotos und Dokumente des Gegenstands werden mit gelöscht, samt Dateien und Vorschauen. Der Speicher des Kontos wird wieder frei.
- **Antwort `204`** ohne Inhalt
- **Fehler:** `403` bei einem Gegenstand, den eine andere Gruppe freigibt, auch bei Stufe `write` (Meldung „Nur die Gruppe, der der Gegenstand gehört, kann ihn löschen.“). `404` für einen Gegenstand, den die Gruppe nicht sieht. `409`, solange der Gegenstand ausgegeben ist („Der Gegenstand ist ausgegeben. Nimm ihn vor dem Löschen zurück.“).

### GET /api/v1/g/{slug}/inventory/items/{item_id}/attachments

Listet die Fotos und Dokumente eines Gegenstands.

- **Rolle:** Mitglied mit `inventar.lesen`. **Modul:** `inventar`. Fotos sieht jeder, der den Gegenstand sieht, auch bei einer Freigabe. Dokumente (Anleitungen, Rechnungen, Prüfberichte) sieht nur, wer am Gegenstand schreiben darf, also `inventar.schreiben` in `permissions` des Gegenstands hat (bei einem freigegebenen Gegenstand nur mit Stufe `write`). Ohne dieses Recht fehlen die Dokumente still in der Liste.
- **Antwort `200`:** Liste von [`AttachmentOut`](modelle.md#attachmentout), Fotos zuerst, dann Dokumente, je nach `position`. Dieselbe Liste steht in `ItemOut.attachments`.
- **Fehler:** `404` für einen Gegenstand, den die Gruppe nicht sieht.

### POST /api/v1/g/{slug}/inventory/items/{item_id}/attachments

Lädt ein Foto oder Dokument zu einem Gegenstand hoch.

- **Rolle:** Mitglied mit `inventar.schreiben`, bei einem freigegebenen Gegenstand zusätzlich Stufe `write`. **Modul:** `inventar`.
- **Body:** `multipart/form-data`

  | Feld | Typ | Pflicht | Bedeutung |
  |---|---|---|---|
  | `file` | Datei | ja | Höchstens `MAX_UPLOAD_MB` des Servers. Der Server prüft den Inhalt, nicht den Namen |
  | `kind` | `photo` oder `document` | ja | Ein Foto ist ein Bild (JPEG, PNG, WebP, HEIC), ein Dokument ein PDF oder ein Bild |
  | `title` | Text | nein | Titel statt des Dateinamens, höchstens 200 Zeichen |
  | `purchase_receipt` | Wahrheitswert | nein | Standard `false`. `true` markiert das Dokument als Rechnung des Kaufs und ersetzt eine frühere Markierung |

- **Verarbeitung:** Fotos werden aufrecht gedreht (EXIF-Ausrichtung), ohne Metadaten gespeichert (kein EXIF, kein GPS) und auf höchstens 4000 Pixel Kantenlänge verkleinert. HEIC und MPO (Fotos von iPhone und Kameras) werden JPEG, PNG und WebP bleiben ihr Format. PDFs bleiben unverändert, ihre erste Seite wird als JPEG-Vorschau gezeichnet. `content_type`, `size_bytes` und `sha256` der Antwort beschreiben die gespeicherte Datei, nicht den Upload. Das erste Foto eines Gegenstands wird sein Titelbild (`is_cover`).
- **Antwort `201`:** [`AttachmentOut`](modelle.md#attachmentout)
- **Fehler:**
  - `403` ohne die Berechtigung oder ohne Stufe `write`.
  - `404` für einen Gegenstand, den die Gruppe nicht sieht.
  - `409` mit Fehlercode `quota_exceeded`, wenn der Speicher des Kontos voll ist.
  - `422` bei einer leeren, beschädigten oder nicht erlaubten Datei (anderes Format, nicht lesbares PDF, zu viele Pixel, größer als `MAX_UPLOAD_MB`), einem PDF als Foto, `purchase_receipt` bei einem Foto und einem zu langen Titel. Bei mehr als 50 Anhängen am Gegenstand `409` mit `limit_reached`.
  - `429` über der Begrenzung „upload“ (`Retry-After`).

### PATCH /api/v1/g/{slug}/inventory/items/{item_id}/attachments/{attachment_id}

Ändert Titel, Reihenfolge, Titelbild, Kaufbeleg oder Wartungseintrag eines Anhangs. Nur die gesendeten Felder ändern sich, die Datei bleibt.

- **Rolle:** Mitglied mit `inventar.schreiben`, bei einem freigegebenen Gegenstand zusätzlich Stufe `write`. **Modul:** `inventar`.
- **Body:** JSON, alle Felder optional ([`AttachmentPatch`](modelle.md#attachmentpatch)): `title` (leer oder `null` entfernt ihn), `position`, `is_cover`, `purchase_receipt`, `maintenance_id`.
  - `is_cover: true` macht das Foto zum Titelbild, das bisherige verliert es. `false` ändert nichts, ein Titelbild wechselt nur, indem ein anderes Foto es bekommt.
  - `purchase_receipt: true` markiert das Dokument als Rechnung des Kaufs und löst die Markierung eines anderen Dokuments, `false` hebt sie auf.
  - `maintenance_id` ordnet den Anhang einem Wartungseintrag desselben Gegenstands zu, `null` löst die Verknüpfung. Wird das Titelbild der Meldung eines Mitglieds zugeordnet (`MaintenanceOut.report` gesetzt), verliert es das Titelbild und das nächste Foto übernimmt.
- **Antwort `200`:** [`AttachmentOut`](modelle.md#attachmentout)
- **Fehler:**
  - `403` ohne Stufe `write` und bei `maintenance_id` an einem freigegebenen Gegenstand („Den Wartungseintrag ordnet nur die Gruppe zu, der der Gegenstand gehört.“). Die Verknüpfung ändert nur die primäre Gruppe.
  - `404` für einen Anhang, den es an diesem Gegenstand nicht gibt (auch einen eines anderen Gegenstands), für ein Dokument ohne Schreibrecht und für eine `maintenance_id`, die zu einem anderen Gegenstand gehört.
  - `422` bei `is_cover` für ein Dokument oder ein Foto aus der Meldung eines Mitglieds, `purchase_receipt: true` für ein Foto, einem zu langen Titel und `position` außerhalb von 0 bis 10000.

### DELETE /api/v1/g/{slug}/inventory/items/{item_id}/attachments/{attachment_id}

Löscht einen Anhang mit Datei und Vorschau. Der Speicher des Kontos wird frei.

- **Rolle:** Mitglied mit `inventar.schreiben`, bei einem freigegebenen Gegenstand zusätzlich Stufe `write`. **Modul:** `inventar`.
- **Antwort `204`** ohne Inhalt. War der Anhang das Titelbild, übernimmt das nächste Foto, das nicht aus der Meldung eines Mitglieds stammt. War er der Kaufbeleg, sind die `receipt_*`-Felder von `purchase` wieder leer.
- **Fehler:** `403` ohne Stufe `write`, `404` für einen Anhang, den es an diesem Gegenstand nicht gibt, und für ein Dokument ohne Schreibrecht.

### GET /api/v1/g/{slug}/inventory/items/{item_id}/attachments/{attachment_id}/file

Lädt die Datei eines Anhangs, mit `Range` auch in Teilen.

- **Rolle:** Mitglied mit `inventar.lesen`, ein Dokument nur mit `inventar.schreiben` am Gegenstand. **Modul:** `inventar`.
- **Header der Anfrage:** `Range: bytes=…` (optional).
- **Antwort `200`:** die Datei mit dem Medientyp des Anhangs (`image/jpeg`, `image/png`, `image/webp` oder `application/pdf`), dem Dateinamen in `Content-Disposition` und `Cache-Control: private, max-age=86400`. Mit `Range` antwortet der Server `206` mit dem Ausschnitt (`Content-Range`). Die Datei eines Anhangs ändert sich nie, ein neuer Upload ist ein neuer Anhang, die App darf sie also zwischenspeichern (`sha256` zeigt, ob sie noch passt).
- **Fehler:** `404` für einen Anhang, den es an diesem Gegenstand nicht gibt, für ein Dokument ohne Schreibrecht und wenn die Datei fehlt.

### GET /api/v1/g/{slug}/inventory/items/{item_id}/attachments/{attachment_id}/preview

Lädt die JPEG-Vorschau eines Anhangs (bei einem PDF die erste Seite).

- **Rolle:** wie die Datei. **Modul:** `inventar`.
- **Antwort `200`:** `image/jpeg` mit `Cache-Control: private, max-age=86400`, antwortet ebenfalls auf `Range`. `preview_path` in `AttachmentOut` ist nur gesetzt, wenn es eine Vorschau gibt.
- **Fehler:** `404` ohne Vorschau, sonst wie bei der Datei.

### GET /api/v1/g/{slug}/inventory/sync

Was sich im Inventar der Gruppe seit dem letzten Abgleich geändert hat: neue und geänderte Gegenstände (eigene und freigegebene, auch ausgesonderte) und Kategorien, dazu Einträge, die für die Gruppe weg sind. Die Grundlage des Offline-Inventars der App, siehe [Inventar offline abgleichen](ablaeufe.md#inventar-offline-abgleichen). Nur Lesen, Schreiben bleibt online mit den Routen oben.

- **Rolle:** Mitglied mit `inventar.lesen`. **Modul:** `inventar`. Ist das Modul in der Gruppe ausgeschaltet, antwortet der Server mit `404`.
- **Query:** `since` = Cursor aus der vorigen Antwort (weggelassen oder leer: vollständiger Abgleich), `limit` = Einträge je Seite, 1 bis 1000, Standard 200 (Gegenstände, Kategorien und Löschungen zusammen).
- **Antwort `200`:** [`InventorySyncOut`](modelle.md#inventorysyncout). `items` sind [`ItemOut`](modelle.md#itemout) wie bei `GET …/inventory/items`, also mit `permissions` und `purchase` nach den Rechten des Mitglieds (Kaufdaten nur mit `inventar.schreiben`). `categories` sind [`CategoryOut`](modelle.md#categoryout), nur die eigenen Kategorien der Gruppe, nie die einer Partnergruppe. Ein Objekt steht höchstens einmal je Seite mit seinem aktuellen Stand. `has_more` wahr heißt: sofort mit `cursor` weiter abfragen.
  - **Vollabgleich** (ohne `since`): erst alle Kategorien, dann alle Gegenstände nach `id`, `full` ist auf allen Seiten wahr.
  - **Delta** (mit `since`): Einträge in der Reihenfolge ihrer Änderung. Ein Gegenstand kommt wieder, wenn er geändert wird, ausgegeben oder zurückgenommen wird, Wartung oder einen Kurzlink (`short_code`) bekommt, ein Teil in seinen Satz kommt oder geht, sich Nummer, Kategorie oder Gruppe eines Teils oder des Hauptgegenstands ändern oder seine Kategorie umbenannt wird oder ein anderes Prüfintervall bekommt, und wenn ein Foto oder Dokument des Gegenstands hinzukommt, sich ändert oder entfällt. `ItemOut.attachments` im Delta zeigt nur, was das Mitglied sehen darf (Dokumente nur mit `inventar.schreiben`). `deleted` nennt Einträge, die für diese Gruppe weg sind: gelöscht, in eine andere Gruppe umgebucht oder nicht mehr freigegeben, bei Kategorien gelöscht.
- **Fehler:** `410` mit dem Code `cursor_expired`, wenn der Cursor unlesbar ist, aus der Zukunft stammt oder älter ist als der Stand, ab dem die Gruppe Änderungen noch kennt. Das ist der Fall, wenn gelöschte Einträge nach 90 Tagen entfernt wurden, wenn sich eine Freigabe, ein Modulschalter, ein Kontowechsel oder der Name einer Partnergruppe geändert hat, oder wenn sich die Mitglieder der Gruppe oder die eigenen Rechte geändert haben (#1120). Die App macht dann einen vollständigen Abgleich ohne `since`. `422` für ein `limit` außerhalb des Bereichs. `401` ohne gültiges Token, `403` ohne `inventar.lesen`, `404` für ein Nicht-Mitglied und bei ausgeschaltetem Modul.

### GET /api/v1/g/{slug}/inventory/categories

Liefert die Bereiche mit ihren Zusatzfeldern und die Kategorien der Gruppe. Die App braucht beides für das Formular eines Gegenstands.

- **Rolle:** Mitglied mit `inventar.lesen`. **Modul:** `inventar`.
- **Antwort `200`:** [`CategoriesOut`](modelle.md#categoriesout). Die Kategorien stehen nach Bereich und `position`. Hat die Gruppe noch keine Kategorie, legt der erste Aufruf die Standardkategorien an (wie die Weboberfläche, mit den Vorgabewerten aus `ItemFieldOut.default_options`), außer das Konto ist nur lesbar: Dann bleibt die Liste leer. Kategorien anderer Gruppen, auch freigegebene, stehen nicht darin.

### POST /api/v1/g/{slug}/inventory/categories

Legt eine Kategorie am Ende ihres Bereichs an.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Body:** [`CategoryInput`](modelle.md#categoryinput). Ohne `value_options` beginnt die Kategorie mit den Vorgabewerten ihres Bereichs (`ItemFieldOut.default_options`, heute die Schnitte Herren, Damen, Unisex und Kinder bei Bekleidung, #493). Mit `value_options` gelten nur die gesendeten Listen, ein weggelassenes Feld hat dann keine Liste. Unter `value_options.unit` stehen die Einheiten außer „Stück“ (ein gesendetes „Stück“ verwirft der Server), `unit` in `free_fields` erlaubt andere Einheiten (#527).
- **Antwort `201`:** [`CategoryOut`](modelle.md#categoryout)
- **Fehler:** `409`, wenn es im Bereich schon eine Kategorie mit dem Namen gibt (Groß- und Kleinschreibung zählen nicht). `422` bei unbekanntem `area`, leerem oder zu langem Namen, Größen (`size_options`) in einem Bereich ohne Größen, einem unbekannten Schlüssel in `value_options` oder `free_fields`, einem zu langen Wert oder mehr als 60 Werten je Feld, einer Prüfart über 100 Zeichen, einem Prüfintervall außerhalb von 1 bis 120 Monaten, einem `check_interval_months`, das nicht in den gesendeten `check_intervals` steht, oder einem Präfix, das nicht aus Großbuchstaben und Ziffern besteht (ein Buchstabe, dann bis zu neun Großbuchstaben oder Ziffern). Ohne `check_intervals` kommt `check_interval_months` in die Liste, so legen Clients vor #488 weiter Kategorien mit Prüfintervall an.

### PATCH /api/v1/g/{slug}/inventory/categories/{category_id}

Benennt eine Kategorie um oder ändert ihr Präfix, ihre Prüfarten und Prüfintervalle, Größen und Wertelisten. Bestehende Inventarnummern bleiben, wie sie sind, Gegenstände behalten Prüfart, Prüfintervall und Werte, auch wenn die Listen sie nicht mehr enthalten.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Body:** [`CategoryPatch`](modelle.md#categorypatch). Anders als bei Gegenständen bedeutet `null` bei `name` und `number_prefix` **nicht leeren**: Ein fehlendes Feld und `null` lassen den Wert gleich. Ein Präfix lässt sich deshalb nicht leeren. Die übrigen Felder leert `null` (siehe [`CategoryPatch`](modelle.md#categorypatch)). Gesendete `value_options` ersetzen alle Wertelisten, nur die Einheiten (`unit`, #527) bleiben, wenn der Schlüssel fehlt; so löscht ein Client, der `unit` nicht kennt, die Einheiten nicht.
- **Antwort `200`:** [`CategoryOut`](modelle.md#categoryout)
- **Fehler:** `404` für eine Kategorie, die nicht zur Gruppe gehört. `409`, wenn der neue Name im Bereich schon vergeben ist. `422` bei leerem oder zu langem Namen, falschem Präfix, Größen (`size_options`) in einem Bereich ohne Größen, einem unbekannten Schlüssel in `free_fields`, ungültigen `value_options` (unbekannter Schlüssel, zu langer Wert, mehr als 60 Werte), ungültigen `check_kinds` oder `check_intervals` oder einem `check_interval_months`, das zusammen mit `check_intervals` gesendet wird und nicht darin steht.

### DELETE /api/v1/g/{slug}/inventory/categories/{category_id}

Löscht eine Kategorie, die kein Gegenstand benutzt.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Antwort `204`** ohne Inhalt
- **Fehler:** `404` für eine Kategorie, die nicht zur Gruppe gehört. `409`, solange Gegenstände in der Kategorie sind, auch ausgesonderte (die Meldung nennt die Zahl, die Gegenstände sind zuerst neu zuzuordnen). Freigaben, die nur diese Kategorie betrafen, endet das Löschen und steht im Protokoll.

### GET /api/v1/g/{slug}/inventory/value-lists

Liest die Listen von Herstellern, Modellen und Standorten der Gruppe (#490). Hersteller und Modell, Standort und (Notensätze und Gegenstände gemeinsam, siehe `GET /g/{slug}/shops`) Shop eines Gegenstands werden nur aus diesen Listen gewählt. Hersteller gelten je Bereich, Modelle je Bereich und Hersteller, die Standorte für die ganze Gruppe. Die Listen sind geschlossen: Beim Anlegen und Ändern eines Gegenstands gibt ein Wert außerhalb der Liste `422` (Meldung nennt das Feld, siehe `ItemInput`), außer der Gegenstand hatte genau diesen Wert schon (alte Werte bleiben, bis jemand sie ändert; ein Modell bleibt nur zusammen mit seinem Hersteller). Ein Modell braucht einen Hersteller. Importe (Excel, Kontoimport) lehnen nie ab und tragen unbekannte Werte in die Listen ein. Ein Wert, der aus einer Liste entfernt wird, ändert keinen Gegenstand.

- **Rolle:** Mitglied mit `inventar.lesen`. **Modul:** `inventar`.
- **Antwort `200`:** Liste von [`ValueListOut`](modelle.md#valuelistout), nur Listen mit Werten: je Bereich die Hersteller (`manufacturer`) in der Reihenfolge der Bereiche, danach die Modelle jedes Herstellers (`model`), zuletzt die Standorte (`location`). Listen anderer Gruppen, auch freigegebener Gegenstände, stehen nicht darin.

### PUT /api/v1/g/{slug}/inventory/value-lists/{kind}

Ersetzt eine Liste. Werte werden bereinigt wie bei `PUT /g/{slug}/shops`. Eine leere Liste löscht sie. Entfernt eine neue Herstellerliste einen Hersteller, entfällt auch dessen Modellliste.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Pfad:** `kind` ist `manufacturer`, `model` oder `location`. Der Shop hat einen eigenen Endpunkt (`PUT /g/{slug}/shops`).
- **Body:** [`ValueListIn`](modelle.md#valuelistin). `area` ist Pflicht für `manufacturer` und `model`, `manufacturer` für `model` (er muss in der Herstellerliste des Bereichs stehen, die Schreibweise der Liste gilt), beide fehlen bei `location`.
- **Antwort `200`:** [`ValueListOut`](modelle.md#valuelistout) mit der gespeicherten Liste
- **Fehler:** `404` für ein unbekanntes `kind` (auch `shop`). `403` ohne `inventar.schreiben`. `422` bei fehlendem oder unbekanntem `area`, `area` oder `manufacturer` bei `location`, `manufacturer` bei `manufacturer`, fehlendem oder nicht gelistetem Hersteller bei `model`, einem Wert über 200 Zeichen oder mehr als 200 Werten.

---

## Inventar: Freigaben

Jeder Gegenstand gehört genau einer Gruppe, seiner **primären Gruppe**. Sie kann anderen Gruppen **desselben Kontos** ihren ganzen Bestand oder einzelne Kategorien freigeben, in einer von drei Stufen ([`ShareLevel`](modelle.md#sharelevel)): ansehen, ausgeben, bearbeiten. Was ein Mitglied der empfangenden Gruppe mit einem freigegebenen Gegenstand tun darf, ist die Schnittmenge aus der Stufe und seinen eigenen Inventar-Berechtigungen in seiner Gruppe: Wer dort nur `inventar.lesen` hat, kann auch bei der Stufe `write` nur ansehen, und die Stufe `read` erlaubt kein Ausgeben, auch wenn das Mitglied `inventar.ausgeben` hat. Decken mehrere Freigaben einen Gegenstand ab (ganzer Bestand und eine Kategorie), zählt die höchste Stufe. Eine Freigabe wirkt nur, solange die primäre Gruppe das Modul `inventar` eingeschaltet hat und beide Gruppen zum selben Konto gehören. Löschen und Verschieben eines Gegenstands bleiben bei der primären Gruppe. Jede Änderung an einer Freigabe steht im Protokoll der primären Gruppe.

Alle Endpunkte dieses Abschnitts verlangen die Berechtigung `inventar.freigeben` (Standardrolle Inventarwart), ohne sie `403`. Ist das Modul in der Gruppe des Pfads ausgeschaltet, antworten sie mit `404`.

### GET /api/v1/g/{slug}/inventory/shares

Listet die Freigaben der Gruppe in beide Richtungen.

- **Rolle:** Mitglied mit `inventar.freigeben`. **Modul:** `inventar`.
- **Antwort `200`:** [`SharesOut`](modelle.md#sharesout). `given` enthält alle Freigaben, die die Gruppe erteilt hat, nach Name der empfangenden Gruppe, je Gruppe der ganze Bestand vor den Kategorien. `received` enthält nur **wirksame** Freigaben anderer Gruppen an diese Gruppe (primäre Gruppe im selben Konto, Modul dort eingeschaltet), nach Name der primären Gruppe.

### PUT /api/v1/g/{slug}/inventory/shares

Erteilt einer anderen Gruppe des Kontos eine Freigabe oder ändert die Stufe einer vorhandenen. Eine Freigabe ist eindeutig durch empfangende Gruppe und Umfang (ganzer Bestand oder eine Kategorie): Gibt es dafür schon eine, ändert der Aufruf nur ihre Stufe (bei gleicher Stufe nichts) und liefert sie mit derselben `id` zurück. Der Aufruf lässt sich deshalb gefahrlos wiederholen.

- **Rolle:** Mitglied mit `inventar.freigeben`. **Modul:** `inventar`.
- **Body:** [`ShareInput`](modelle.md#shareinput). Ohne `category_id` gilt die Freigabe für den ganzen Bestand.
- **Antwort `200`:** [`ShareOut`](modelle.md#shareout), die neue oder geänderte Freigabe
- **Fehler:** `422` mit `message` „Diese Gruppe gibt es in diesem Konto nicht.“, wenn `recipient_group_id` die Gruppe selbst ist, zu einem anderen Konto gehört oder nicht existiert. Die Meldung ist in allen Fällen gleich, damit nichts verrät, ob es eine Gruppe in einem fremden Konto gibt. `404` mit `message` „Diese Kategorie gibt es nicht.“, wenn `category_id` keine Kategorie dieser Gruppe ist.

### DELETE /api/v1/g/{slug}/inventory/shares/{share_id}

Nimmt eine Freigabe zurück. Die empfangende Gruppe sieht die Gegenstände, die sie abdeckte, danach nicht mehr, außer eine andere Freigabe deckt sie weiter ab.

- **Rolle:** Mitglied mit `inventar.freigeben`. **Modul:** `inventar`.
- **Antwort `204`** ohne Inhalt
- **Fehler:** `404` für eine Freigabe, die die Gruppe nicht selbst erteilt hat, auch für eine empfangene: Zurücknehmen kann nur die primäre Gruppe.
  `409`, solange die empfangende Gruppe Gegenstände dieser Freigabe ausgegeben hat, die Ausgaben müssen erst zurückgenommen werden.

---

## Inventar: Ausgabe

Gegenstände lassen sich an ein Mitglied oder eine Person ohne Konto ausgeben (Art `inventar.item` der [Ausleihen](#ausleihen), `LoanOut`). Die Routen hier haben Pfade des Moduls, die Kernrouten `/g/{slug}/loans` gelten für diese Art ebenfalls. Regeln:

- **Rechte:** Alle vier Routen verlangen `inventar.ausgeben` (Standardrolle Inventarwart), sonst `403`. Ausgeben eines freigegebenen Gegenstands braucht zusätzlich eine Freigabe der Stufe `issue` oder `write` (`403`, wenn die Stufe nur `read` ist). Ist das Modul `inventar` ausgeschaltet, antworten alle mit `404`, ebenso für Nicht-Mitglieder.
- **Bestände:** Ein Gegenstand mit `quantity` ungleich 1 (zum Beispiel Krawatten; 0 ist ein leerer Bestand) geht in Teilen an mehrere Empfänger zugleich aus, je Ausgabe eine Ausleihe mit `quantity`. Höchstens die freien Einheiten über alle Gruppen (`ItemOut.free_quantity`), geprüft unter einer Zeilensperre, damit zwei gleichzeitige Ausgaben nicht mehr als den Bestand vergeben. Mehr ist `422` („Es sind nur noch N <Einheit> frei.“), keine freie Einheit `409` („Alle Einheiten sind schon ausgegeben.“). Ein Einzelstück nimmt nur Menge 1. Bestände sind nie Teil eines Satzes. Zurücknehmen geht ganz oder in Teilen (`quantity`), verlorene Einheiten bucht `…/write-off` aus und senkt die Menge des Gegenstands. Ausgesonderte Gegenstände lassen sich nicht ausgeben (`409`). Ablauf: [Bestand teilweise ausgeben](ablaeufe.md#bestand-teilweise-ausgeben).
- **Wem die Ausgabe gehört:** Eine Ausgabe gehört der Gruppe, die sie vorgenommen hat. Nur diese Gruppe listet sie und nimmt den Gegenstand zurück oder verlängert. Eine Gruppe, der der Gegenstand freigegeben ist, sieht an `ItemOut` nur `issued` und `issued_until`, aber kein `loan`. Eine fremde Ausgabe oder eine Ausleihe einer anderen Art (zum Beispiel ein Notensatz) ergibt `404`.
- **Vormerkung (#453):** Merkt ein Projekt der Organisation einen Gegenstand für einen Zeitraum vor, ist das eine echte Vormerkung: In diesem Zeitraum geht er auf keinem Weg an andere aus (Web, API, Scan, „Mehrere ausgeben“, auch die Teile eines Satzes). Die Ausgabe antwortet mit `409`, `message` nennt Projekt und Zeitraum, zum Beispiel „Vorgemerkt: Projekt „Sommerfest“ vom 16.12.2026 bis 18.12.2026. In diesem Zeitraum geht es nicht an andere.“. Wer `organisation.schreiben` oder `inventar.schreiben` hat (in der Gruppe, die vorgemerkt hat), darf mit `override_reservation: true` trotzdem ausgeben, die Ausnahme steht im Verlauf (`overridden_reservations`). Ein Projekt merkt nur Gegenstände der eigenen Gruppe vor, nie freigegebene einer anderen. Gibt eine Partnergruppe einen freigegebenen Gegenstand aus, den die besitzende Gruppe vorgemerkt hat, heißt die Vormerkung nur „eine andere Gruppe“. Auch die Ausgabe an das vormerkende Projekt selbst braucht `override_reservation`. Eine Verlängerung in den Zeitraum gilt wie eine Ausgabe (`409`, `override_reservation` in [`ExtendInput`](modelle.md#extendinput)). Abgesagte und abgeschlossene Projekte sperren nicht, Bestände merken Einheiten vor (`quantity`), nur die übrigen Einheiten bleiben ausgebbar. Stornieren: `DELETE …/items/{item_id}/reservations/{reservation_id}`.
- **Protokoll:** Ausgabe, Verlängerung und Rückgabe stehen im Verlauf der primären Gruppe, auch wenn eine andere Gruppe ausgegeben hat.
- **Empfänger:** wie bei den [Ausleihen](#ausleihen) (`member` bei genauem Treffer auf einen Anzeigenamen, sonst `text`).

### GET /api/v1/g/{slug}/inventory/loans

Listet die offenen (oder zurückgegebenen) Ausgaben von Gegenständen, die die Gruppe ausgegeben hat.

- **Rolle:** Mitglied mit `inventar.ausgeben`. **Modul:** `inventar`.
- **Query:** `recipient` (Text, höchstens 200 Zeichen, Teil des Empfängernamens), `overdue` (Wahrheitswert, nur überfällige, Standard `false`, wirkungslos mit `returned`), `returned` (Wahrheitswert, zurückgegebene statt offene, neueste zuerst, Standard `false`).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`LoanPage`](modelle.md#loanpage)
- **Fehler:** `403` ohne `inventar.ausgeben`, `404` (Modul aus, Nicht-Mitglied), `422` bei Werten außerhalb des Bereichs

### POST /api/v1/g/{slug}/inventory/items/{item_id}/loans

Gibt einen Gegenstand aus, den die Gruppe sieht (eigen oder freigegeben).

- **Rolle:** Mitglied mit `inventar.ausgeben`, bei einem freigegebenen Gegenstand zusätzlich Stufe `issue` oder `write`. **Modul:** `inventar`.
- **Body:** [`IssueInput`](modelle.md#issueinput). Mit `with_parts: true` gehen die Teile eines Satzes mit: Jedes Teil bekommt eine eigene Ausleihe mit Empfänger, Ausgabe und Termin der Hauptausleihe und lässt sich einzeln zurücknehmen. Teile, die die Gruppe nicht sieht, und ausgesonderte Teile gehen ohne Meldung nicht mit. Schon ausgegebene Teile (auch von einer anderen Gruppe) und Teile ohne Stufe `issue` oder `write` der Freigabe stehen mit Grund in `skipped`. Die übrigen gehen trotzdem.
- **Antwort `201`:** [`ItemLoanOut`](modelle.md#itemloanout) mit `kind` = `inventar.item`, `parts` und `skipped` sind ohne `with_parts` leer
- **Fehler:** `403` ohne Recht oder ohne ausreichende Freigabe, `404` für einen Gegenstand, den die Gruppe nicht sieht (auch fremde Gruppe, vor dem Lesen des Bodys), `409`, wenn der Gegenstand im Zeitraum von einem Projekt vorgemerkt ist (und `override_reservation` fehlt oder der Nutzer es nicht darf, siehe „Vormerkung“), `409`, wenn der Gegenstand schon ausgegeben ist (auch von einer anderen Gruppe, `message` „Das ist schon ausgegeben.“, bei Noten „… ausgeliehen.“, bei einem Bestand ohne freie Einheit „Alle Einheiten sind schon ausgegeben.“), `409` mit `conflict` für einen ausgesonderten Gegenstand und einen leeren Bestand (Menge 0, alle Einheiten als verloren ausgebucht), `422` für einen fehlenden Empfänger (weder `recipient` noch `register_person_id`), `register_person_id` bei ausgeschaltetem Modul Mitgliederverwaltung oder einer Person eines anderen Vereins, eine Menge über 1 bei einem Einzelstück oder über den freien Einheiten eines Bestands, einen Rückgabetermin vor der Ausgabe, eine Ausgabe in der Zukunft, einem unbekannten `condition` (nur Werte von [`Condition`](modelle.md#condition) oder ihre deutsche Bedeutung) oder Schema-Verstöße

### POST /api/v1/g/{slug}/inventory/loans/{item_loan_id}/return

Nimmt einen ausgegebenen Gegenstand zurück. Bei einem Bestand nimmt `quantity` nur Einheiten zurück: Der Rest bleibt als offene Ausleihe unter der Id aus dem Pfad, die Antwort ist die neue, geschlossene Ausleihe mit den zurückgekommenen Einheiten.

- **Rolle:** Mitglied mit `inventar.ausgeben`. **Modul:** `inventar`.
- **Body:** [`ItemReturnInput`](modelle.md#itemreturninput). Mit `with_parts: true` nimmt der Server auch die offenen Ausleihen der Teile des Satzes zurück, die an denselben Empfänger gingen, am selben Tag wie das Hauptstück. Ein Teil, das erst nach diesem Tag ausgegeben wurde, bleibt draußen.
- **Antwort `200`:** [`ItemLoanOut`](modelle.md#itemloanout), `parts` nennt die mit zurückgenommenen Teile, `skipped` ist leer
- **Fehler:** `404` (Ausleihe unbekannt, einer anderen Gruppe oder einer anderen Art, noch vor der Rechteprüfung), `403` ohne `inventar.ausgeben` bei der Ausleihe eines Gegenstands, `409` (`already_done`), wenn die Ausleihe schon zurückgegeben ist, `422`, wenn `returned_on` vor der Ausgabe oder in der Zukunft liegt oder `quantity` die ausgegebenen Einheiten übersteigt oder bei einem unbekannten `condition` (nur Werte von [`Condition`](modelle.md#condition) oder ihre deutsche Bedeutung)

### POST /api/v1/g/{slug}/inventory/loans/{item_loan_id}/write-off

Bucht verlorene Einheiten eines ausgegebenen Bestands aus (Ereignis `written_off`): Die Ausleihe (oder der Teil) wird mit `written_off` = `true` geschlossen, die Menge des Gegenstands sinkt um die verlorenen Einheiten. Nur für Bestände und nur für Ausgaben dieser Gruppe.

- **Rolle:** Mitglied mit `inventar.ausgeben` und `inventar.schreiben` am Gegenstand (bei einem freigegebenen Gegenstand Stufe `write`), weil das Ausbuchen die Menge des Gegenstands ändert. **Modul:** `inventar`.
- **Body:** [`WriteOffInput`](modelle.md#writeoffinput). Ohne `quantity` alle Einheiten der Ausleihe, bei weniger bleibt der Rest als offene Ausleihe unter der Id aus dem Pfad.
- **Antwort `200`:** [`LoanOut`](modelle.md#loanout) der ausgebuchten, geschlossenen Ausleihe
- **Fehler:** `404` (wie bei der Rücknahme, vor der Rechteprüfung), `403` ohne `inventar.ausgeben` oder ohne `inventar.schreiben` am Gegenstand (auch bei Stufe `issue` oder entzogener Freigabe), `409` mit `already_done` für eine schon abgeschlossene Ausleihe, `422` für ein Einzelstück, `quantity` über den ausgegebenen Einheiten oder mehr Einheiten, als der Bestand hat. Der Bestand darf dabei auf 0 sinken

### POST /api/v1/g/{slug}/inventory/loans/{item_loan_id}/extend

Ändert den geplanten Rückgabetermin einer offenen Ausgabe.

- **Rolle:** Mitglied mit `inventar.ausgeben`. **Modul:** `inventar`.
- **Body:** [`ExtendInput`](modelle.md#extendinput)
- **Antwort `200`:** [`LoanOut`](modelle.md#loanout)
- **Fehler:** `404` (wie oben, vor der Rechteprüfung), `403` ohne `inventar.ausgeben`, `422`, wenn der Termin vor der Ausgabe liegt, `409`, wenn die Ausleihe schon zurückgegeben ist (`already_done`) oder der neue Termin später liegt und in eine Vormerkung eines Projekts reicht (#453, auch ohne Termin = offen; `message` nennt Projekt und Zeitraum, `override_reservation: true` übergeht sie nur für Nutzer mit `organisation.schreiben` oder `inventar.schreiben` in der vormerkenden Gruppe). Ein früherer oder gleicher Termin wird nicht geprüft

### GET /api/v1/g/{slug}/inventory/items/{item_id}/reservations

Listet die Vormerkungen von Projekten der Organisation für einen Gegenstand, die noch nicht vorbei sind (#453), nach erstem Tag. In diesem Zeitraum geht der Gegenstand an niemand anderen aus, siehe „Vormerkung“ oben.

- **Rolle:** Mitglied mit `inventar.lesen`. **Modul:** `inventar`.
- **Antwort `200`:** Liste von [`ItemReservationOut`](modelle.md#itemreservationout), leer ohne Vormerkung. Das Projekt (`project_id`, `project_name`) steht nur, wenn der Nutzer es lesen darf: Die Vormerkung einer anderen Gruppe an einem freigegebenen Gegenstand heißt nur „eine andere Gruppe“ (`text`), ebenso ohne `organisation.lesen`. Abgesagte und abgeschlossene Projekte zählen nicht.
- **Fehler:** `403` ohne `inventar.lesen`, `404` für einen Gegenstand, den die Gruppe nicht sieht, bei ausgeschaltetem Modul und für Nicht-Mitglieder.

### DELETE /api/v1/g/{slug}/inventory/items/{item_id}/reservations/{reservation_id}

Storniert die Vormerkung eines Projekts für den Gegenstand, von der Seite des Inventars aus. Der Gegenstand ist danach in diesem Zeitraum wieder frei, das Projekt verliert die Zeile.

- **Rolle:** Mitglied mit `inventar.schreiben` oder `organisation.schreiben`, in der Gruppe, die vorgemerkt hat. **Modul:** `inventar`.
- **Antwort `204`:** leer
- **Fehler:** `403` ohne beide Rechte (auch für die Vormerkung einer anderen Gruppe), `404` für eine Vormerkung, die der Gegenstand nicht hat, für einen unbekannten Gegenstand, bei ausgeschaltetem Modul und für Nicht-Mitglieder.

### POST /api/v1/g/{slug}/inventory/loans/batch

Gibt mehrere Gegenstände an denselben Empfänger aus oder nimmt mehrere Gegenstände zurück, zum Beispiel nach dem Scannen der Etiketten (siehe [Ausgabe per Scan](ablaeufe.md#ausgabe-per-scan)). Alles oder nichts: Geht auch nur ein Gegenstand nicht, wird nichts gespeichert.

- **Rolle:** Mitglied mit `inventar.ausgeben`. **Modul:** `inventar`.
- **Body:** [`LoanBatchInput`](modelle.md#loanbatchinput). `items` hat 1 bis 200 Einträge, eine doppelte `item_id` zählt einmal.
- **Ausgabe (`action` = `issue`):** `recipient` ist Pflicht. Jeder Gegenstand bekommt eine eigene Ausleihe an denselben Empfänger mit denselben Daten (`issued_on`, `due_on`, `condition`, `note`). Die Regeln sind die einer einzelnen Ausgabe: bei einem Bestand höchstens die freien Einheiten (`quantity` je Zeile, Standard 1), nicht ausgesondert, nicht schon ausgegeben (auch nicht von einer anderen Gruppe), ein freigegebener Gegenstand nur mit Stufe `issue` oder `write`.
- **Rücknahme (`action` = `return`):** Es kommen nur Gegenstände zurück, die diese Gruppe ausgegeben hat. Bei einem Bestand nimmt `quantity` je Zeile Einheiten zurück (ohne `quantity` alle), und nur, solange die Gruppe genau eine offene Ausleihe davon hat. `returned_on` gilt für alle. `condition` und `note` je Eintrag von `items` gelten für diesen Gegenstand: Der Zustand ist ein Wert von [`Condition`](modelle.md#condition) oder seine deutsche Bedeutung und wird als Wert an der Ausleihe gespeichert (seit #492, vorher das deutsche Label). Hat der Nutzer zusätzlich `inventar.schreiben` und bei einem freigegebenen Gegenstand die Stufe `write`, wird er auch der Zustand des Gegenstands (`ItemOut.condition`), sonst nur der der Ausleihe.
- **`with_parts: true`:** Die Teile von Sätzen gehen mit aus bzw. kommen mit zurück. Ein Teil, dessen Hauptgegenstand ebenfalls in der Liste steht, wird nicht doppelt ausgegeben. Bei der Rücknahme kommen erst alle gesendeten Gegenstände mit ihrem eigenen Zustand zurück, danach die Teile, die noch beim selben Empfänger sind. Nicht ausgebbare Teile stehen bei der Ausgabe mit Grund in `skipped`, die übrigen gehen trotzdem.
- **Antwort `201`:** [`LoanBatchOut`](modelle.md#loanbatchout)
- **Fehler:** `403` ohne `inventar.ausgeben`, `404` für ein Nicht-Mitglied und bei ausgeschaltetem Modul. `422` mit `detail.problems` = `[{"object_id", "label", "error", "reserved"}]`, wenn mindestens ein Gegenstand nicht geht, `problems` nennt alle: unbekannt oder für die Gruppe nicht sichtbar (`label` leer), schon ausgegeben, ausgesondert, im Zeitraum von einem Projekt vorgemerkt (`reserved` ist `true`, wenn der Nutzer es mit `override_reservation` überstimmen dürfte; die Sammelausgabe bleibt alles oder nichts), Menge über den freien Einheiten (bei Einzelstücken über 1), keine Ausgabe-Freigabe, beim Zurücknehmen nicht von dieser Gruppe ausgegeben, falsche Daten (Rückgabetermin vor der Ausgabe oder Rückgabe vor der Ausgabe). `errors` nennt dazu das Feld mit seiner Stelle in der Liste, etwa `items.1.quantity` oder `items.1.item_id`. `422` mit den Feldern in `errors` bei fehlendem `recipient` für `issue`, `issued_on` oder `returned_on` in der Zukunft, keinem oder mehr als 200 Einträgen, unbekanntem `action` oder `condition` (bei Ausgabe und Rücknahme) und anderen Schema-Verstößen.

### GET /api/v1/g/{slug}/inventory/mine

Listet die Gegenstände, die die Gruppe an das anfragende Mitglied ausgegeben und noch nicht zurückgenommen hat („Meine Ausrüstung“, dieselben Angaben wie die Seite der Weboberfläche).

- **Rolle:** Mitglied mit `inventar.eigene`. **Modul:** `inventar`. Die Berechtigung braucht **nicht** `inventar.lesen`: Wer sie hat, sieht nur, was an ihn selbst ausgegeben wurde, nicht den Bestand. Standardmäßig hat sie die Rolle Inventarwart und der Vorstand, die Rolle Mitglied nicht. Eine Gruppe, deren Mitglieder die App nutzen, gibt sie der Rolle Mitglied selbst. Sie steht in `GET /g/{slug}/permissions` und in `permissions` von `GET /me`, sobald die Gruppe das Modul eingeschaltet hat.
- **Auswahl:** Offene Ausgaben dieser Gruppe an die eigene Mitgliedschaft des Anfragenden (Empfänger `member`). Ausgaben an Freitext-Empfänger, an andere Mitglieder, zurückgenommene Ausgaben und Ausgaben anderer Gruppen erscheinen nie, auch nicht für einen Gegenstand, den eine andere Gruppe freigegeben hat.
- **Sortierung:** nächste Rückgabe (`due_on`) zuerst, Ausgaben ohne Rückgabedatum zuletzt, bei gleichem Datum nach `name` (ohne Groß/Klein).
- **Nicht enthalten:** Kaufdaten, Notizen, Standort und Ersatzwert. Dafür gibt es keine Felder.
- **Meldungen:** `reports` listet die Meldungen von Schaden oder Verlust, die das Mitglied zu diesem Gegenstand gemacht hat, mit Stand, nie mit Kosten, Firma oder Notizen (`POST …/inventory/mine/{item_id}/reports`).
- **Bestätigung:** Jeder Eintrag trägt den Stand der Empfangsbestätigung (`confirmed_at`, `confirmed_terms`) und die Leihbedingungen, die jetzt für den Bereich gelten (`terms`, mit `terms_digest`). Die App zeigt sie und bestätigt mit `POST …/inventory/mine/confirm`. Die Felder sind neu, bestehende Clients können sie übergehen.
- **Antwort `200`:** Liste von [`MyItemOut`](modelle.md#myitemout), leer ohne Ausgaben. Ein App-Admin ohne Mitgliedschaft in der Gruppe bekommt eine leere Liste, weil ihm nichts ausgegeben sein kann. Mit `ETag`: Ein Abruf mit `If-None-Match` antwortet `304` ohne Inhalt, solange sich nichts geändert hat (#1064).
- **Fehler:** `403` ohne `inventar.eigene`, `404` für ein Nicht-Mitglied (kein App-Admin) und bei ausgeschaltetem Modul

### GET /api/v1/g/{slug}/inventory/mine/statement

Zeichnet den eigenen Gesamtschein des Mitglieds: alle offenen Ausleihen an die eigene Mitgliedschaft, ein Abschnitt je Art. Es zählen die Arten nach den eigenen Rechten: Inventar mit `inventar.eigene`, Noten nur mit `noten.lesen`. Hersteller, Seriennummer und Größe stehen klein unter den Gegenständen, Leihbedingungen je Bereich einmal, Unterschriftszeilen nach den Schaltern der Gruppe. Der Schein wird bei jedem Aufruf neu gezeichnet und nie gespeichert.

- **Rolle:** Mitglied mit `inventar.eigene` (ohne `inventar.lesen`). **Modul:** `inventar`.
- **Antwort `200`:** das PDF (`application/pdf`), Dateiname `Gesamtschein-<Datum>.pdf`, `Cache-Control: private, no-store`
- **Fehler:** `403` ohne `inventar.eigene`, `404` für ein Nicht-Mitglied, bei ausgeschaltetem Modul und für einen App-Admin ohne Mitgliedschaft, `409` ohne offene Ausleihe, `429` über der Grenze `slips` (mit den Scheinen geteilt)

### POST /api/v1/g/{slug}/inventory/mine/confirm

Das Mitglied bestätigt in der App den Empfang der an es ausgegebenen Gegenstände und die Leihbedingungen. Gespeichert werden der Zeitpunkt und eine Kopie des Textes der Bedingungen des Bereichs, der in diesem Moment galt (Gruppe, die ausgegeben hat). Gibt es keine Bedingungen, bestätigt das Mitglied nur den Empfang. Die Bestätigung ist keine elektronische Signatur im rechtlichen Sinn.

- **Rolle:** Mitglied mit `inventar.eigene` (ohne `inventar.lesen`). **Modul:** `inventar`.
- **Body:** [`ConfirmInput`](modelle.md#confirminput). `items` hat 1 bis 200 Einträge ([`ConfirmLineInput`](modelle.md#confirmlineinput)): `item_id` und `terms_digest`, der `terms_digest` aus `MyItemOut`, wie zuletzt gelesen (64 Hex-Zeichen, ohne Bedingungen SHA-256 des leeren Textes).
- **Alles oder nichts:** Geht ein Gegenstand nicht, wird nichts gespeichert.
- **Schon bestätigt:** Ein Gegenstand, den das Mitglied schon bestätigt hat, bleibt unverändert (erste Bestätigung mit Zeitpunkt und Text bleibt, kein neues Ereignis).
- **Protokoll:** Am Gegenstand entsteht das Ereignis `confirmed` („Empfang bestätigt“), `data` wie bei anderen Ausleih-Ereignissen plus `terms` (Bezeichnung des Bereichs der Bedingungen oder `null`). Ohne Ausleihrecht sind von Ausleih-Ereignissen nur die Daten und `terms` sichtbar.
- **Antwort `200`:** Liste von [`MyItemOut`](modelle.md#myitemout) in der Reihenfolge der Anfrage.
- **Fehler:** `403` ohne `inventar.eigene`, bei schreibgeschütztem Konto (`read_only`) und für einen KI-Assistenten am MCP-Server (er bestätigt nie für eine Person, #862). `404` für ein Nicht-Mitglied, bei ausgeschaltetem Modul und für jeden Gegenstand, der nicht offen an die eigene Mitgliedschaft dieser Gruppe ausgegeben ist (fremde Ausgabe, zurückgenommen, Freitext-Empfänger, andere Gruppe; auch für einen App-Admin ohne Mitgliedschaft). `409` mit dem Code `terms_changed`, wenn sich die Leihbedingungen seit dem Lesen geändert haben: Die App liest `GET …/inventory/mine` neu, zeigt den Text und sendet erneut. `422` bei ungültigem Body (leere oder zu lange Liste, `terms_digest` keine 64 Hex-Zeichen).

### POST /api/v1/g/{slug}/inventory/mine/{item_id}/reports

Das Mitglied meldet Schaden oder Verlust eines Gegenstands, der an es ausgegeben ist. Die Meldung wird ein offener Wartungseintrag der Art `repair` in der Gruppe, der der Gegenstand gehört, auch wenn eine Partnergruppe ihn ausgegeben hat. Wer das Inventar betreut, sieht sie auf der Seite „Wartung“, am Gegenstand und in `MaintenanceOut` (`report`, `reported_by`, `report_text`). Der Text des Mitglieds bleibt unverändert in `report_text`, die Arbeit (`description`) kann der Inventarwart ergänzen, das Mitglied sieht nur seinen Text. Wie jede offene Reparatur setzt sie den Gegenstand auf `in_repair`.

- **Rolle:** Mitglied mit `inventar.eigene` (ohne `inventar.lesen`). **Modul:** `inventar`. Melden darf nur das Mitglied, an das der Gegenstand gerade offen ausgegeben ist.
- **Body:** `multipart/form-data` mit `kind` ([`ReportKind`](modelle.md#reportkind), Pflicht), `description` (1 bis 500 Zeichen, Pflicht) und optional `photo` (ein Foto, gleiche Formate und Grenzen wie bei Anhängen, `MAX_UPLOAD_MB`). Das Foto wird ein Foto des Gegenstands ohne EXIF-Daten, mit dem Eintrag verknüpft und nie Titelbild, auch nicht, wenn das Titelbild gelöscht wird (`PATCH …/attachments/{attachment_id}` mit `is_cover` antwortet dafür `422`). Es zählt zum Speicher des Kontos.
- **Protokoll:** Am Gegenstand entsteht das Ereignis `damage_reported` („Schaden gemeldet“), `data` mit `report` („Schaden“ oder „Verlust“), `description`, `status` und `reported_by` (Name des Mitglieds). Hat eine Partnergruppe ausgegeben, steht statt des Namens `lending_group` (Name dieser Gruppe).
- **Antwort `201`:** [`MyReportOut`](modelle.md#myreportout). Die Meldung steht danach auch in `MyItemOut.reports`.
- **Fehler:** `403` ohne `inventar.eigene` und bei schreibgeschütztem Konto (`read_only`). `404` für ein Nicht-Mitglied, bei ausgeschaltetem Modul und für jeden Gegenstand, der nicht offen an die eigene Mitgliedschaft dieser Gruppe ausgegeben ist (fremde Ausgabe, zurückgenommen, andere Gruppe; auch für einen App-Admin ohne Mitgliedschaft). `409` mit Fehlercode `quota_exceeded` (Speicher des Kontos voll, nur mit Foto). `409` mit Fehlercode `too_many_reports`, wenn das Mitglied zu diesem Gegenstand schon 3 offene Meldungen hat oder der Gegenstand schon 10 Fotos aus Meldungen trägt (dann ohne Foto erneut melden). `422` bei unbekanntem `kind`, leerem oder zu langem `description` und bei einem Foto, das kein Bild ist, kaputt ist oder eines zu viel für den Gegenstand. `429` bei zu vielen Meldungen (Grenze `reports`, 10 je Tag und Nutzer).

## Inventar: Inventur

Eine **Inventur** prüft die Gegenstände eines Bereichs und/oder Orts der Gruppe und schreibt das Ergebnis beim Abschließen in die Gegenstände. Die API benutzt dieselben Dienste wie die Weboberfläche. Regeln:

- **Rechte:** Alle Routen verlangen `inventar.schreiben`, sonst `403`. Ist das Modul `inventar` ausgeschaltet, antworten alle mit `404`, ebenso für Nicht-Mitglieder. Eine Inventur einer fremden Gruppe oder ein Eintrag einer anderen Inventur antwortet mit `404`.
- **Umfang:** Gezählt werden nur eigene Gegenstände der primären Gruppe, die in Benutzung sind. Freigegebene Gegenstände werden nie gezählt. Die Liste der Einträge wird beim Start festgeschrieben (Inventarnummer, Bezeichnung und Soll-Menge zu diesem Zeitpunkt).
- **Zustand:** Eine offene Inventur nimmt Ergebnisse an. Jede Änderung an einer abgeschlossenen Inventur (Eintrag ändern, Scan, Abschließen, Löschen) antwortet mit `409`, ebenso das Aussondern bei einer noch offenen Inventur. Andere abgelehnte Werte antworten mit `422`.

### GET /api/v1/g/{slug}/inventory/counts

Listet die Inventuren der Gruppe, offene zuerst, dann die neuesten.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`CountPage`](modelle.md#countpage) (ohne Einträge)
- **Fehler:** `403`, `404` (Modul aus, Nicht-Mitglied)

### POST /api/v1/g/{slug}/inventory/counts

Startet eine Inventur mit den eigenen Gegenständen in Benutzung eines Bereichs und/oder Orts.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Body:** [`CountInput`](modelle.md#countinput), alle Felder optional (ohne `area` und `location` der ganze Bestand)
- **Antwort `201`:** [`CountOut`](modelle.md#countout)
- **Fehler:** `403`, `404`, `422` bei unbekanntem `area` oder wenn nichts zu zählen ist

### GET /api/v1/g/{slug}/inventory/counts/{count_id}

Liest eine Inventur mit ihrem Stand. Die Einträge kommen von `…/entries`.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Antwort `200`:** [`CountOut`](modelle.md#countout)
- **Fehler:** `403`, `404` (auch für eine Inventur einer fremden Gruppe)

### GET /api/v1/g/{slug}/inventory/counts/{count_id}/entries

Listet die Einträge einer Inventur, sortiert nach Inventarnummer.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Filter:** `state` mit `open` (noch nicht geprüft), `found` (etwas gefunden, auch bei abweichender Menge), `missing` (nichts gefunden) oder `deviation` (Menge weicht vom Soll ab, auch fehlende). `inventory_number` liefert nur den Eintrag mit dieser Nummer, Groß- und Kleinschreibung zählen nicht.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`CountEntryPage`](modelle.md#countentrypage)
- **Fehler:** `403`, `404`, `422` bei unbekanntem `state`

### GET /api/v1/g/{slug}/inventory/counts/{count_id}/entries/{count_entry_id}

Liest einen Eintrag.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Antwort `200`:** [`CountEntryOut`](modelle.md#countentryout)
- **Fehler:** `403`, `404` (auch für einen Eintrag einer anderen Inventur)

### DELETE /api/v1/g/{slug}/inventory/counts/{count_id}

Löscht eine offene Inventur, die versehentlich begonnen wurde.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Antwort `204`:** leer
- **Fehler:** `403`, `404`, `409` bei einer abgeschlossenen Inventur

### PATCH /api/v1/g/{slug}/inventory/counts/{count_id}/entries/{count_entry_id}

Trägt das Ergebnis eines Eintrags ein. Nicht gesendete Felder behalten ihren Wert. Ein fehlender oder nicht abgehakter Eintrag hat keinen Zustand.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Body:** [`CountEntryPatch`](modelle.md#countentrypatch)
- **Antwort `200`:** [`CountEntryOut`](modelle.md#countentryout)
- **Fehler:** `403`, `404` (Inventur oder Eintrag unbekannt, Eintrag einer anderen Inventur), `409` bei einer abgeschlossenen Inventur, `422` bei einer Menge, die ein Einzelstück nicht haben kann (nur 0 oder 1), und bei einem `condition` für einen fehlenden (gezählt 0) oder noch nicht abgehakten Eintrag („Einen Zustand gibt es nur für gefundene Gegenstände.“)

### POST /api/v1/g/{slug}/inventory/counts/{count_id}/scan

Hakt einen Eintrag über eine gescannte oder getippte Inventarnummer ab (Groß- und Kleinschreibung zählen nicht). `inventory_number` darf auch die Adresse eines gescannten QR-Codes (`…/l/{code}`) oder der bloße Code eines eigenen Gegenstands sein, der Server löst ihn zur Inventarnummer auf. Ein zuvor als fehlend markierter Eintrag gilt dabei als gefunden (Einzelstück: `found`, Bestand: `quantity`). Ein eigener Gegenstand in Benutzung, der nicht auf der Liste steht, wird mit Soll-Menge 0 ergänzt.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Body:** [`CountScanInput`](modelle.md#countscaninput)
- **Antwort `200`:** [`CountScanOut`](modelle.md#countscanout). `outcome` sagt, was geschah: `found` (abgehakt), `added` (ergänzt), `already` (schon als gefunden abgehakt, unverändert), `quantity` (Bestand, dessen Menge noch per `PATCH` einzutragen ist).
- **Fehler:** `403`, `404`, `409` bei einer abgeschlossenen Inventur, `422`, wenn die Nummer kein eigener Gegenstand in Benutzung ist (auch ein freigegebener, ausgesonderter oder unbekannter)

### POST /api/v1/g/{slug}/inventory/counts/{count_id}/finish

Schließt die Inventur ab und schreibt das Ergebnis in die Gegenstände: `last_checked_on` (nur vorwärts, höchstens heute; nur bei gefundenen Gegenständen ohne Prüfintervall, am Gegenstand oder an der Kategorie, denn eine Inventur ersetzt keine Sicherheitsprüfung), den gesehenen Zustand (bei allen gefundenen Gegenständen) und mit `adopt_quantities` die gezählte Menge bei Beständen (auch 0). Übernommen wird die Abweichung zum Soll beim Zählen, was danach ausgegeben, zurückgenommen oder geändert wurde, bleibt richtig. Jeder geprüfte Gegenstand bekommt im Verlauf das Ereignis `counted` („Inventur“).

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Body:** [`CountFinishInput`](modelle.md#countfinishinput), optional (leer gelten die Voreinstellungen)
- **Antwort `200`:** [`CountOut`](modelle.md#countout) mit `finished_at`
- **Fehler:** `403`, `404`, `409`, wenn die Inventur schon abgeschlossen ist

### POST /api/v1/g/{slug}/inventory/counts/{count_id}/retire

Sondert die Gegenstände fehlender Einträge einer abgeschlossenen Inventur aus (Grund „Bei der Inventur am TT.MM.JJJJ nicht gefunden“). Ausgegebene Gegenstände lassen sich nicht aussondern und stehen in `problems`; die übrigen werden trotzdem ausgesondert. Gegenstände, die inzwischen ausgesondert, umgezogen oder gelöscht wurden, zählen nicht mehr als fehlende Einträge.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Body:** [`CountRetireInput`](modelle.md#countretireinput), optional (leer alle fehlenden Einträge)
- **Antwort `200`:** [`CountRetireOut`](modelle.md#countretireout)
- **Fehler:** `403`, `404`, `409` bei einer noch offenen Inventur, `422` bei einer Id, die kein fehlender Eintrag dieser Inventur ist (auch wenn der Gegenstand inzwischen ausgesondert, umgezogen oder gelöscht wurde)

## Inventar: Wartung

Wartungen, Reparaturen und Prüfungen eines Gegenstands (Art [`MaintenanceKind`](modelle.md#maintenancekind)). Regeln für alle fünf Routen:

- **Rechte:** `inventar.schreiben`, sonst `403`. Ist das Modul `inventar` ausgeschaltet, antworten sie mit `404`, ebenso für Nicht-Mitglieder.
- **Nur die primäre Gruppe:** Ein Gegenstand, den eine andere Gruppe freigibt (auch mit Stufe `write`), und ein Eintrag einer anderen Gruppe antworten mit `404`, und zwar vor dem `403`. Eine Gruppe, der der Gegenstand freigegeben ist, sieht nur an `ItemOut`, ob er in Reparatur ist (`in_repair`) und wann die nächste Prüfung fällig ist (`next_check_on`).
- **Wirkung auf den Gegenstand:** Eine abgeschlossene Wartung oder Prüfung (`status` = `done`, Art `maintenance` oder `inspection`) setzt `last_checked_on` des Gegenstands auf `done_on`, wenn das später ist als bisher. Eine offene oder laufende Reparatur (`open`, `in_progress`) setzt `in_repair` des Gegenstands.
- **Nur geprüfte Kategorien:** Geprüft wird ein Gegenstand nur, wenn seine Kategorie Prüfarten oder Prüfintervalle hat (`ItemOut.checks_enabled`). Sonst und ohne Kategorie ist er nie fällig: `next_check_on` ist `null`, `never_checked` `false`, auch mit vereinbartem Termin, und er fehlt in der Liste „Fällig“ (außer er ist in Reparatur). Eine Prüfung (`inspection`) nennt mit `check_kind` eine Prüfart aus den `check_kinds` der Kategorie, bei anderen Arten verwirft der Server den Wert.
- **Nächste Prüfung (`next_check_on`):** Maßgeblich ist der vereinbarte Termin `next_due_on` der jüngsten abgeschlossenen Wartung oder Prüfung, außer jemand hat danach von Hand eine spätere letzte Prüfung (`last_checked_on`) eingetragen. Sonst gilt `last_checked_on` plus Prüfintervall (`check_interval_months` des Gegenstands, sonst der Kategorie). `never_checked` ist `true`, wenn es noch keine Prüfung gibt. „Fällig“ heißt: in den nächsten 30 Tagen oder nie geprüft.
- **Fehler `422`:** `description` leer, `reported_on` in der Zukunft, `status` = `done` ohne `done_on`, `done_on` bei einem anderen Status, `done_on` vor `reported_on`, `cost` außerhalb von 0 bis 99999999,99 oder mit mehr als zwei Nachkommastellen, eine Prüfart (`check_kind`), die die Kategorie des Gegenstands nicht listet (ein unverändert gesendeter Wert eines Eintrags bleibt), zu lange Texte.

### GET /api/v1/g/{slug}/inventory/maintenance

Listet die eigenen Gegenstände, deren Prüfung überfällig oder in den nächsten 30 Tagen fällig ist, danach die, die nur in Reparatur sind. Freigegebene Gegenstände fehlen.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Antwort `200`:** [`DueListOut`](modelle.md#duelistout). Reihenfolge: überfällig, fällig, nur in Reparatur.
- **Fehler:** `403` ohne `inventar.schreiben`.

### GET /api/v1/g/{slug}/inventory/items/{item_id}/maintenance

Listet die Einträge eines Gegenstands, offene zuerst, dann die neuesten.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`MaintenanceRecordPage`](modelle.md#maintenancerecordpage)
- **Fehler:** `404` für einen unbekannten Gegenstand, einen freigegebenen oder einen einer fremden Gruppe. `403` ohne `inventar.schreiben`.

### POST /api/v1/g/{slug}/inventory/items/{item_id}/maintenance

Trägt eine Wartung, Reparatur oder Prüfung ein.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Body:** [`MaintenanceInput`](modelle.md#maintenanceinput). Ohne `reported_on` gilt heute.
- **Antwort `201`:** [`MaintenanceOut`](modelle.md#maintenanceout)
- **Fehler:** `404` und `403` wie oben. `422` bei den Werten oben. `409` mit `closed` bei einem ausgesonderten Gegenstand.

### PATCH /api/v1/g/{slug}/inventory/maintenance/{maintenance_id}

Ändert einen Eintrag. Nur die gesendeten Felder ändern sich, ein Feld mit `null` wird geleert (nicht `kind`, `status`, `description` und `reported_on`: dort `422`). Die Regeln gelten für den Stand nach der Änderung, ein Eintrag mit `done` braucht also `done_on`.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Body:** [`MaintenancePatch`](modelle.md#maintenancepatch)
- **Antwort `200`:** [`MaintenanceOut`](modelle.md#maintenanceout)
- **Fehler:** `404` für einen unbekannten Eintrag oder einen einer anderen Gruppe, `403` ohne `inventar.schreiben`, `422` bei ungültigen Werten.

### DELETE /api/v1/g/{slug}/inventory/maintenance/{maintenance_id}

Löscht einen versehentlich angelegten Eintrag. Der Verlauf des Gegenstands behält ihn.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Antwort `204`** ohne Inhalt
- **Fehler:** `404` für einen unbekannten Eintrag oder einen einer anderen Gruppe, `403` ohne `inventar.schreiben`.

---

## Inventar: Verlauf eines Gegenstands

Der Verlauf eines Gegenstands (Art `inventar.item`) zeigt, wer wann was geändert hat. Er entsteht beim Speichern des Gegenstands, egal ob über die Oberfläche oder die API. Einträge sind unveränderlich, ein Irrtum wird mit einer Korrektur als neuem Eintrag richtiggestellt. Beide Endpunkte verlangen `inventar.schreiben` (Standardrolle Inventarwart), ohne die Berechtigung `403`. Sie gelten nur in der **primären Gruppe** des Gegenstands: Ein Gegenstand einer anderen Gruppe, auch einer, der dieser Gruppe freigegeben ist, ergibt `404`, ebenso eine unbekannte Id. Ist das Modul `inventar` ausgeschaltet, antworten beide mit `404`. Ein gelöschter Gegenstand ist nicht mehr erreichbar, sein Eintrag `deleted` wird deshalb nicht über die API geliefert.

### GET /api/v1/g/{slug}/inventory/items/{item_id}/events

Liefert den Verlauf des Gegenstands, neueste Einträge zuerst.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Query:** `event` (Text, höchstens 32 Zeichen, nur dieses Ereignis).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`EventPageOut`](modelle.md#eventpageout). Ereignisse (`event`) für `inventar.item`: `created`, `updated` (`data.changes` = `{Feld: [alt, neu]}`, Feldnamen siehe [`EventOut`](modelle.md#eventout)), `retired` (`data.on`, `data.reason`), `restored` (`data.on` = Tag der früheren Aussonderung), `moved` (`data.from`, `data.to` = Namen der Gruppen), `loaned` (`label` „Ausgegeben“), `extended`, `returned` (auch von Ausgaben anderer Gruppen, denen der Gegenstand freigegeben ist; bei eigenen Ausgaben stehen Empfänger, Kontakt, Zustand und `note` nur mit `inventar.ausgeben` im Eintrag, sonst nur die Daten `issued_on`, `due_on`, `returned_on`. Bei Ausgaben einer anderen Gruppe fehlen `recipient_name`, `recipient_kind`, `recipient_contact` und `note` immer, dafür nennt `data.lending_group` den Namen der ausgebenden Gruppe), `counted` (Inventur, `data` siehe [`EventOut`](modelle.md#eventout)), `confirmed`, `deleted`, `correction`.
- **Fehler:** `404` (fremder, freigegebener oder unbekannter Gegenstand, Modul aus), `403` ohne `inventar.schreiben`

### POST /api/v1/g/{slug}/inventory/items/{item_id}/events

Fügt dem Verlauf eine Korrektur hinzu (`event` = `correction`). Frühere Einträge bleiben unverändert.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Antwort `201`:** [`EventOut`](modelle.md#eventout)
- **Fehler:** `404` (wie oben), `403`, `422` bei leerer oder nur aus Leerraum bestehender Notiz (`message` „Bitte eine Notiz angeben.“) oder mehr als 2000 Zeichen

### POST /api/v1/g/{slug}/inventory/import/analyze

Prüft eine Arbeitsmappe mit dem vorhandenen Inventar und meldet, was `apply` tun würde. Es wird nichts geändert (nur fehlende Standardkategorien der Gruppe werden angelegt). Die Datei wird nicht gespeichert.

- **Rolle:** Mitglied mit `inventar.schreiben`. Ausleihen übernimmt der Import nur mit zusätzlich `inventar.ausgeben`, sonst steht an den betroffenen Gegenständen eine Warnung und es entstehen keine Ausleihen. **Modul:** `inventar`.
- **Body:** `multipart/form-data`

| Feld | Pflicht | Bedeutung |
|---|---|---|
| `file` | ja | Excel (`.xlsx`, alle Blätter) oder CSV (ein Blatt). Die erste Zeile enthält die Überschriften |
| `plan` | nein | JSON-Objekt: Blattname auf `{"role": …, "columns": {Überschrift oder Spaltenindex: Feldschlüssel}}`. Fehlende Blätter oder Angaben behalten die geratene Zuordnung (aus Blattname und Überschriften). Gibt ein Blatt `columns` an, ersetzt das die geratene Spaltenzuordnung des Blatts ganz. Ändert ein Blatt nur die Rolle, werden die Spalten für die neue Rolle neu geraten wie auf der Webseite |
| `create_categories` | nein | `true` (Standard) legt unbekannte Kategorien an, `false` lässt die Gegenstände dann ohne Kategorie |

Rollen eines Blatts (`role`): `items` (Gegenstände, der Bereich steht in der Spalte „Kategorie“), `area:<key>` (Gegenstände eines Bereichs, `<key>` ist `instrument`, `clothing`, `office`, `technology`, `event` oder `other`), `loans` (Ausgaben und Rückgaben), `maintenance` (Wartung und Reparaturen) und `skip` (nicht übernehmen).

- **Verhalten:**
  - Zeilen aller Gegenstandsblätter werden über die **Inventarnummer** zu einem Gegenstand zusammengeführt. Eine leere Angabe wird aus einem anderen Blatt gefüllt, bei zwei verschiedenen Werten gibt es eine Warnung und das Blatt des Bereichs (`area:<key>`) gewinnt.
  - Eine Inventarnummer, die in der Gruppe schon vergeben ist, **aktualisiert** den Gegenstand (`update`, oder `unchanged`). Ein zweiter Import legt also keine Dubletten an. Leere Zellen löschen nie einen vorhandenen Wert.
  - „Zugeordnet an“ mit „Ausgabedatum“ ergibt eine **offene** Ausleihe, das Blatt „Ausgabe-Rückgabe“ (Rolle `loans`) ergibt **zurückgegebene** (mit „Tatsächliche Rückgabe“) und offene Ausleihen. Ausleihen ausgesonderter Gegenstände werden nicht übernommen, ein in Tutti ausgegebener Gegenstand wird nicht ausgesondert. Nur Einzelstücke (Anzahl 1) werden ausgegeben. Ein Name der Form „Nachname, Vorname“ wird einem Mitglied zugeordnet, wenn genau eines passt (`member` = `true`), sonst bleibt er ein Freitext-Empfänger. Der Standort „Musiker“ bedeutete nur „ausgegeben“ und entfällt dann.
  - Das Blatt „Reparaturen-Wartung“ (Rolle `maintenance`, wird am Blattnamen erkannt) ergibt **Wartungseinträge** zu Gegenständen aus der Datei oder schon in Tutti (`items[].maintenance`, je Zeile `maintenance[]`). Felder: `number`, `reference` (Vorgangs-Nr., kommt als „Vorgang …“ in die Bemerkung), `kind`, `description`, `reported_on`, `provider`, `cost`, `status`, `done_on`, `next_due_on`, `note`. Fehlt „Art“, wird sie aus der Arbeit geraten (Prüfung, Wartung, sonst Reparatur). Fehlt der Status, ist er `done` mit „Erledigt am“, sonst `open`. Fehlt das Meldedatum, gilt der Tag der Erledigung, bei `done` ohne Erledigungstag das Meldedatum (Hinweis in `messages`). Zeilen mit `error`: fehlende Inventarnummer, Beschreibung oder Datum, unbekannte Nummer (weder in der Datei noch in Tutti), unlesbare Zelle, unbekannte Art oder Status. Zeilen mit `skip`: Gegenstand mit Fehler oder ausgesondert, oder der Eintrag (Gegenstand, Meldedatum, Beschreibung) ist in Tutti schon da, ein zweiter Import legt also keine Dubletten an. Wartung braucht nur `inventar.schreiben`.
  - Der Zustand „Ausgemustert“ sondert den Gegenstand aus (`retire`, Grund „Ausgemustert (Import)“).
  - Neue Kategorien (`new_categories`) bekommen als Präfix den Anfang der Inventarnummer (`IN-0012` ergibt `IN`).
  - Blätter ohne Gegenstände (Inventur, Musiker, Etiketten, Start) werden übersprungen, der Grund steht in `sheets[].note`.
- **Antwort `200`:** [`InventoryImportResult`](modelle.md#inventoryimportresult) mit `outcome` = `null`. `importable` zählt neue und zu aktualisierende Gegenstände plus Ausleihen und Wartungseinträge unveränderter Gegenstände, `errors` Gegenstände, Ausleih- und Wartungszeilen mit Fehler (diese bleiben draußen).
- **Fehler:** `422` bei einer nicht lesbaren Datei oder einem fehlerhaften `plan` (kein JSON, kein Objekt, unbekanntes Blatt, unbekannte Rolle, unbekannte Spalte). `403` ohne `inventar.schreiben`. `404` bei ausgeschaltetem Modul oder fremder Gruppe. `429` beim Limit „upload“ (300 je Stunde und Nutzer, gemeinsam mit den anderen Uploads, `Retry-After` nennt die Sekunden).

### POST /api/v1/g/{slug}/inventory/import/apply

Prüft die Arbeitsmappe wie `analyze` und schreibt alles ohne Fehler in **einer Transaktion**: neue Kategorien, Gegenstände, Aussonderungen, Ausleihen und Wartungseinträge. Gegenstände, Ausleih- und Wartungszeilen mit Fehler bleiben draußen. Die Datei muss wie bei `analyze` mitgeschickt werden, der Server behält sie nicht.

- **Rolle, Body, Verhalten:** wie bei `analyze` (`file`, `plan`, `create_categories`).
- **Antwort `200`:** [`InventoryImportResult`](modelle.md#inventoryimportresult), `outcome` nennt, was geschrieben wurde.
- **Fehler:** wie bei `analyze` (auch `429`), dazu `409`, wenn sich das Inventar zwischen Prüfung und Schreiben geändert hat (etwa eine Nummer oder Kategorie wurde inzwischen angelegt). Es wurde nichts geschrieben, die App prüft neu.

---

## Organisation: Projekte

Projekte und Veranstaltungen der Gruppe (#443). Die Routen nutzen dieselben Regeln und schreiben dasselbe Protokoll wie die Seiten der App. Regeln für alle fünf Routen:

- **Rechte:** Lesen braucht `organisation.lesen` (Mitglieder haben es), Anlegen, Ändern und Löschen `organisation.schreiben` (Rollen Organisation und Vorstand). Kontakte pflegen und ihre Telefonnummern, E-Mail-Adressen und Notizen sehen braucht zusätzlich das Recht `organisation.helfer` (siehe „Organisation: Kontakte“). Ohne die Berechtigung antworten sie mit `403`.
- **Modul und Gruppe:** Ist das Modul `organisation` der Gruppe ausgeschaltet, antworten alle Routen mit `404`, ebenso für Nicht-Mitglieder. Ein unbekanntes Projekt oder eines einer anderen Gruppe antwortet mit `404`.
- **Fehler `422`:** Gründe: `closed_on` bei einem Status außer `done` und `cancelled`, `closed_on` in der Zukunft, `event_starts_on` bei der Art `project` (Projekte haben keine Veranstaltungstage), ein Ende der Veranstaltung ohne Beginn, ein Ende vor dem Beginn (Planungszeitraum und Veranstaltungstage), eine `lead_membership_id`, die nicht zu einem Mitglied der Gruppe gehört, ein leerer Name sowie zu lange Texte.

### GET /api/v1/g/{slug}/organisation/overview

Die Kennzahlen und Diagramme der Startseite der Organisation als Daten (#969). Die übrigen Teile der Seite haben eigene Routen: die Projekte mit Fortschritt in `GET …/organisation/projects`, die eigenen offenen Aufgaben in `GET …/organisation/mine`. Das Modul hat keine Hinweisblöcke, `attention` ist leer.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** [`ModuleOverviewOut`](modelle.md#moduleoverviewout)
- **Fehler:** `403` ohne `organisation.lesen`, `404` bei ausgeschaltetem Modul oder für ein Token ohne Mitgliedschaft in der Gruppe.

### GET /api/v1/g/{slug}/organisation/members

Listet die Mitglieder der Gruppe, aus denen eine zuständige Person gewählt wird, nach Namen sortiert: dieselbe Liste wie die Personenfelder der Formulare. Damit macht ein Client (etwa der [MCP-Server](../mcp.md), #455) aus einem Namen eine Mitgliedschaft für `assignee_membership_id` oder `lead_membership_id`.

- **Rolle:** Mitglied mit `organisation.schreiben` (nur wer schreibt, teilt Personen zu). **Modul:** `organisation`.
- **Antwort `200`:** Liste von [`MemberChoiceOut`](modelle.md#memberchoiceout).
- **Fehler:** `403` ohne `organisation.schreiben`, `404` für Nicht-Mitglieder der Gruppe und bei ausgeschaltetem Modul.

### GET /api/v1/g/{slug}/organisation/projects

Listet die Projekte der Gruppe: laufende nach ihrem nächsten Tag, danach die abgeschlossenen.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Query:**
  - `q` (Text, optional, höchstens 200 Zeichen): Suche in Name, Ort und Beschreibung, ohne Beachtung von Groß- und Kleinschreibung und Akzenten.
  - `kind` (optional): `event` oder `project`, siehe [`ProjectKind`](modelle.md#projectkind).
  - `show` (Text, optional, höchstens 16 Zeichen): leer zeigt, was nicht vorbei ist (alles außer `done` und `cancelled`), `closed` die abgeschlossenen und abgesagten, `all` alle, oder ein einzelner Status ([`ProjectStatus`](modelle.md#projectstatus)).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`ProjectPage`](modelle.md#projectpage), mit Fortschritt und nächstem Meilenstein.
- **Fehler:** `403` ohne `organisation.lesen`, `422` bei einem unbekannten `show` (`message` „Diesen Filter gibt es nicht.“) oder einer unbekannten `kind`.

### POST /api/v1/g/{slug}/organisation/projects

Legt ein Projekt oder eine Veranstaltung an und trägt es ins Protokoll ein.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`ProjectInput`](modelle.md#projectinput). Nur `name` ist Pflicht. `kind` ist standardmäßig `event`, `status` `draft`. Bei `done` oder `cancelled` ohne `closed_on` gilt heute.
- **Antwort `201`:** [`ProjectOut`](modelle.md#projectout)
- **Fehler:** `403` ohne `organisation.schreiben`, `422` siehe oben.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}

Liest ein Projekt.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** [`ProjectOut`](modelle.md#projectout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.lesen`.

### PATCH /api/v1/g/{slug}/organisation/projects/{project_id}

Ändert ein Projekt, nur die gesendeten Felder. `null` leert ein optionales Feld, `name`, `kind` und `status` brauchen einen Wert.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`ProjectPatch`](modelle.md#projectpatch)
- **Verhalten:**
  - Abschließen oder Absagen geschieht über `status` (`done`, `cancelled`). `closed_on` nimmt dann den gesendeten Tag, sonst den bisherigen, sonst heute. Ein Status außer diesen beiden löscht den Tag wieder (Wiedereröffnen).
  - `lead_membership_id` und `lead_name` ersetzen die Leitung gemeinsam: Wird eines davon gesendet, gilt nur, was im Body steht. Ohne beide bleibt die Leitung.
  - Ein geänderter Status steht als eigenes Ereignis im Protokoll.
- **Antwort `200`:** [`ProjectOut`](modelle.md#projectout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.schreiben`, `422` siehe oben, dazu bei einem gesendeten `null` für `name`, `kind` oder `status` („Das Feld … braucht einen Wert.“).

### DELETE /api/v1/g/{slug}/organisation/projects/{project_id}

Löscht ein irrtümlich angelegtes Projekt endgültig mit seinen Arbeitspaketen, Aufgaben und Meilensteinen und dem Protokoll von Projekt und Aufgaben (es kann frei eingetragene Namen enthalten). Zum Beenden eines echten Projekts dient `status` = `done` oder `cancelled`.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Antwort `204`:** leer
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.schreiben` und, wenn zum Projekt Kassen gehören, ohne `organisation.kasse` (#698), sowie für einen Aufruf über den MCP-Server, wenn eine Kasse des Projekts abgeschlossen ist (#1124).

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/events

Liefert den Verlauf des Projekts (Protokollart `organisation.project`), neueste Einträge zuerst. Dieselben Regeln und dieselben Modelle wie bei `GET /api/v1/g/{slug}/scores/{score_set_id}/events`.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Query:** `event` (Text, höchstens 32 Zeichen, nur dieses Ereignis).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`EventPageOut`](modelle.md#eventpageout). Ereignis `correction` ist eine Korrektur, die übrigen Ereignisse beschreiben, was an dem Objekt geändert wurde (`data.changes` = `{Feld: [alt, neu]}`).
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt (auch bei ausgeschaltetem Modul), `403` ohne `organisation.schreiben`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/events

Fügt dem Verlauf des Projekts eine Korrektur hinzu (`event` = `correction`). Frühere Einträge bleiben unverändert.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Antwort `201`:** [`EventOut`](modelle.md#eventout)
- **Fehler:** `404` und `403` wie oben (`403` ohne `organisation.schreiben`), `422` bei leerer oder nur aus Leerraum bestehender Notiz („Bitte eine Notiz angeben.“) oder mehr als 2000 Zeichen.

---

## Organisation: Arbeitspakete und Aufgaben

Arbeitspakete und Aufgaben eines Projekts (#444), dieselben Regeln und dasselbe Protokoll wie die Seiten der App. Es gelten die Regeln des Abschnitts „Organisation: Projekte“ (Modul ausgeschaltet oder Nicht-Mitglied `404`, fremdes Projekt, Paket oder fremde Aufgabe `404`, `403` ohne Berechtigung, `422` mit Meldung in `message`). Lesen braucht `organisation.lesen`, Schreiben `organisation.schreiben`. Benachrichtigungen verschickt die API nicht (Entscheidung vom 05.12.2026).

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/packages

Listet die Arbeitspakete eines Projekts in ihrer Reihenfolge, jedes mit Fortschritt.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** Liste von [`PackageOut`](modelle.md#packageout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/packages

Legt ein Arbeitspaket am Ende des Projekts an.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`PackageInput`](modelle.md#packageinput). Nur `name` ist Pflicht.
- **Antwort `201`:** [`PackageOut`](modelle.md#packageout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.schreiben`, `422` bei leerem Namen, zu langen Texten, einem Ende vor dem Beginn oder einer `assignee_membership_id`, die nicht zur Gruppe gehört.

### PATCH /api/v1/g/{slug}/organisation/packages/{package_id}

Ändert ein Arbeitspaket, nur die gesendeten Felder.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`PackagePatch`](modelle.md#packagepatch)
- **Verhalten:** `position` verschiebt das Paket unter den Paketen des Projekts (ab 0, hinter das Ende geht ans Ende). `assignee_membership_id` und `assignee_name` ersetzen die verantwortliche Person gemeinsam: Wird eines gesendet, gilt nur, was im Body steht.
- **Antwort `200`:** [`PackageOut`](modelle.md#packageout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Paket, `403` ohne `organisation.schreiben`, `422` wie beim Anlegen, dazu bei einem gesendeten `null` für `name` oder `position` („Das Feld … braucht einen Wert.“).

### DELETE /api/v1/g/{slug}/organisation/packages/{package_id}

Löscht ein Arbeitspaket. Seine Aufgaben und Meilensteine bleiben im Projekt, ohne Paket.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Antwort `204`:** leer
- **Fehler:** `404` für ein unbekanntes oder fremdes Paket, `403` ohne `organisation.schreiben`.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/tasks

Listet die Aufgaben eines Projekts: nach der Reihenfolge der Pakete, darin nach `position`, Aufgaben ohne Paket zuletzt.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Query:**
  - `person` (Text, optional, höchstens 250 Zeichen): `m:<Mitgliedschafts-Id>`, `n:<Name>` (frei eingetragener Name) oder `none` für Aufgaben ohne Person.
  - `status` (Text, optional): leer alle, `open` (offen und in Arbeit), `done` oder `dropped`; siehe [`TaskStatus`](modelle.md#taskstatus). Ein anderer Wert antwortet mit `422`.
  - `overdue` (Bool, Standard `false`): `true` zeigt nur Aufgaben, die nach ihrem Fälligkeitstag noch offen oder in Arbeit sind.
- **Antwort `200`:** Liste von [`PlannedTaskOut`](modelle.md#plannedtaskout), mit `depends_on` und `schedule_conflict` (#445).
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.lesen`, `422` bei einem unbekannten `status` (`message` „Diesen Filter gibt es nicht.“).

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/tasks

Legt eine offene Aufgabe an, am Ende ihres Pakets.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`TaskInput`](modelle.md#taskinput). Nur `title` ist Pflicht. `depends_on` nennt, worauf die Aufgabe wartet (#445).
- **Antwort `201`:** [`TaskDetailOut`](modelle.md#taskdetailout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.schreiben`, `422` bei leerem Titel, zu langen Texten, Uhrzeiten außerhalb des Viertelstundenrasters oder ohne Tag, einem Ende vor dem Beginn, einem Paket eines anderen Projekts, einer `assignee_membership_id`, die nicht zur Gruppe gehört, oder einem Eintrag in `depends_on`, der nicht zum selben Projekt gehört (fremde und unbekannte Ids bekommen dieselbe Meldung).

### GET /api/v1/g/{slug}/organisation/tasks

Listet die Aufgaben, die noch zu tun sind (offen und in Arbeit), aus allen Projekten, die nicht `done` oder `cancelled` sind, die als Nächstes fällige zuerst.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`OpenTaskPage`](modelle.md#opentaskpage), mit `project_name`.
- **Fehler:** `403` ohne `organisation.lesen`.

### GET /api/v1/g/{slug}/organisation/tasks/{task_id}

Liest eine Aufgabe mit ihren Notizen.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** [`TaskDetailOut`](modelle.md#taskdetailout)
- **Fehler:** `404` für eine unbekannte oder fremde Aufgabe, `403` ohne `organisation.lesen`.

### PATCH /api/v1/g/{slug}/organisation/tasks/{task_id}

Ändert eine Aufgabe, nur die gesendeten Felder. `null` leert ein optionales Feld.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`TaskPatch`](modelle.md#taskpatch)
- **Verhalten:**
  - `status` setzt den Stand; `done` merkt sich Zeitpunkt und Person (`completed_at`). Eine neue Person, neue Tage und ein neuer Status stehen als eigene Ereignisse im Protokoll.
  - `position` verschiebt die Aufgabe unter den Aufgaben ihres Pakets (ab 0). Ein anderes `package_id` setzt sie ans Ende dieses Pakets, `null` nimmt sie aus dem Paket.
  - `assignee_membership_id` und `assignee_name` ersetzen die Person gemeinsam, wie beim Projekt.
  - `depends_on` ersetzt die ganze Liste dessen, worauf die Aufgabe wartet (#445), `[]` oder `null` leert sie; ohne das Feld bleibt sie. Termine verschieben sich dabei nie, auch nicht, wenn sich ein Vorgänger verschiebt (Entscheidung vom 05.12.2026); `schedule_conflict` in der Antwort nennt nur, was zu spät fertig wird.
- **Antwort `200`:** [`TaskDetailOut`](modelle.md#taskdetailout)
- **Fehler:** `404` für eine unbekannte oder fremde Aufgabe, `403` ohne `organisation.schreiben`, `422` wie beim Anlegen, dazu bei einem gesendeten `null` für `title`, `priority`, `status` oder `position` („Das Feld … braucht einen Wert.“) und bei einer Abhängigkeit, die einen Kreis ergäbe („… wartet schon auf …, das ergäbe einen Kreis.“).

### DELETE /api/v1/g/{slug}/organisation/tasks/{task_id}

Löscht eine irrtümlich angelegte Aufgabe mit ihren Abhängigkeiten. Zum Beenden dient der Status `done` oder `dropped`.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Antwort `204`:** leer
- **Fehler:** `404` für eine unbekannte oder fremde Aufgabe, `403` ohne `organisation.schreiben`.

### GET /api/v1/g/{slug}/organisation/tasks/{task_id}/events

Liefert den Verlauf der Aufgabe (Protokollart `organisation.task`), neueste Einträge zuerst. Dieselben Regeln und dieselben Modelle wie bei `GET /api/v1/g/{slug}/scores/{score_set_id}/events`.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Query:** `event` (Text, höchstens 32 Zeichen, nur dieses Ereignis).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`EventPageOut`](modelle.md#eventpageout). Ereignis `correction` ist eine Korrektur, die übrigen Ereignisse beschreiben, was an dem Objekt geändert wurde (`data.changes` = `{Feld: [alt, neu]}`).
- **Fehler:** `404` für eine unbekannte oder fremde Aufgabe (auch bei ausgeschaltetem Modul), `403` ohne `organisation.schreiben`.

### POST /api/v1/g/{slug}/organisation/tasks/{task_id}/events

Fügt dem Verlauf der Aufgabe eine Korrektur hinzu (`event` = `correction`). Frühere Einträge bleiben unverändert.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Antwort `201`:** [`EventOut`](modelle.md#eventout)
- **Fehler:** `404` und `403` wie oben (`403` ohne `organisation.schreiben`), `422` bei leerer oder nur aus Leerraum bestehender Notiz („Bitte eine Notiz angeben.“) oder mehr als 2000 Zeichen.

### POST /api/v1/g/{slug}/organisation/tasks/{task_id}/done

Hakt eine Aufgabe ab. Ist sie schon erledigt, bleibt sie unverändert (idempotent, kein neues Ereignis).

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** keiner
- **Antwort `200`:** [`TaskDetailOut`](modelle.md#taskdetailout)
- **Fehler:** `404` für eine unbekannte oder fremde Aufgabe, `403` ohne `organisation.schreiben`.

### POST /api/v1/g/{slug}/organisation/tasks/{task_id}/notes

Fügt der Aufgabe eine Notiz der Organisatoren hinzu. Sie steht als Ereignis `note` im Verlauf der Aufgabe, der Autor ist der Benutzer des Tokens.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`NoteInput`](modelle.md#noteinput)
- **Antwort `201`:** [`TaskDetailOut`](modelle.md#taskdetailout), mit der neuen Notiz zuoberst.
- **Fehler:** `404` für eine unbekannte oder fremde Aufgabe, `403` ohne `organisation.schreiben`, `422` bei leerer oder zu langer Notiz.

---

## Organisation: Meilensteine und Abhängigkeiten

Meilensteine eines Projekts mit Zustand und dem, worauf sie warten (#445). Es gelten die Regeln des Abschnitts „Organisation: Projekte“ (Modul ausgeschaltet oder Nicht-Mitglied `404`, fremdes Projekt oder fremder Meilenstein `404`, `403` ohne Berechtigung, `422` mit Meldung in `message`). Lesen braucht `organisation.lesen`, Schreiben `organisation.schreiben`.

- **Abhängigkeiten:** Aufgaben und Meilensteine haben das Feld `depends_on`, eine Liste von [`DependencyIn`](modelle.md#dependencyin) (`kind` `task` oder `milestone`, `id`). Erlaubt sind nur Aufgaben und Meilensteine desselben Projekts; ein Eintrag eines anderen Projekts, einer anderen Gruppe und eine unbekannte Id bekommen dieselbe Meldung. Ein Eintrag, der Aufgaben und Meilensteine im Kreis aufeinander warten ließe, und ein Eintrag auf sich selbst antworten mit `422`. Gesendet ersetzt `depends_on` die ganze Liste.
- **Termine:** Termine werden nie automatisch nachgezogen (Entscheidung vom 05.12.2026). Beginnt eine Aufgabe oder liegt ein Meilenstein vor dem Ende eines noch nicht erledigten Vorgängers, nennt `schedule_conflict` dessen Namen, als Hinweis. Verglichen werden Tage, am selben Tag nur, wenn beide eine Uhrzeit haben.
- **Veranstaltungstag:** Hat das Projekt einen Veranstaltungstag (`event_starts_on`), steht er als fester Meilenstein in der Liste (`fixed` `true`, `id` `null`, Name „Veranstaltungstag“). Er lässt sich hier weder ändern noch löschen, sein Tag kommt aus dem Projekt. Er ist `reached`, sobald der Tag da ist, nie `overdue`; offene Aufgaben dorthin sind alle offenen Aufgaben mit Fälligkeit bis zu diesem Tag.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/milestones

Listet die Meilensteine eines Projekts nach Tag und Uhrzeit, mit dem Veranstaltungstag als festem Eintrag (am selben Tag zuerst).

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** Liste von [`MilestoneOut`](modelle.md#milestoneout). `open_task_ids` nennt die offenen Aufgaben, die zum Meilenstein führen: alles, worauf er wartet, direkt oder über andere Aufgaben und Meilensteine; eine erledigte Aufgabe oder ein erreichter Meilenstein beendet die Kette.
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/milestones

Legt einen offenen Meilenstein an.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`MilestoneInput`](modelle.md#milestoneinput). Pflicht sind `name` und `due_on`.
- **Antwort `201`:** [`MilestoneOut`](modelle.md#milestoneout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.schreiben`, `422` bei leerem Namen, fehlendem Tag, einer Uhrzeit außerhalb des Viertelstundenrasters, einem Paket eines anderen Projekts oder einem ungültigen Eintrag in `depends_on` (siehe oben).

### PATCH /api/v1/g/{slug}/organisation/milestones/{milestone_id}

Ändert einen Meilenstein, nur die gesendeten Felder.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`MilestonePatch`](modelle.md#milestonepatch)
- **Verhalten:** `reached_on` markiert den Meilenstein als an diesem Tag erreicht, `null` öffnet ihn wieder. `depends_on` ersetzt die ganze Liste, `[]` oder `null` leert sie, ohne das Feld bleibt sie.
- **Antwort `200`:** [`MilestoneOut`](modelle.md#milestoneout)
- **Fehler:** `404` für einen unbekannten oder fremden Meilenstein, `403` ohne `organisation.schreiben`, `422` wie beim Anlegen, dazu bei einem gesendeten `null` für `name` oder `due_on` („Das Feld … braucht einen Wert.“), einem `reached_on` in der Zukunft und einem Kreis.

### DELETE /api/v1/g/{slug}/organisation/milestones/{milestone_id}

Löscht einen Meilenstein. Was auf ihn gewartet hat, wartet danach nicht mehr; was er selbst abwartete, entfällt mit ihm.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Antwort `204`:** leer
- **Fehler:** `404` für einen unbekannten oder fremden Meilenstein, `403` ohne `organisation.schreiben`.

---

## Organisation: Zeitplan

Der Zeitplan eines Projekts für ein Gantt-Diagramm (#446). Es gelten die Regeln des Abschnitts „Organisation: Projekte“ (Modul ausgeschaltet oder Nicht-Mitglied `404`, fremdes Projekt `404`, `403` ohne Berechtigung). Der Server rechnet Zeiträume und Zustände, die App zeichnet das Diagramm selbst.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/timeline

Liefert die Zeilen des Zeitplans mit berechnetem Zeitraum und Zustand, die Abhängigkeiten, die Veranstaltungstage und die Achse, die die Webseite wählen würde. Nur lesend, nichts ändert sich.

**Brechende Änderung (#1285):** `first_day` und `last_day` heißen `starts_on` und `ends_on`.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Parameter:** `slug` (Gruppe) und `project_id` (Projekt) im Pfad, keine Query-Parameter.
- **Antwort `200`:** [`TimelineOut`](modelle.md#timelineout).
  - `rows` stehen in der Reihenfolge des Diagramms: zuerst jedes Arbeitspaket in seiner Reihenfolge (`level` 0), darunter seine Aufgaben und Meilensteine (`level` 1), danach Aufgaben und Meilensteine ohne Paket (`level` 0). Jede Zeile ist eine [`TimelineRowOut`](modelle.md#timelinerowout).
  - `dependencies` sind die Pfeile ([`TimelineLinkOut`](modelle.md#timelinelinkout)), `violated` `true`, wenn der Nachfolger beginnt, bevor der unerledigte Vorgänger endet.
  - `starts_on` und `ends_on` sind der Bereich der Achse. Er umfasst alle Zeilen, die Veranstaltungstage und den Planungszeitraum, und heute, solange das Projekt weder abgeschlossen noch abgesagt ist. `scale` ist `day` bis 31 Tage, `week` bis 180 Tage, sonst `month`. Hat nichts einen Tag, sind `starts_on`, `ends_on` und `scale` `null`.
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, ein ausgeschaltetes Modul oder fehlende Mitgliedschaft, `403` ohne `organisation.lesen`.

---

## Organisation: Checklisten

Checklisten eines Projekts mit abhakbaren Punkten, z. B. für den Festtag (#447). Es gelten die Regeln des Abschnitts „Organisation: Projekte“ (Modul ausgeschaltet oder Nicht-Mitglied `404`, fremdes Projekt, fremde Checkliste oder fremder Punkt `404`, `403` ohne Berechtigung, `422` mit Meldung in `message`). Lesen braucht `organisation.lesen`, Schreiben und `…/check` `organisation.schreiben`. Mitglieder mit nur `organisation.eigene` haken ihre eigenen Punkte über `POST …/mine/checklist-items/{checklist_item_id}/check` ab (siehe „Organisation: Meine Aufgaben“).

- **Reihenfolge:** Ein Punkt mit `at_time` wird beim Anlegen und bei geänderter Uhrzeit nach der Uhrzeit zwischen die Punkte mit Uhrzeit eingeordnet, einer ohne Uhrzeit kommt ans Ende. Mit `position` im `PATCH` lässt er sich gezielt verschieben.
- **Haken:** Ein bereits gesetzter Haken behält Zeit und Person (`checked_at`, `checked_by_name`), auch wenn er erneut gesetzt wird. `reset` löscht alle Haken einer Checkliste, etwa für den zweiten Festtag.
- **Zuständige:** Entweder ein Mitglied (`assignee_membership_id`) oder ein Name ohne Konto (`assignee_name`). Ein Mitglied einer anderen Gruppe antwortet mit `422`.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/checklists

Listet die Checklisten eines Projekts in ihrer Reihenfolge, jede mit ihren Punkten.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** Liste von [`ChecklistOut`](modelle.md#checklistout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/checklists

Legt eine Checkliste am Ende des Projekts an, auf Wunsch gleich mit Punkten.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`ChecklistInput`](modelle.md#checklistinput). Pflicht ist `name`, höchstens 500 Punkte.
- **Antwort `201`:** [`ChecklistOut`](modelle.md#checklistout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.schreiben`, `422` bei leerem oder zu langem Namen oder Titel, einer Uhrzeit außerhalb des Viertelstundenrasters, einem Paket eines anderen Projekts oder einem Mitglied einer anderen Gruppe. Bei `422` wird nichts gespeichert. `errors` nennt bei einem Punkt die Stelle in der Liste (`items.1.title`).

### GET /api/v1/g/{slug}/organisation/checklists/{checklist_id}

Liest eine Checkliste mit ihren Punkten.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** [`ChecklistOut`](modelle.md#checklistout)
- **Fehler:** `404` für eine unbekannte oder fremde Checkliste, `403` ohne `organisation.lesen`.

### PATCH /api/v1/g/{slug}/organisation/checklists/{checklist_id}

Ändert eine Checkliste, nur die gesendeten Felder.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`ChecklistPatch`](modelle.md#checklistpatch)
- **Antwort `200`:** [`ChecklistOut`](modelle.md#checklistout)
- **Fehler:** `404` für eine unbekannte oder fremde Checkliste, `403` ohne `organisation.schreiben`, `422` bei einem gesendeten `null` für `name` oder `position` („Das Feld … braucht einen Wert.“), leerem oder zu langem Namen oder einem Paket eines anderen Projekts.

### DELETE /api/v1/g/{slug}/organisation/checklists/{checklist_id}

Löscht eine Checkliste mit allen Punkten.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Antwort `204`:** leer
- **Fehler:** `404` für eine unbekannte oder fremde Checkliste, `403` ohne `organisation.schreiben`.

### POST /api/v1/g/{slug}/organisation/checklists/{checklist_id}/reset

Löscht alle Haken einer Checkliste. Die Punkte bleiben.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** keiner
- **Antwort `200`:** [`ChecklistOut`](modelle.md#checklistout) ohne Haken
- **Fehler:** `404` für eine unbekannte oder fremde Checkliste, `403` ohne `organisation.schreiben`.

### GET /api/v1/g/{slug}/organisation/checklists/{checklist_id}/items

Listet die Punkte einer Checkliste in ihrer Reihenfolge.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** Liste von [`ChecklistItemOut`](modelle.md#checklistitemout)
- **Fehler:** `404` für eine unbekannte oder fremde Checkliste, `403` ohne `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/checklists/{checklist_id}/items

Fügt einen Punkt hinzu: mit Uhrzeit nach der Uhrzeit zwischen die Punkte mit Uhrzeit, sonst ans Ende.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`ChecklistItemInput`](modelle.md#checklistiteminput). Pflicht ist `title`.
- **Antwort `201`:** [`ChecklistItemOut`](modelle.md#checklistitemout)
- **Fehler:** `404` für eine unbekannte oder fremde Checkliste, `403` ohne `organisation.schreiben`, `422` bei leerem oder zu langem Titel, einer Uhrzeit außerhalb des Viertelstundenrasters oder einem Mitglied einer anderen Gruppe.

### PATCH /api/v1/g/{slug}/organisation/checklist-items/{checklist_item_id}

Ändert einen Punkt, nur die gesendeten Felder. Ändert sich `at_time`, wird der Punkt neu eingeordnet; ein gesetzter Haken bleibt unverändert.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`ChecklistItemPatch`](modelle.md#checklistitempatch)
- **Antwort `200`:** [`ChecklistItemOut`](modelle.md#checklistitemout)
- **Fehler:** `404` für einen unbekannten oder fremden Punkt, `403` ohne `organisation.schreiben`, `422` wie beim Anlegen, dazu bei einem gesendeten `null` für `title` oder `position`.

### DELETE /api/v1/g/{slug}/organisation/checklist-items/{checklist_item_id}

Löscht einen Punkt.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Antwort `204`:** leer
- **Fehler:** `404` für einen unbekannten oder fremden Punkt, `403` ohne `organisation.schreiben`.

### POST /api/v1/g/{slug}/organisation/checklist-items/{checklist_item_id}/check

Hakt einen Punkt ab oder nimmt den Haken zurück. Der Haken trägt Zeit und Person des Tokens; ein schon gesetzter Haken behält beides.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`CheckInput`](modelle.md#checkinput), Standard `checked: true`.
- **Antwort `200`:** [`ChecklistItemOut`](modelle.md#checklistitemout)
- **Fehler:** `404` für einen unbekannten oder fremden Punkt, `403` ohne `organisation.schreiben`.

---

## Organisation: Notizen und Rückblick

Notizen und der Rückblick eines Projekts (#449). Es gelten die Regeln des Abschnitts „Organisation: Projekte“ (Modul ausgeschaltet oder Nicht-Mitglied `404`, fremdes Projekt oder fremde Notiz `404`, `403` ohne Berechtigung, `422` mit Meldung in `message`). Lesen braucht `organisation.lesen`, Schreiben `organisation.schreiben`.

- **Texte:** `body` und `text` sind Klartext: eine Leerzeile trennt Absätze, eine Zeile mit `# ` am Anfang ist eine Überschrift (wie bei den Leihbedingungen). Die App zeichnet sie selbst, der Server liefert nie HTML. Höchstens 40000 Zeichen.
- **Notiz oder Aufgabennotiz:** Diese Notizen gehören zum Projekt oder einem Arbeitspaket. Die Notizen einer Aufgabe (`…/tasks/{task_id}/notes`) sind etwas anderes.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/notes

Listet die Notizen eines Projekts, den neuesten Tag zuerst.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** Liste von [`ProjectNoteOut`](modelle.md#projectnoteout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/notes

Fügt dem Projekt eine Notiz hinzu. Verfasser ist der Benutzer des Tokens.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`ProjectNoteInput`](modelle.md#projectnoteinput). Pflicht ist `title`, ohne `noted_on` gilt heute.
- **Antwort `201`:** [`ProjectNoteOut`](modelle.md#projectnoteout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.schreiben`, `422` bei leerem oder zu langem Titel, zu langem Text oder einem Paket eines anderen Projekts.

### GET /api/v1/g/{slug}/organisation/notes/{note_id}

Liest eine Notiz.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** [`ProjectNoteOut`](modelle.md#projectnoteout)
- **Fehler:** `404` für eine unbekannte Notiz oder eine einer anderen Gruppe, `403` ohne `organisation.lesen`.

### PATCH /api/v1/g/{slug}/organisation/notes/{note_id}

Ändert eine Notiz, nur die gesendeten Felder. Der Verfasser bleibt.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`ProjectNotePatch`](modelle.md#projectnotepatch)
- **Antwort `200`:** [`ProjectNoteOut`](modelle.md#projectnoteout)
- **Fehler:** `404` für eine unbekannte oder fremde Notiz, `403` ohne `organisation.schreiben`, `422` wie beim Anlegen, dazu bei einem gesendeten `null` für `title` oder `noted_on` („Das Feld braucht einen Wert.“).

### DELETE /api/v1/g/{slug}/organisation/notes/{note_id}

Löscht eine Notiz.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Antwort `204`:** leer
- **Fehler:** `404` für eine unbekannte oder fremde Notiz, `403` ohne `organisation.schreiben`.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/review

Liest den Rückblick eines Projekts (was gut lief, was nächstes Mal anders laufen soll). Ohne Rückblick ist `text` `null`, die Route antwortet trotzdem mit `200`.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** [`ReviewOut`](modelle.md#reviewout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.lesen`.

### PUT /api/v1/g/{slug}/organisation/projects/{project_id}/review

Schreibt den Rückblick und ersetzt den bisherigen. Ein leerer oder fehlender `text` entfernt ihn.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`ReviewInput`](modelle.md#reviewinput)
- **Antwort `200`:** [`ReviewOut`](modelle.md#reviewout) im gespeicherten Stand
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.schreiben`, `422` bei einem zu langen Text.

---

## Organisation: Dokumente und Fotos

Dokumente und Fotos eines Projekts (#449), im Aufbau wie die Anhänge im Inventar. Lesen braucht `organisation.lesen`, Hochladen, Ändern und Löschen `organisation.schreiben`. Fotos zu einem Feedback-Eintrag (`feedback_id`, #620) sind davon ausgenommen: Liste, Einzelabruf, Datei, Vorschau und Abgleich zeigen sie nur dem Verfasser und den Auswertenden des Eintrags, für alle anderen fehlen sie in Listen und antworten mit `404`. Ein Projekt, eine Aufgabe oder ein Dokument einer anderen Gruppe antwortet mit `404`, ebenso ein ausgeschaltetes Modul oder ein Nicht-Mitglied.

- **Dateien:** Ein Foto wird aufgerichtet und ohne Metadaten (EXIF, GPS) neu geschrieben, HEIC wird zu JPEG. Ein Dokument ist ein PDF oder ein Bild. Eine neue Datei ist immer ein neues Dokument, die Datei eines Dokuments ändert sich nie.
- **Grenzen:** Höchstens 200 Dokumente und Fotos je Projekt, jede Datei höchstens `MAX_UPLOAD_MB` des Servers. Der Upload zählt zum Speicher des Kontos.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/documents

Listet die Dokumente eines Projekts, danach seine Fotos, jeweils das neueste zuerst.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** Liste von [`DocumentOut`](modelle.md#documentout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/documents

Lädt ein Dokument oder Foto zu einem Projekt hoch.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** `multipart/form-data`

  | Feld | Typ | Pflicht | Bedeutung |
  |---|---|---|---|
  | `file` | Datei | ja | Höchstens `MAX_UPLOAD_MB` des Servers. Der Server prüft den Inhalt, nicht den Namen |
  | `kind` | `photo` oder `document` | ja | [`AttachmentKind`](modelle.md#attachmentkind). Ein Foto ist ein Bild (JPEG, PNG, WebP, HEIC), ein Dokument ein PDF oder ein Bild |
  | `title` | Text | nein | Titel statt des Dateinamens, höchstens 200 Zeichen |
  | `task_id` | UUID | nein | Aufgabe desselben Projekts, zu der die Datei gehört |

- **Antwort `201`:** [`DocumentOut`](modelle.md#documentout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.schreiben`, `409` mit Fehlercode `quota_exceeded` (Speicher des Kontos voll, siehe [README, Fehler](README.md#fehler)) und mit `limit_reached`, wenn das Projekt schon 200 Dokumente hat, `422` bei falscher Datei (Typ, Inhalt, Größe) oder einer Aufgabe eines anderen Projekts, `429` beim Limit „upload“.

### GET /api/v1/g/{slug}/organisation/documents/{document_id}

Liest die Angaben zu einem Dokument.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** [`DocumentOut`](modelle.md#documentout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Dokument, `403` ohne `organisation.lesen`.

### PATCH /api/v1/g/{slug}/organisation/documents/{document_id}

Ändert Titel oder Aufgabe eines Dokuments, nur die gesendeten Felder. Ein leerer `title` entfernt ihn, `task_id: null` löst die Aufgabe.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`DocumentPatch`](modelle.md#documentpatch)
- **Antwort `200`:** [`DocumentOut`](modelle.md#documentout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Dokument, `403` ohne `organisation.schreiben`, `422` bei einem zu langen Titel oder einer Aufgabe eines anderen Projekts.

### DELETE /api/v1/g/{slug}/organisation/documents/{document_id}

Löscht ein Dokument mit Datei und Vorschau. Der Speicher des Kontos wird frei.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Antwort `204`:** leer
- **Fehler:** `404` für ein unbekanntes oder fremdes Dokument, `403` ohne `organisation.schreiben`.

### GET /api/v1/g/{slug}/organisation/documents/{document_id}/file

Lädt die Datei eines Dokuments. Die Route beantwortet `Range` mit `206`, die Antwort darf einen Tag lang privat zwischengespeichert werden (`Cache-Control: private, max-age=86400`), weil die Datei sich nie ändert.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200` oder `206`:** die Datei mit `Content-Type` und Dateinamen (`content_type`, `filename` aus [`DocumentOut`](modelle.md#documentout))
- **Fehler:** `404` für ein unbekanntes oder fremdes Dokument oder wenn die Datei fehlt, `403` ohne `organisation.lesen`.

### GET /api/v1/g/{slug}/organisation/documents/{document_id}/preview

Lädt die JPEG-Vorschau eines Dokuments (`inline`). Sie ist nur da, wenn `preview_path` in [`DocumentOut`](modelle.md#documentout) gesetzt ist. Auch diese Route beantwortet `Range`.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200` oder `206`:** `image/jpeg`
- **Fehler:** `404` für ein unbekanntes oder fremdes Dokument oder ohne Vorschau, `403` ohne `organisation.lesen`.

---

## Organisation: Kontakte

Die Kontakte einer Gruppe (Lieferanten, Ämter, Helfer) und ihre Verknüpfung mit Projekten (#449).

- **Rechte:** Lesen der Liste, eines Kontakts und der Kontakte eines Projekts braucht `organisation.lesen`. Anlegen, Ändern und Löschen eines Kontakts braucht `organisation.helfer` (Standardrollen Organisation und Vorstand, nicht Mitglied), Verknüpfen, Rolle ändern und Entfernen am Projekt `organisation.schreiben`. Ohne die Berechtigung `403`.
- **Persönliche Daten:** `phone`, `email` und `note` sind in jeder Antwort `null`, wenn der Aufrufer `organisation.helfer` nicht hat; `details` ist dann `false`. Name, Firma und die Rolle am Projekt sehen alle mit `organisation.lesen`. Wer `phone` im Client braucht, prüft `details`, nicht auf `null` (ein leeres Feld ist auch `null`).
- **Modul und Gruppe:** Ist das Modul ausgeschaltet oder der Aufrufer kein Mitglied, antworten alle Routen mit `404`, ebenso für einen unbekannten oder fremden Kontakt, eine fremde Verknüpfung oder ein fremdes Projekt. `422` mit Meldung in `message` bei Werten, die eine Regel brechen.
- **Löschen:** Ein gelöschter Kontakt verschwindet aus der Liste. Seine Verknüpfungen an Projekten bleiben mit ihrer Rolle bestehen, `contact_id` und `contact` sind dann `null` („Kontakt gelöscht“).

### GET /api/v1/g/{slug}/organisation/contacts

Listet die Kontakte der Gruppe nach Name.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Parameter:** `q` (Text, höchstens 200 Zeichen, nein) sucht in Name und Firma.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`ContactPage`](modelle.md#contactpage)
- **Fehler:** `403` ohne `organisation.lesen`, `422` bei einem zu langen `q`.

### POST /api/v1/g/{slug}/organisation/contacts

Legt einen Kontakt an.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Body:** [`ContactInput`](modelle.md#contactinput). Pflicht ist `name`.
- **Antwort `201`:** [`ContactOut`](modelle.md#contactout) mit `details: true`
- **Fehler:** `403` ohne `organisation.helfer`, `422` bei leerem oder zu langem Namen oder zu langen Feldern.

### GET /api/v1/g/{slug}/organisation/contacts/{contact_id}

Liest einen Kontakt.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** [`ContactOut`](modelle.md#contactout), `phone`, `email` und `note` nur mit `organisation.helfer`
- **Fehler:** `404` für einen unbekannten oder fremden Kontakt, `403` ohne `organisation.lesen`.

### PATCH /api/v1/g/{slug}/organisation/contacts/{contact_id}

Ändert einen Kontakt, nur die gesendeten Felder.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Body:** [`ContactPatch`](modelle.md#contactpatch)
- **Antwort `200`:** [`ContactOut`](modelle.md#contactout) mit `details: true`
- **Fehler:** `404` für einen unbekannten oder fremden Kontakt, `403` ohne `organisation.helfer`, `422` wie beim Anlegen, dazu bei einem gesendeten `null` für `name` („Das Feld braucht einen Wert.“).

### DELETE /api/v1/g/{slug}/organisation/contacts/{contact_id}

Löscht einen Kontakt. Seine Verknüpfungen bleiben ohne Kontakt an den Projekten stehen, die Rolle bleibt.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Antwort `204`:** leer
- **Fehler:** `404` für einen unbekannten oder fremden Kontakt, `403` ohne `organisation.helfer`.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/contacts

Listet die Kontakte eines Projekts mit ihrer Rolle dort, gelöschte Kontakte zuletzt.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** Liste von [`ContactLinkOut`](modelle.md#contactlinkout), `contact.phone`, `contact.email` und `contact.note` nur mit `organisation.helfer`
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/contacts

Verknüpft einen Kontakt der Gruppe mit dem Projekt.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`ContactLinkInput`](modelle.md#contactlinkinput). Pflicht ist `contact_id`.
- **Antwort `201`:** [`ContactLinkOut`](modelle.md#contactlinkout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.schreiben`, `422` bei einem Kontakt einer anderen Gruppe (oder unbekannt) oder einer zu langen Rolle.

### PATCH /api/v1/g/{slug}/organisation/contact-links/{contact_link_id}

Ändert die Rolle eines Kontakts am Projekt. Eine leere Rolle entfernt sie.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`ContactLinkPatch`](modelle.md#contactlinkpatch)
- **Antwort `200`:** [`ContactLinkOut`](modelle.md#contactlinkout)
- **Fehler:** `404` für eine unbekannte oder fremde Verknüpfung, `403` ohne `organisation.schreiben`, `422` bei einer zu langen Rolle.

### DELETE /api/v1/g/{slug}/organisation/contact-links/{contact_link_id}

Entfernt einen Kontakt vom Projekt. Der Kontakt bleibt in der Gruppe.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Antwort `204`:** leer
- **Fehler:** `404` für eine unbekannte oder fremde Verknüpfung, `403` ohne `organisation.schreiben`.

---

## Organisation: Helferkartei und Anfragen

Die Helferkartei einer Gruppe (Personen mit und ohne Konto) und die Anfragelisten der Projekte (#542): wer wurde für welches Projekt angefragt, mit Antwort, Schichten, Wünschen und wer gefragt hat.

- **Rechte:** Alle Routen dieses Abschnitts brauchen `organisation.helfer` (Standardrollen Organisation und Vorstand, nicht Mitglied), ohne `403`. Das gilt auch zum Lesen: Die Kartei hält Telefon, E-Mail und Notizen von Personen ohne Konto, sie sind nie ohne dieses Recht sichtbar, auch nicht für Mitglieder mit `organisation.lesen`.
- **Modul und Gruppe:** Ist das Modul ausgeschaltet oder der Aufrufer kein Mitglied, antworten alle Routen mit `404`, ebenso für eine unbekannte oder fremde Person, Anfrage oder ein fremdes Projekt. `422` mit Meldung in `message` bei Werten, die eine Regel brechen (zum Beispiel ein Mitglied oder eine Person einer anderen Gruppe).
- **Löschen:** Wird eine Person gelöscht, bleiben ihre Anfragen an den Projekten erhalten, aber anonymisiert: `person_id`, `note` und `wishes` sind dann `null`, `name` ist „Person gelöscht“.

### GET /api/v1/g/{slug}/organisation/helpers

Listet die Helferkartei der Gruppe nach Nachname.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Query:**

| Parameter | Typ | Bedeutung |
|---|---|---|
| `q` | Text, höchstens 200 Zeichen | sucht in Name, Zuordnung, Telefon und E-Mail |
| `circle` | Text, höchstens 200 Zeichen | nur dieser Kreis |
| `affiliation` | Text, höchstens 200 Zeichen | nur diese Zuordnung |
| `archived` | Bool, Standard `false` | `true` liefert die archivierten statt der aktiven Personen |
| `stale` | Bool, Standard `false` | nur Personen, die zur Löschung vorgeschlagen sind (länger weder angefragt noch eingeplant als `retention_years`) |

- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`HelperPage`](modelle.md#helperpage)
- **Fehler:** `403` ohne `organisation.helfer`, `422` bei einem zu langen Suchtext.

### POST /api/v1/g/{slug}/organisation/helpers

Legt eine Person in der Helferkartei an.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Body:** [`HelperInput`](modelle.md#helperinput). Pflicht ist `last_name`.
- **Antwort `201`:** [`HelperOut`](modelle.md#helperout)
- **Fehler:** `403` ohne `organisation.helfer`, `422` bei leerem oder zu langem Namen, zu langen Feldern oder einem Kreis, der nicht in der Liste der Gruppe steht.

### POST /api/v1/g/{slug}/organisation/helpers/from-members

Übernimmt Mitglieder in die Kartei. Die Person ist mit der Mitgliedschaft verknüpft, ihr Name folgt dem Anzeigenamen. Mitglieder, die schon in der Kartei stehen, werden übersprungen.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Body:** [`MembersInput`](modelle.md#membersinput)
- **Antwort `201`:** Liste von [`HelperOut`](modelle.md#helperout) der neu angelegten Personen (leer, wenn alle schon standen)
- **Fehler:** `403` ohne `organisation.helfer`, `422` bei einer Mitgliedschaft einer anderen Gruppe (oder unbekannt), einem unbekannten Kreis oder einer leeren oder zu langen Liste.

### GET /api/v1/g/{slug}/organisation/helpers/register-candidates

Listet, was aus dem Mitgliederregister (#721) in die Kartei übernommen oder verknüpft werden kann: Personen des Registers, die noch nicht in der Kartei stehen (ohne Ausgetretene, Verstorbene und gelöschte Einträge), und Personen der Kartei ohne Verknüpfung, deren Name genau einer Person des Registers entspricht.

- **Rolle:** Mitglied mit `organisation.helfer` und `mitglieder.lesen` (seit #1113). **Modul:** `organisation`, zusätzlich `mitglieder` in der Gruppe.
- **Antwort `200`:** [`RegisterCandidatesOut`](modelle.md#registercandidatesout)
- **Fehler:** `403` ohne eines der beiden Rechte, `404` solange das Modul Mitgliederverwaltung in der Gruppe ausgeschaltet ist.

### POST /api/v1/g/{slug}/organisation/helpers/from-register

Übernimmt Personen des Mitgliederregisters in die Kartei, verknüpft mit ihrem Eintrag. Name, Telefon und E-Mail kommen aus dem Register (Telefon und E-Mail nur, wenn der Eintrag sie mit dem Verein teilt). Personen, die schon in der Kartei stehen, werden übersprungen.

- **Rolle:** Mitglied mit `organisation.helfer` und `mitglieder.lesen` (seit #1113). **Modul:** `organisation`, zusätzlich `mitglieder`.
- **Body:** [`RegisterInput`](modelle.md#registerinput)
- **Antwort `201`:** Liste von [`HelperOut`](modelle.md#helperout) der neu angelegten Personen (leer, wenn alle schon standen)
- **Fehler:** `403` ohne eines der beiden Rechte, `404` bei ausgeschaltetem Modul Mitgliederverwaltung, `422` bei einer Person eines anderen Vereins (oder unbekannt), einer ausgetretenen oder verstorbenen Person, einem unbekannten Kreis oder einer leeren oder zu langen Liste.
### POST /api/v1/g/{slug}/organisation/helpers/import

Prüft eine Excel- (`.xlsx`) oder CSV-Liste von Helfern und schreibt sie mit `dry_run=false` in die Kartei. Standard ist die Prüfung (`dry_run=true`): sie schreibt nichts und liefert je Zeile, was beim echten Lauf geschähe. Personen, die schon in der Kartei stehen, werden nicht doppelt angelegt, ein Kreis, den die Liste der Gruppe noch nicht kennt, kommt dazu (`new_circles`). Mit `project_id` nimmt die Anfrageliste dieses Projekts die Spalte „Antwort“ auf, dann zählen auch schon vorhandene Personen als übernehmbar. Alles wird in einer Transaktion geschrieben, die Datei wird nie gespeichert.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Body:** `multipart/form-data`

| Feld | Typ | Bedeutung |
|---|---|---|
| `file` | Datei, Pflicht | CSV oder `.xlsx`, höchstens `MAX_UPLOAD_MB` des Servers |
| `mapping` | Text (JSON), optional | Zuordnung Feld zu Spalte, als Spaltennummer (ab 0) oder Spaltenname, zum Beispiel `{"last_name": 1, "email": "E-Mail"}`. Felder: `first_name`, `last_name`, `name` (Vor- und Nachname in einer Spalte), `phone`, `email`, `circle`, `affiliation`, `note`, `answer`. Ohne Angabe wird sie aus den Spaltenüberschriften erraten |
| `project_id` | UUID, optional | Projekt der Gruppe, dessen Anfrageliste die Antworten bekommt |
| `dry_run` | Bool, Standard `true` | `true` prüft nur, `false` schreibt |

- **Antwort `200`:** [`HelperImportResult`](modelle.md#helperimportresult)
- **Fehler:** `422` für eine unlesbare Datei oder eine Zuordnung, die kein JSON-Objekt ist. `403` ohne `organisation.helfer`. `404` für ein Projekt einer anderen Gruppe. `422`, wenn weder `name` noch `last_name` einer Spalte zugeordnet ist, und beim echten Lauf, wenn nichts zu übernehmen ist (`importable` ist 0). `429` über dem Limit `upload`. Zeilen mit ungültiger Telefonnummer oder E-Mail sind kein Fehler der Route: Sie stehen mit Hinweis in `rows`, beim echten Lauf kommt der alte Text in die Notiz der Person, das Feld bleibt leer (`skipped`). Gültige Angaben derselben Zeile bleiben.

### GET /api/v1/g/{slug}/organisation/helpers/settings

Liest die Kreise und die Aufbewahrungsdauer der Kartei.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Antwort `200`:** [`HelperSettingsOut`](modelle.md#helpersettingsout)
- **Fehler:** `403` ohne `organisation.helfer`.

### PATCH /api/v1/g/{slug}/organisation/helpers/settings

Ändert Kreise und Aufbewahrungsdauer, nur die gesendeten Felder. Eine Person behält ihren Kreis, auch wenn er aus der Liste fällt.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Body:** [`HelperSettingsPatch`](modelle.md#helpersettingspatch)
- **Antwort `200`:** [`HelperSettingsOut`](modelle.md#helpersettingsout) wie gespeichert
- **Fehler:** `403` ohne `organisation.helfer`, `422` bei einem zu langen Kreis oder einer Zahl außerhalb von 1 bis 20.

### GET /api/v1/g/{slug}/organisation/helpers/{helper_id}

Liest eine Person der Kartei.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Antwort `200`:** [`HelperOut`](modelle.md#helperout)
- **Fehler:** `404` für eine unbekannte oder fremde Person, `403` ohne `organisation.helfer`.

### PATCH /api/v1/g/{slug}/organisation/helpers/{helper_id}

Ändert eine Person, nur die gesendeten Felder. Ein gesendetes `null` leert ein optionales Feld.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Body:** [`HelperPatch`](modelle.md#helperpatch)
- **Antwort `200`:** [`HelperOut`](modelle.md#helperout)
- **Fehler:** `404` für eine unbekannte oder fremde Person, `403` ohne `organisation.helfer`, `422` wie beim Anlegen, dazu bei einem gesendeten `null` für `last_name` oder `archived` („Das Feld braucht einen Wert.“).

### DELETE /api/v1/g/{slug}/organisation/helpers/{helper_id}

Löscht eine Person. Ihre Anfragen bleiben anonymisiert stehen (siehe oben).

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Antwort `204`:** leer
- **Fehler:** `404` für eine unbekannte oder fremde Person, `403` ohne `organisation.helfer`.

### PUT /api/v1/g/{slug}/organisation/helpers/{helper_id}/register-person

Verknüpft eine Person der Kartei mit einem Eintrag des Mitgliederregisters oder löst die Verknüpfung (#721). Danach zeigen `first_name`, `last_name`, `phone` und `email` von [`HelperOut`](modelle.md#helperout) die Werte des Registers.

- **Rolle:** Mitglied mit `organisation.helfer`, für eine neue Verknüpfung auch `mitglieder.lesen` (seit #1113). **Modul:** `organisation`, zusätzlich `mitglieder`.
- **Body:** [`RegisterLinkInput`](modelle.md#registerlinkinput). `register_person_id` = `null` entfernt die Verknüpfung.
- **Antwort `200`:** [`HelperOut`](modelle.md#helperout)
- **Fehler:** `403` ohne `organisation.helfer` und bei einer neuen Verknüpfung ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul Mitgliederverwaltung oder für eine unbekannte oder fremde Person, `422`, wenn die Person des Registers nicht zu diesem Verein gehört oder ausgetreten oder verstorben ist, `409` mit `already_exists`, wenn sie in der Gruppe schon als Helfer steht oder der Helfer ein Mitglied der Gruppe ist.

### GET /api/v1/g/{slug}/organisation/helpers/{helper_id}/requests

Listet die Projekte, für die die Person angefragt wurde, neueste zuerst, mit Antwort und Schichten.

**Brechende Änderung (#1275):** Die Liste kommt seitenweise.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`HelperProjectPage`](modelle.md#helperprojectpage)
- **Fehler:** `404` für eine unbekannte oder fremde Person, `403` ohne `organisation.helfer`.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/requests

Liest die Anfrageliste eines Projekts nach Name, mit den Antworten des Vorgängerprojekts („Vorjahr“).

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Query:**

| Parameter | Typ | Bedeutung |
|---|---|---|
| `status` | [`RequestStatus`](modelle.md#requeststatus) | nur diese Antwort |
| `mine` | Bool, Standard `false` | nur Anfragen, die der Aufrufer gestellt hat („von mir angefragt“); ein App-Admin ohne Mitgliedschaft bekommt eine leere Liste |
| `circle` | Text, höchstens 200 Zeichen | nur Personen dieses Kreises |
| `q` | Text, höchstens 200 Zeichen | sucht in den Namen |

- **Antwort `200`:** Liste von [`HelperRequestOut`](modelle.md#helperrequestout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.helfer`, `422` bei unbekanntem `status` oder zu langem Text.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/requests

Setzt Personen der Kartei auf die Anfrageliste. Wer schon darauf steht, wird übersprungen.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Body:** [`HelperRequestInput`](modelle.md#helperrequestinput)
- **Antwort `201`:** Liste von [`HelperRequestOut`](modelle.md#helperrequestout) der neuen Anfragen
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.helfer`, `422` bei einer Person einer anderen Gruppe (oder unbekannt) oder einer leeren oder zu langen Liste.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/requests/previous

„Vorjahr übernehmen“: Setzt jede Person des Vorgängerprojekts offen auf die Liste. Die Notizen der Personen bleiben, Notizen und Wünsche der alten Anfragen kommen nicht mit. Wer schon auf der Liste steht, wird übersprungen.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Antwort `200`:** [`TakeOverOut`](modelle.md#takeoverout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.helfer`, `422` wenn das Projekt kein Vorgängerprojekt hat.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/requests/export

Lädt die Anfrageliste als Excel- oder CSV-Datei herunter, eine Arbeitsliste für die, die anfragen. Sie enthält Telefon, E-Mail und Notizen.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Query:** `format` (`xlsx` oder `csv`, Standard `xlsx`).
- **Antwort `200`:** die Datei (`application/vnd.openxmlformats-officedocument.spreadsheetml.sheet` bzw. `text/csv; charset=utf-8`) mit `Content-Disposition: attachment`. Die Spalten tragen Namen, die der Import der Kartei wiedererkennt: Vorname, Nachname, Telefon, E-Mail, Kreis, Zuordnung, Antwort, Angefragt von, Angefragt am, dazu Schichten, Wünsche, Notiz und die Antwort des Vorjahrs.
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.helfer`, `422` bei unbekanntem `format`, `429` über der Begrenzung „export“ (30 je 60 Sekunden und Nutzer, gemeinsam mit den anderen Exporten, `Retry-After` nennt die Sekunden).

### GET /api/v1/g/{slug}/organisation/helper-requests/{helper_request_id}

Liest eine Anfrage.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Antwort `200`:** [`HelperRequestOut`](modelle.md#helperrequestout)
- **Fehler:** `404` für eine unbekannte oder fremde Anfrage, `403` ohne `organisation.helfer`.

### PATCH /api/v1/g/{slug}/organisation/helper-requests/{helper_request_id}

Ändert eine Anfrage, nur die gesendeten Felder. Wechselt die Antwort von `open` auf eine andere und fehlt der Anfragende, tragen der Aufrufer und der heutige Tag sich ein.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Body:** [`HelperRequestPatch`](modelle.md#helperrequestpatch)
- **Antwort `200`:** [`HelperRequestOut`](modelle.md#helperrequestout)
- **Fehler:** `404` für eine unbekannte oder fremde Anfrage, `403` ohne `organisation.helfer`, `422` bei einem Wert, der eine Regel bricht (zum Beispiel Schichten außerhalb von 0 bis 99 oder ein Anfragender einer anderen Gruppe), und bei einem gesendeten `null` für `status` („Das Feld braucht einen Wert.“), außerdem, wenn die Person im selben Moment aus der Kartei gelöscht wurde (#1057).

### DELETE /api/v1/g/{slug}/organisation/helper-requests/{helper_request_id}

Nimmt eine Anfrage von der Liste. Die Person bleibt in der Kartei.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Antwort `204`:** leer
- **Fehler:** `404` für eine unbekannte oder fremde Anfrage, `403` ohne `organisation.helfer`.

### GET /api/v1/g/{slug}/organisation/helper-requests/{helper_request_id}/events

Liefert den Verlauf der Anfrage (Protokollart `organisation.request`), neueste Einträge zuerst.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Query:** `event` (Text, höchstens 32 Zeichen, nur dieses Ereignis).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`EventPageOut`](modelle.md#eventpageout). Ereignis `correction` ist eine Korrektur, die übrigen Ereignisse beschreiben angelegte und geänderte Anfragen mit `data.changes` = `{Feld: [alt, neu]}`.
- **Fehler:** `404` für eine unbekannte oder fremde Anfrage, `403` ohne `organisation.helfer`.

### POST /api/v1/g/{slug}/organisation/helper-requests/{helper_request_id}/events

Fügt dem Verlauf eine Korrektur hinzu (`event` = `correction`). Frühere Einträge bleiben unverändert.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Antwort `201`:** [`EventOut`](modelle.md#eventout)
- **Fehler:** `404` und `403` wie oben, `422` bei leerer oder nur aus Leerraum bestehender Notiz („Bitte eine Notiz angeben.“) oder mehr als 2000 Zeichen.

---

## Organisation: Vorlagen und Wiederholung

Vorlagen für wiederkehrende Veranstaltungen (#448). Eine Vorlage hält Arbeitspakete, Aufgaben, Meilensteine und Checklisten mit Tagen relativ zum Veranstaltungstag (bei `project` zum ersten Tag) und mit Funktionen statt Personen. Es gelten die Regeln des Abschnitts „Organisation: Projekte“ (Modul ausgeschaltet oder Nicht-Mitglied `404`, `422` mit Meldung in `message`).

- **Rechte:** Alle Vorlagen-Routen brauchen `organisation.vorlagen`, ohne `403`. Ein Projekt aus einer Vorlage anzulegen braucht zusätzlich `organisation.schreiben`. `copy` und `shift` brauchen nur `organisation.schreiben`.
- **Infozettel:** Texte, Schalter und Ort bzw. Hinweis der Bereiche (#607) kommen bei „Nächstes Mal planen“ und in Vorlagen mit (Teil `info_sheet` in `extras`, siehe „Organisation: Infozettel“). Der Ansprechpartner (Name und Telefon) kommt nur bei `copy` mit, nie in eine Vorlage, das Bild nie.
- **Fremde Gruppen:** Eine unbekannte Vorlage, ein unbekanntes Projekt oder eines einer anderen Gruppe antwortet mit `404`. Das gilt auch für `template_id` im Body von `POST …/projects/{project_id}/template`.
- **Dokument:** Eine Vorlage ist dasselbe Dokument wie die Datei von Export und Import ([`TemplateDocument`](modelle.md#templatedocument), Format `tutti.organisation.template`, Version 1). Unbekannte Felder lehnt die API mit `422` ab.
- **Fehler `422` beim Schreiben einer Vorlage:** Verstoß gegen eine Regel, z. B. ein Versatz außerhalb des erlaubten Bereichs, eine Uhrzeit, die nicht auf einer Viertelstunde liegt, ein Verweis auf einen unbekannten Schlüssel oder ein Kreis in `depends_on`. `errors` nennt den Weg im Dokument der Vorlage, etwa `tasks.2.due_offset`, beim Ersetzen mit `document.` davor. Ein Kreis und zu viele Einträge zusammen gehören zu keinem einzelnen Feld.

### GET /api/v1/g/{slug}/organisation/templates

Listet die Vorlagen der Gruppe nach Name.

- **Rolle:** Mitglied mit `organisation.vorlagen`. **Modul:** `organisation`.
- **Antwort `200`:** Liste von [`TemplateSummaryOut`](modelle.md#templatesummaryout) mit der Zahl der Einträge und der daraus entstandenen Projekte.
- **Fehler:** `403` ohne `organisation.vorlagen`.

### POST /api/v1/g/{slug}/organisation/templates

Legt eine Vorlage aus einem Dokument an, etwa einer exportierten Datei.

- **Rolle:** Mitglied mit `organisation.vorlagen`. **Modul:** `organisation`.
- **Body:** [`TemplateDocument`](modelle.md#templatedocument)
- **Antwort `201`:** [`TemplateOut`](modelle.md#templateout)
- **Fehler:** `403` ohne `organisation.vorlagen`, `422` siehe oben.

### GET /api/v1/g/{slug}/organisation/templates/{template_id}

Liest eine Vorlage mit ihrem ganzen Inhalt.

- **Rolle:** Mitglied mit `organisation.vorlagen`. **Modul:** `organisation`.
- **Antwort `200`:** [`TemplateOut`](modelle.md#templateout)
- **Fehler:** `404` für eine unbekannte oder fremde Vorlage, `403` ohne `organisation.vorlagen`.

### PUT /api/v1/g/{slug}/organisation/templates/{template_id}

Ersetzt den ganzen Inhalt einer Vorlage. Bereits angelegte Projekte ändern sich nicht.

- **Rolle:** Mitglied mit `organisation.vorlagen`. **Modul:** `organisation`.
- **Body:** [`TemplateReplaceInput`](modelle.md#templatereplaceinput): der Inhalt als `document` und die gelesene `version`
- **Antwort `200`:** [`TemplateOut`](modelle.md#templateout)
- **Fehler:** `404` für eine unbekannte oder fremde Vorlage, `403` ohne `organisation.vorlagen`, `409` `version_conflict`, wenn jemand seit dieser `version` gespeichert hat, `422` siehe oben.

### DELETE /api/v1/g/{slug}/organisation/templates/{template_id}

Löscht eine Vorlage. Projekte, die daraus entstanden sind, bleiben bestehen.

- **Rolle:** Mitglied mit `organisation.vorlagen`. **Modul:** `organisation`.
- **Antwort `204`:** leer
- **Fehler:** `404` für eine unbekannte oder fremde Vorlage, `403` ohne `organisation.vorlagen`.

### GET /api/v1/g/{slug}/organisation/templates/{template_id}/preview

Rechnet die Tage der Vorlage auf einen Ankertag und schlägt Personen vor. Die Vorschläge kommen aus dem letzten Projekt der Vorlage: Für jede Funktion die Person, die sie dort am häufigsten hatte. Die Route schreibt nichts.

- **Rolle:** Mitglied mit `organisation.vorlagen`. **Modul:** `organisation`.
- **Query:** `anchor` (Datum `YYYY-MM-DD`, Pflicht): Veranstaltungstag bei `event`, erster Tag bei `project`.
- **Antwort `200`:** [`PreviewOut`](modelle.md#previewout)
- **Fehler:** `404` für eine unbekannte oder fremde Vorlage, `403` ohne `organisation.vorlagen`, `422` bei fehlendem oder ungültigem `anchor` oder wenn ein Tag danach außerhalb der Grenzen für Datumsfelder läge (#1057, #1183, siehe [Konventionen](README.md#konventionen)).

### POST /api/v1/g/{slug}/organisation/templates/{template_id}/projects

Legt ein Projekt aus einer Vorlage an. Das Projekt hängt danach nicht mehr an der Vorlage: Es merkt sich `origin_template_id` und das letzte Projekt der Vorlage als `origin_project_id`, spätere Änderungen der Vorlage berühren es nicht.

- **Rolle:** Mitglied mit `organisation.vorlagen` und `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`UseInput`](modelle.md#useinput). Fehlen `people` oder `lead`, gelten die Vorschläge wie in der Vorschau; `lead` als `{}` lässt die Leitung leer, in `people` nicht genannte Funktionen bleiben ohne Person.
- **Antwort `201`:** [`ProjectOut`](modelle.md#projectout)
- **Fehler:** `404` für eine unbekannte oder fremde Vorlage, `403` ohne `organisation.vorlagen` oder ohne `organisation.schreiben`, `422` ohne `anchor` (Pflicht), wenn eine `membership_id` nicht zu einem Mitglied der Gruppe gehört oder wenn ein Tag danach außerhalb der Grenzen für Datumsfelder läge (#1183, siehe [Konventionen](README.md#konventionen)). `errors` nennt bei einer Person ihre Stelle in der Liste (`people.1.membership_id`).

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/people

Listet die Personen, die im Projekt für etwas verantwortlich sind, mit ihrer bisherigen Funktion. Die `person_key` sind die Schlüssel für `roles` beim Speichern als Vorlage.

- **Rolle:** Mitglied mit `organisation.vorlagen`. **Modul:** `organisation`.
- **Antwort `200`:** Liste von [`PersonOfProjectOut`](modelle.md#personofprojectout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.vorlagen`, `422` wenn das Projekt Tage hat, aber keinen Tag, an dem es hängt (Veranstaltungstag bzw. erster Tag), oder eine Veranstaltung Tage, aber noch keinen Veranstaltungstag hat.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/template

Speichert ein Projekt als Vorlage: Tage werden Versätze zum Veranstaltungstag, Personen werden Funktionen, Stände, Haken und Erledigt-Tage fallen weg.

- **Rolle:** Mitglied mit `organisation.vorlagen`. **Modul:** `organisation`.
- **Body:** [`SaveInput`](modelle.md#saveinput). Mit `template_id` ersetzt die Route den Inhalt dieser Vorlage, sonst legt sie eine neue an.
- **Antwort `201`:** [`TemplateOut`](modelle.md#templateout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt oder eine `template_id` einer anderen Gruppe, `403` ohne `organisation.vorlagen`, `422` wenn das Projekt Tage, aber keinen Ankertag hat, wenn eine Veranstaltung Tage, aber noch keinen Veranstaltungstag hat, oder ein Wert eine Regel verletzt. Ohne `organisation.schreiben` bleibt das Projekt unverändert; mit dem Recht schreibt die Route die Funktionen auch in die Einträge des Projekts, damit das nächste Projekt die Personen vorschlagen kann.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/copy

„Nächstes Mal planen“: Plant ein Projekt ohne Vorlage noch einmal auf einem neuen Tag. Die Tage ziehen mit dem Ankertag mit, Kontakte kommen mit, Stände, Haken und Erledigt-Tage nicht. Das Original steht im Ergebnis als `origin_project_id`.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`CopyInput`](modelle.md#copyinput). Mit `requests: true` kommen die Anfragen an Helfer (#542) als offene Anfragen ins neue Projekt. Das braucht zusätzlich `organisation.helfer`, weil die Anfragen Namen aus der Helferkartei tragen.
- **Antwort `201`:** [`ProjectOut`](modelle.md#projectout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.schreiben` oder bei `requests: true` ohne `organisation.helfer`, `422` ohne `anchor` (Pflicht) oder bei einer Veranstaltung, die Tage, aber noch keinen Veranstaltungstag hat, oder wenn ein Tag danach außerhalb der Grenzen für Datumsfelder läge (#1057, #1183, siehe [Konventionen](README.md#konventionen)). Ein früher gespeicherter Tag mit einem Tippfehler im Jahr kommt mit und hält die Kopie nicht auf. Steckt der Tippfehler im Veranstaltungstag oder ersten Tag des alten Projekts, kommt `422`, bis er dort berichtigt ist, sobald ein richtiger Tag dadurch falsch würde.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/shift

Verschiebt alle Tage eines Projekts, auf einen neuen Ankertag oder um eine Zahl von Tagen. Das Protokoll des Projekts trägt das Ereignis `shifted`.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`ShiftInput`](modelle.md#shiftinput), genau eines von `anchor` und `days`.
- **Antwort `200`:** [`ProjectOut`](modelle.md#projectout) mit den neuen Tagen
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.schreiben`, `422` wenn weder oder beide Werte gesendet werden („Bitte entweder anchor oder days angeben.“), wenn `anchor` bei einem Projekt ohne Ankertag kommt, wenn `days` 0 ist oder wenn ein Tag danach außerhalb der Grenzen für Datumsfelder läge (#1057, #1183, siehe [Konventionen](README.md#konventionen)). `detail.errors` nennt `anchor` oder `days`, je nachdem, was gesendet wurde. Dann ändert sich nichts. Ein früher gespeicherter Tag mit einem Tippfehler im Jahr wandert mit und hält das Projekt nicht auf.

---

## Organisation: Schichtplan

Der Schichtplan eines Projekts (#541): Tage, Bereiche, Schichten mit eingeteilten Personen und Platzhaltern sowie Zuständigkeiten (Verantwortliche, Erster, Letzter). Es gelten die Regeln des Abschnitts „Organisation: Projekte“ (Modul ausgeschaltet oder Nicht-Mitglied `404`, `422` mit Meldung in `message`).

- **Rechte:** Lesen braucht nur `organisation.lesen`, der Plan enthält Namen, nie Telefonnummern. Jede Änderung braucht `organisation.schichten`, ohne `403`. Das Recht haben die Rollen Organisation und Vorstand, die Rolle Mitglied nicht. Es ist unabhängig von `organisation.schreiben` und `organisation.helfer`.
- **Fremde Gruppen:** Ein unbekanntes Projekt, ein unbekannter Tag, Bereich, eine unbekannte Schicht, Einteilung oder Zuständigkeit, oder eine einer anderen Gruppe antwortet mit `404`.
- **Version:** Jede Schicht trägt eine `version`, die bei jeder Änderung der Schicht oder ihrer Plätze steigt. Wer Schicht oder Plätze ändert oder die Schicht löscht, sendet die gelesene `version` (im Body, bei `DELETE` als Query). Weicht sie ab, antwortet die API mit `409` und einer Meldung in `message`; so überschreiben sich zwei Organisatoren nicht. Ohne `version` entfällt die Prüfung.
- **Ändern mit `PATCH`:** Nur gesendete Felder ändern sich. `null` leert nur Felder, die leer sein dürfen (Titel eines Tags, Farbe eines Bereichs, Ende und Bezeichnung einer Schicht, Platzhalter und eigene Zeit eines Platzes); `null` für ein Pflichtfeld wie `needed`, `kind`, `places` oder `tentative` antwortet mit `422`. Eine geänderte Schicht setzt eigene Zeiten, die nicht mehr in ihr liegen, auf die ganze Schicht zurück. Eine eigene Endzeit „bis Schluss“ reicht höchstens bis 03:00 am Folgetag. Archivierte Personen lassen sich nicht neu einteilen.
- **Zeiten:** Uhrzeiten liegen auf Viertelstunden. Ein Ende vor dem Beginn bedeutet den nächsten Tag, `until_close` („bis Schluss“) steht ohne `end_time`.
- **Mehr als nötig:** Es dürfen mehr Personen eingeteilt werden als gebraucht (`over`). Überschneidungen einer Person mit anderen Schichten, auch in anderen Projekten der Gruppe, zeigt `…/shift-plan/people`, vor dem Einteilen `…/shift-plan/elsewhere`; sie verhindern nichts.
- **Helferkartei:** Die Zahl der Schichten je Person fließt als `shifts_planned` in die Anfragen ein, `mismatch` zeigt, wo Zusage und Plan auseinanderlaufen (siehe [`HelperRequestOut`](modelle.md#helperrequestout)).

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/shift-plan

Liest den ganzen Plan: Tage, Bereiche, Schichten mit Plätzen (nach Tag und Beginn), Zuständigkeiten und die Zahlen insgesamt, je Tag und je Bereich.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** [`ShiftPlanOut`](modelle.md#shiftplanout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.lesen`.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/shift-plan.pdf

Zeichnet den Schichtplan als PDF im Druckdesign der Gruppe: Logo oben rechts, Gruppenname und Titel in der Schmuckschrift, Hauptfarbe der Gruppe. Eine Seite pro Tag, solange der Tag auf eine Seite passt (Spaltenbreite nach Inhalt, kleinerer Kopf, Schrift bis 6,5 pt); sonst läuft der Tag auf weitere Seiten mit dem Hinweis „<Wochentag> passt nicht auf A4, drucke A3“. Ein SVG-Logo wird über sein beim Hochladen erzeugtes Druck-PNG gedruckt. Telefonnummern stehen nicht darin. Es ist dieselbe Datei wie die der Webseite `…/shifts.pdf`, gedacht zum Teilen und Drucken in den Apps.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation` (ausgeschaltet: `404`).
- **Query:**

| Parameter | Typ | Bedeutung |
|---|---|---|
| `day` | Datum `YYYY-MM-DD`, optional | nur dieser Tag; ohne alle Tage des Plans |
| `paper` | `a4` (Standard) oder `a3` | Papier, immer quer |
| `marks` | [`ShiftMarks`](modelle.md#shiftmarks), Standard `none` | Markierungen: `gaps` roter Balken und rot hinterlegtes „N fehlen“ an Schichten mit freien Plätzen, `unasked` gelb hinterlegte Namen von Eingeteilten, die noch nicht gefragt wurden (nur mit `organisation.helfer`, sonst ohne Markierung und ohne Fehler), `both` beides; mit Markierung steht eine Legende im unteren Rand; ohne `marks` bleibt das PDF unverändert |

- **Antwort `200`:** das PDF (`application/pdf`) als Download: `Content-Disposition: attachment` mit dem Dateinamen „Schichtplan <Projekt>[ <Tag>].pdf“, `Cache-Control: private, no-store`
- **Fehler:** `404` für einen Tag, der nicht im Plan steht, und für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.lesen`, `422` für ein unbekanntes `paper` oder `marks` oder ein ungültiges Datum, `429` über dem Limit `shifts`.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/shift-plan/people

Listet jede Person des Plans (Karteiperson oder Mitglied) mit ihren Schichten und Zuständigkeiten nach Name. Schichten derselben Karteiperson zur selben Zeit in anderen Projekten der Gruppe, die nicht abgeschlossen oder abgesagt sind, stehen unter `overlaps_elsewhere` (#1182), wie der Hinweis beim Einteilen im Web.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Query:**

| Parameter | Typ | Bedeutung |
|---|---|---|
| `overlaps` | Bool, Standard `false` | nur Personen, deren Schichten sich überschneiden, auch mit einem anderen Projekt |

- **Antwort `200`:** Liste von [`ShiftPersonOut`](modelle.md#shiftpersonout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.lesen`.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/shift-plan/elsewhere

Listet die Schichten der genannten Karteipersonen in den anderen Projekten der Gruppe, für eine Warnung, bevor jemand eingeteilt wird (#1257). Die Personen müssen noch nicht im Plan stehen; für Eingeteilte nennt `…/shift-plan/people` dieselben Schichten unter `overlaps_elsewhere`. Es zählen nur Projekte, die nicht abgeschlossen oder abgesagt sind, und nur die Tage dieses Plans samt dem Tag davor und danach.

Zwei Zeiten überschneiden sich, wenn jede vor dem Ende der anderen beginnt. Folgt eine Schicht direkt auf die andere, ist das keine Überschneidung.

**Brechende Änderung (#1325):** `person_id` heißt `person_ids`.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Query:**

| Parameter | Typ | Bedeutung |
|---|---|---|
| `person_ids` | UUID, 1- bis 100-mal | Personen der Helferkartei; für mehrere wiederholen |

- **Antwort `200`:** Liste von [`PersonShiftElsewhereOut`](modelle.md#personshiftelsewhereout), je Person zusammen und nach Beginn. Wer keine solche Schicht hat oder nicht in der Kartei der Gruppe steht, fehlt.
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.lesen`, `422` ohne `person_ids`, bei mehr als 100 oder einer ungültigen UUID.

### GET /api/v1/g/{slug}/organisation/shifts/{shift_id}

Liest eine Schicht mit ihren Plätzen und `version`.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** [`ShiftOut`](modelle.md#shiftout)
- **Fehler:** `404` für eine unbekannte oder fremde Schicht, `403` ohne `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/shift-days

Fügt dem Plan einen Tag hinzu (Aufbau, Veranstaltung oder Abbau).

- **Rolle:** Mitglied mit `organisation.schichten`. **Modul:** `organisation`.
- **Body:** [`ShiftDayInput`](modelle.md#shiftdayinput)
- **Antwort `201`:** [`ShiftDayOut`](modelle.md#shiftdayout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.schichten`, `409` mit `already_exists` für einen Tag, den der Plan schon hat, und mit `limit_reached` bei erreichter Obergrenze.

### PATCH /api/v1/g/{slug}/organisation/shift-days/{shift_day_id}

Ändert einen Tag, nur die gesendeten Felder.

- **Rolle:** Mitglied mit `organisation.schichten`. **Modul:** `organisation`.
- **Body:** [`ShiftDayPatch`](modelle.md#shiftdaypatch)
- **Antwort `200`:** [`ShiftDayOut`](modelle.md#shiftdayout)
- **Fehler:** `404` für einen unbekannten oder fremden Tag, `403` ohne `organisation.schichten`, `422` wie beim Anlegen.

### DELETE /api/v1/g/{slug}/organisation/shift-days/{shift_day_id}

Löscht einen Tag mit seinen Schichten, Plätzen und Zuständigkeiten. Hat die Mitbringliste (#544) an dem Tag Kategorien, bleibt er stehen: Erst die Kategorien löschen oder auf einen anderen Tag legen.

- **Rolle:** Mitglied mit `organisation.schichten`. **Modul:** `organisation`.
- **Antwort `204`:** leer
- **Fehler:** `404` für einen unbekannten oder fremden Tag, `403` ohne `organisation.schichten`, `409` (`in_use`), solange die Mitbringliste Kategorien an dem Tag hat.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/shift-areas

Fügt dem Plan einen Bereich hinzu, zum Beispiel Kasse oder Spülen.

- **Rolle:** Mitglied mit `organisation.schichten`. **Modul:** `organisation`.
- **Body:** [`ShiftAreaInput`](modelle.md#shiftareainput); `location` und `hint` stehen auf den Infozetteln (#607)
- **Antwort `201`:** [`ShiftAreaOut`](modelle.md#shiftareaout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.schichten`, `409` mit `already_exists` für einen Namen, den der Plan schon hat, und mit `limit_reached` bei erreichter Obergrenze, `422` für eine unbekannte Farbe.

### PATCH /api/v1/g/{slug}/organisation/shift-areas/{shift_area_id}

Ändert einen Bereich, nur die gesendeten Felder.

- **Rolle:** Mitglied mit `organisation.schichten`. **Modul:** `organisation`.
- **Body:** [`ShiftAreaPatch`](modelle.md#shiftareapatch)
- **Antwort `200`:** [`ShiftAreaOut`](modelle.md#shiftareaout)
- **Fehler:** `404` für einen unbekannten oder fremden Bereich, `403` ohne `organisation.schichten`, `422` wie beim Anlegen.

### DELETE /api/v1/g/{slug}/organisation/shift-areas/{shift_area_id}

Löscht einen Bereich mit seinen Schichten, Plätzen und Verantwortlichen.

- **Rolle:** Mitglied mit `organisation.schichten`. **Modul:** `organisation`.
- **Antwort `204`:** leer
- **Fehler:** `404` für einen unbekannten oder fremden Bereich, `403` ohne `organisation.schichten`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/shift-plan/shifts

Fügt einem Bereich an einem Tag eine Schicht hinzu.

- **Rolle:** Mitglied mit `organisation.schichten`. **Modul:** `organisation`.
- **Body:** [`ShiftCreateInput`](modelle.md#shiftcreateinput)
- **Antwort `201`:** [`ShiftOut`](modelle.md#shiftout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.schichten`, `422` für Zeiten neben den Viertelstunden, einen Tag oder Bereich eines anderen Projekts, `409` mit `limit_reached` bei erreichter Obergrenze.

### PATCH /api/v1/g/{slug}/organisation/shifts/{shift_id}

Ändert eine Schicht, nur die gesendeten Felder. Die Plätze bleiben.

- **Rolle:** Mitglied mit `organisation.schichten`. **Modul:** `organisation`.
- **Body:** [`ShiftPatch`](modelle.md#shiftpatch), mit der gelesenen `version`.
- **Antwort `200`:** [`ShiftOut`](modelle.md#shiftout)
- **Fehler:** `404` für eine unbekannte oder fremde Schicht, `403` ohne `organisation.schichten`, `409` wenn die Schicht sich seit dem Lesen geändert hat, `422` wie beim Anlegen.

### DELETE /api/v1/g/{slug}/organisation/shifts/{shift_id}

Löscht eine Schicht mit ihren Plätzen.

- **Rolle:** Mitglied mit `organisation.schichten`. **Modul:** `organisation`.
- **Query:**

| Parameter | Typ | Bedeutung |
|---|---|---|
| `version` | Zahl, optional | gelesene Version der Schicht, eine andere ergibt `409` |

- **Antwort `204`:** leer
- **Fehler:** `404` für eine unbekannte oder fremde Schicht, `403` ohne `organisation.schichten`, `409` bei abweichender `version`.

### POST /api/v1/g/{slug}/organisation/shifts/{shift_id}/assignments

Besetzt Plätze einer Schicht mit einer Person der Kartei oder einem Platzhalter (eine Gruppe, die erst später Namen bekommt).

- **Rolle:** Mitglied mit `organisation.schichten`. **Modul:** `organisation`.
- **Body:** [`ShiftAssignmentInput`](modelle.md#shiftassignmentinput), mit der gelesenen `version` der Schicht.
- **Antwort `201`:** [`ShiftOut`](modelle.md#shiftout), die Schicht mit allen Plätzen und neuer `version`.
- **Fehler:** `404` für eine unbekannte oder fremde Schicht, `403` ohne `organisation.schichten`, `409` wenn die Schicht sich seit dem Lesen geändert hat (`version_conflict`), die Person schon in der Schicht steht (`already_exists`) oder archiviert ist (`archived`), `422` für eine Person einer anderen Gruppe, eine eigene Zeit außerhalb der Schicht oder wenn weder Person noch Platzhalter gesendet wird.

### PATCH /api/v1/g/{slug}/organisation/shift-assignments/{shift_assignment_id}

Ändert eigene Zeit, „vorläufig“ oder die Zahl der Plätze eines Platzhalters.

- **Rolle:** Mitglied mit `organisation.schichten`. **Modul:** `organisation`.
- **Body:** [`ShiftAssignmentPatch`](modelle.md#shiftassignmentpatch), mit der gelesenen `version` der Schicht.
- **Antwort `200`:** [`ShiftOut`](modelle.md#shiftout)
- **Fehler:** `404` für eine unbekannte oder fremde Einteilung, `403` ohne `organisation.schichten`, `409` bei abweichender `version`, `422` bei einem Wert, der eine Regel verletzt.

### DELETE /api/v1/g/{slug}/organisation/shift-assignments/{shift_assignment_id}

Gibt einen Platz wieder frei.

- **Rolle:** Mitglied mit `organisation.schichten`. **Modul:** `organisation`.
- **Query:**

| Parameter | Typ | Bedeutung |
|---|---|---|
| `version` | Zahl, optional | gelesene Version der Schicht, eine andere ergibt `409` |

- **Antwort `204`:** leer
- **Fehler:** `404` für eine unbekannte oder fremde Einteilung, `403` ohne `organisation.schichten`, `409` bei abweichender `version`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/shift-roles

Trägt einem Tag einen Verantwortlichen, einen Ersten oder einen Letzten ein.

- **Rolle:** Mitglied mit `organisation.schichten`. **Modul:** `organisation`.
- **Body:** [`ShiftRoleInput`](modelle.md#shiftroleinput)
- **Antwort `201`:** [`ShiftRoleOut`](modelle.md#shiftroleout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.schichten`, `422` für `lead` ohne Bereich, Person und Mitglied zugleich, eine Person oder ein Mitglied einer anderen Gruppe, weder Person noch Funktion, `409` mit `limit_reached` bei erreichter Obergrenze.

### DELETE /api/v1/g/{slug}/organisation/shift-roles/{shift_role_id}

Löscht eine Zuständigkeit.

- **Rolle:** Mitglied mit `organisation.schichten`. **Modul:** `organisation`.
- **Antwort `204`:** leer
- **Fehler:** `404` für eine unbekannte oder fremde Zuständigkeit, `403` ohne `organisation.schichten`.

---

## Organisation: Infozettel

Der Infozettel für Helfer (#607): je Person eine Vorderseite mit Begrüßung, Einteilung, Aufgaben und Ansprechpartner und eine Rückseite mit Hinweisen, gedruckt als PDF. Es gelten die Regeln des Abschnitts „Organisation: Projekte“ (Modul ausgeschaltet oder Nicht-Mitglied `404`, `422` mit Meldung in `message`).

- **Rechte:** Einrichten und für andere drucken braucht `organisation.schichten`, ohne `403`. Das eigene Blatt eines Mitglieds braucht `organisation.eigene` (siehe „Organisation: Meine Aufgaben“).
- **Fremde Gruppen:** Ein unbekanntes oder fremdes Projekt antwortet mit `404`.
- **Texte:** `intro`, `plan_note`, `work_note` und `closing` dürfen die Platzhalter `{vorname}`, `{name}`, `{fest}`, `{verein}` und `{datum}` enthalten, höchstens 2000 Zeichen. Solange das Projekt keine eigenen Texte hat (`own` ist `false`), liefert die API die Texte der Druckvorlage der Gruppe („Druckvorlagen“ in der Verwaltung).
- **Telefon:** Auf dem Blatt steht nur die Nummer des Ansprechpartners, nie eine Nummer aus der Helferkartei.
- **Bereiche:** Ort (`location`) und Hinweis (`hint`) eines Bereichs stehen beim Bereich im Schichtplan; ohne Ort steht der Ort des Projekts auf dem Blatt.
- **Kopien und Vorlagen:** Texte und Schalter kommen bei „Nächstes Mal planen“ und in Vorlagen mit (Teil `info_sheet` in `extras`), ebenso Ort und Hinweis der Bereiche. Der Ansprechpartner kommt nur bei `copy` mit, nie in eine Vorlage, das Bild nie.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/info-sheet

Liest Texte, Bild, Ansprechpartner und Schalter des Infozettels.

- **Rolle:** Mitglied mit `organisation.schichten`. **Modul:** `organisation`.
- **Antwort `200`:** [`InfoSheetOut`](modelle.md#infosheetout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.schichten`.

### PUT /api/v1/g/{slug}/organisation/projects/{project_id}/info-sheet

Speichert den Infozettel des Projekts. Der Body ersetzt alles: weggelassene Texte werden leer gespeichert, weggelassene Schalter sind an. Danach ist `own` `true`.

- **Rolle:** Mitglied mit `organisation.schichten`. **Modul:** `organisation`.
- **Body:** [`InfoSheetFields`](modelle.md#infosheetfields)
- **Antwort `200`:** [`InfoSheetOut`](modelle.md#infosheetout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.schichten`, `422` für einen zu langen Text, eine Telefonnummer mit Buchstaben oder ohne `contact_name` oder ein `image_id`, das kein Foto (PNG, JPEG, WebP) aus den Dokumenten des Projekts ist.

### DELETE /api/v1/g/{slug}/organisation/projects/{project_id}/info-sheet

Löscht die eigenen Texte des Projekts: Es nutzt danach wieder die Texte der Druckvorlage der Gruppe (`own` ist `false`). Hat das Projekt keine eigenen Texte, ändert sich nichts, die Antwort ist dieselbe.

- **Rolle:** Mitglied mit `organisation.schichten`. **Modul:** `organisation`.
- **Antwort `200`:** [`InfoSheetOut`](modelle.md#infosheetout) mit dem Infozettel, der jetzt gilt
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.schichten`.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/info-sheets.pdf

Zeichnet die Infozettel der Personen im Schichtplan als PDF, nach Nachname. Jeder Druck merkt sich, was die Blätter zeigten, für „Seit dem letzten Druck geändert“ auf der Webseite.

- **Rolle:** Mitglied mit `organisation.schichten`. **Modul:** `organisation`.
- **Query:**

| Parameter | Typ | Bedeutung |
|---|---|---|
| `person_id` | UUID, optional | nur diese Person der Kartei (mit dem Mitglied, mit dem sie verknüpft ist) |
| `membership_id` | UUID, optional | nur dieses Mitglied, auch wenn es nur über einen Dienst eingetragen ist |
| `day` | Datum `YYYY-MM-DD`, optional | nur Personen mit einer Schicht an diesem Tag |
| `area_id` | UUID, optional | nur Personen mit einer Schicht in diesem Bereich |
| `format` | `a5` (Standard) oder `a4` | `a5`: zwei Blätter auf A4 quer mit Schnittmarken, `a4`: eines je Seite |
| `duplex` | Bool, Standard `true` | beidseitig; bei `a5` sind die Rückseiten für Wenden an der kurzen Kante vertauscht |

- **Antwort `200`:** das PDF (`application/pdf`) als Download mit `Content-Disposition: attachment`, `Cache-Control: private, no-store`
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt und immer, wenn die Auswahl niemanden mit Blatt ergibt (`person_id` ohne Blatt, `day` oder `area_id` ohne Einsätze von Personen, leerer Plan), `403` ohne `organisation.schichten`, `422` für ein unbekanntes `format`, ein ungültiges Datum oder mehr als 1000 Zettel in einem PDF (dann nach Tag oder Bereich drucken), `429` über dem Limit `shifts`.

---

## Organisation: Mitbringliste

Die Mitbringliste eines Projekts (#544): je Tag des Schichtplans Kategorien wie Kuchen oder Salat mit dem Bedarf und die Zusagen mit Person, Sorte, Anzahl, Hinweis und „unsicher“. Es gelten die Regeln des Abschnitts „Organisation: Projekte“ (Modul ausgeschaltet oder Nicht-Mitglied `404`, `422` mit Meldung in `message`).

- **Rechte:** Lesen braucht nur `organisation.lesen`, die Liste enthält Namen, nie Telefonnummern. Jede Änderung braucht `organisation.helfer` (Rollen Organisation und Vorstand), ohne `403`. Mitglieder tragen sich nicht selbst ein.
- **Fremde Gruppen:** Ein unbekanntes Projekt, eine unbekannte Kategorie oder Zusage, oder eine einer anderen Gruppe antwortet mit `404`.
- **Tage:** Eine Kategorie gehört zu einem Tag des Schichtplans desselben Projekts (`day_id`, siehe „Organisation: Schichtplan“). Ein Name steht je Tag nur einmal (ohne Groß- und Kleinschreibung).
- **Zahlen:** Unsichere Zusagen (`tentative`) zählen getrennt und decken den Bedarf nicht. `missing` und `surplus` eines Tages sind die Summen seiner Kategorien, ein Überschuss an Kuchen gleicht fehlende Salate nicht aus. Bedarf `0` heißt „ohne Ziel“: nichts fehlt, nichts ist zu viel.
- **Vorjahr:** Hat das Projekt ein Vorgängerprojekt (#448), trägt jede Kategorie in `last_year` die Zahlen der gleichnamigen Kategorie am selben Tag (Abstand zum Ankertag) des Vorgängers.
- **Gelöschte Personen:** Wird eine Person aus der Helferkartei gelöscht, bleiben ihre Zusagen mit `person_id` `null` und dem Namen „Person gelöscht“ stehen und zählen weiter wie vorher, `tentative` bleibt.
- **Kopien und Vorlagen:** „Nächstes Mal planen“ und Vorlagen übernehmen Kategorien und Bedarf (Teil `bring` in `extras`), nie Zusagen.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/bring-list

Liest die Liste: jeden Tag des Schichtplans mit seinen Kategorien (in ihrer Reihenfolge), deren Zusagen und Zahlen, die Summen je Tag und insgesamt und die Zahlen des Vorjahres.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** [`BringListOut`](modelle.md#bringlistout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/bring-categories

Legt eine Kategorie an einem Tag an.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Body:** [`BringCategoryInput`](modelle.md#bringcategoryinput)
- **Antwort `201`:** [`BringCategoryOut`](modelle.md#bringcategoryout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.helfer`, `409` mit `already_exists` für einen Namen, den der Tag schon hat, und mit `limit_reached` bei mehr als 200 Kategorien je Projekt, `422` für einen Tag eines anderen Projekts.

### GET /api/v1/g/{slug}/organisation/bring-categories/{bring_category_id}

Liest eine Kategorie mit Zusagen, Zahlen und denen des Vorjahres.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** [`BringCategoryOut`](modelle.md#bringcategoryout)
- **Fehler:** `404` für eine unbekannte oder fremde Kategorie, `403` ohne `organisation.lesen`.

### PATCH /api/v1/g/{slug}/organisation/bring-categories/{bring_category_id}

Ändert Tag, Name, Bedarf oder Reihenfolge, nur die gesendeten Felder. Die Zusagen bleiben bei der Kategorie, auch an einem anderen Tag. Ohne `position` (oder mit `null`) behält die Kategorie ihren Platz, an einem neuen Tag kommt sie ans Ende.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Body:** [`BringCategoryPatch`](modelle.md#bringcategorypatch)
- **Antwort `200`:** [`BringCategoryOut`](modelle.md#bringcategoryout)
- **Fehler:** `404` für eine unbekannte oder fremde Kategorie, `403` ohne `organisation.helfer`, `422` wie beim Anlegen und für `null` in `day_id`, `name` oder `needed`.

### DELETE /api/v1/g/{slug}/organisation/bring-categories/{bring_category_id}

Löscht eine Kategorie mit allen Zusagen.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Antwort `204`:** leer
- **Fehler:** `404` für eine unbekannte oder fremde Kategorie, `403` ohne `organisation.helfer`.

### POST /api/v1/g/{slug}/organisation/bring-categories/{bring_category_id}/pledges

Trägt eine Zusage ein: eine Person der Helferkartei oder ein Name. Dieselbe Person darf mehrere Sorten zusagen.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Body:** [`BringPledgeInput`](modelle.md#bringpledgeinput)
- **Antwort `201`:** [`BringPledgeOut`](modelle.md#bringpledgeout)
- **Fehler:** `404` für eine unbekannte oder fremde Kategorie, `403` ohne `organisation.helfer`, `422` ohne Person und Namen oder für eine Person einer anderen Gruppe, `409` mit `limit_reached` bei mehr als 500 Zusagen je Kategorie.

### PATCH /api/v1/g/{slug}/organisation/bring-pledges/{bring_pledge_id}

Ändert eine Zusage, nur die gesendeten Felder. Eine `person_id` ersetzt den Namen, ein `name` ohne `person_id` ersetzt die Person. Die Zusage einer gelöschten Person (`person_id` `null`, „Person gelöscht“) lässt sich ändern, ohne jemanden zu nennen, und bleibt dabei namenlos, bis eine `person_id` oder ein `name` kommt.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Body:** [`BringPledgePatch`](modelle.md#bringpledgepatch)
- **Antwort `200`:** [`BringPledgeOut`](modelle.md#bringpledgeout)
- **Fehler:** `404` für eine unbekannte oder fremde Zusage, `403` ohne `organisation.helfer`, `422` wie beim Anlegen und für `null` in `quantity` oder `tentative`.

### DELETE /api/v1/g/{slug}/organisation/bring-pledges/{bring_pledge_id}

Löscht eine Zusage.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Antwort `204`:** leer
- **Fehler:** `404` für eine unbekannte oder fremde Zusage, `403` ohne `organisation.helfer`.

### Zettel der Mitbringliste (#608)

Zu jeder Kategorie lässt sich eine Zettelvorlage wählen (Vorderseite mit Text und Platzhaltern, Rückseite zum Abhaken der Zutaten). Aus den Zusagen entstehen nummerierte Zettel zum Ausdrucken. Zettel zeigen nie eine Telefonnummer.

- **Rechte:** Vorlagen lesen mit `organisation.lesen`, anlegen, ändern und löschen mit `organisation.vorlagen`, das PDF mit `organisation.helfer`, ohne jeweils `403`. Modul ausgeschaltet oder Nicht-Mitglied `404`, ebenso eine Vorlage, ein Projekt oder eine Kategorie einer anderen Gruppe.
- **Nummern:** Sie laufen je Kategorie (`next_slip_number`). Eine Zusage bekommt beim ersten Druck je Stück eine Nummer (`slip_numbers` an der Zusage) und behält sie bei jedem weiteren Druck. Leerzettel (`blank`) ziehen aus demselben Zähler. Kategorien ohne Zettelvorlage druckt das PDF nicht.
- **Platzhalter im Text:** `{vorname}`, `{fest}`, `{tag}`, `{ort}`, `{uhrzeit}`, `{verein}`. `{ort}` und `{uhrzeit}` kommen aus `drop_off_place` und `drop_off_time` der Kategorie.
- **Speicher:** Bild und Beispiel zählen zum Speicher des Kontos. Ist er voll, antworten beide mit `409` und `code` `quota_exceeded`.

### GET /api/v1/g/{slug}/organisation/bring-slip-templates

Listet die Zettelvorlagen der Gruppe nach Name.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** Liste von [`SlipTemplateOut`](modelle.md#sliptemplateout)
- **Fehler:** `403` ohne `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/bring-slip-templates

Legt eine Zettelvorlage ohne Bild an.

- **Rolle:** Mitglied mit `organisation.vorlagen`. **Modul:** `organisation`.
- **Body:** [`SlipTemplateInput`](modelle.md#sliptemplateinput)
- **Antwort `201`:** [`SlipTemplateOut`](modelle.md#sliptemplateout)
- **Fehler:** `403` ohne `organisation.vorlagen`, `409` mit `already_exists` für einen Namen, den die Gruppe schon hat, und mit `limit_reached` bei mehr als 50 Vorlagen je Gruppe, `422` für zu lange Texte oder mehr als 40 Zutaten.

### POST /api/v1/g/{slug}/organisation/bring-slip-templates/example

Legt die Beispielvorlage „Kuchen“ mit Texten, Zutaten und der Zeichnung eines Kuchens an („Beispiel Kuchen anlegen“). Ist der Name vergeben, bekommt er eine Nummer. Kein Body.

- **Rolle:** Mitglied mit `organisation.vorlagen`. **Modul:** `organisation`.
- **Antwort `201`:** [`SlipTemplateOut`](modelle.md#sliptemplateout)
- **Fehler:** `403` ohne `organisation.vorlagen`, `409` mit `limit_reached` bei mehr als 50 Vorlagen und mit `quota_exceeded` bei vollem Speicher.

### GET /api/v1/g/{slug}/organisation/bring-slip-templates/{slip_template_id}

Liest eine Zettelvorlage.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** [`SlipTemplateOut`](modelle.md#sliptemplateout)
- **Fehler:** `404` für eine unbekannte oder fremde Vorlage, `403` ohne `organisation.lesen`.

### PATCH /api/v1/g/{slug}/organisation/bring-slip-templates/{slip_template_id}

Ändert eine Zettelvorlage, nur die gesendeten Felder. `title` und `body` dürfen `null` sein, `ingredients` ersetzt die ganze Liste.

- **Rolle:** Mitglied mit `organisation.vorlagen`. **Modul:** `organisation`.
- **Body:** [`SlipTemplatePatch`](modelle.md#sliptemplatepatch)
- **Antwort `200`:** [`SlipTemplateOut`](modelle.md#sliptemplateout)
- **Fehler:** `404` für eine unbekannte oder fremde Vorlage, `403` ohne `organisation.vorlagen`, `422` wie beim Anlegen und für `null` in `name`.

### DELETE /api/v1/g/{slug}/organisation/bring-slip-templates/{slip_template_id}

Löscht eine Zettelvorlage mit ihrem Bild. Kategorien, die sie nutzen, stehen danach ohne Vorlage (`slip_template_id` `null`), bereits vergebene Nummern bleiben.

- **Rolle:** Mitglied mit `organisation.vorlagen`. **Modul:** `organisation`.
- **Antwort `204`:** leer
- **Fehler:** `404` für eine unbekannte oder fremde Vorlage, `403` ohne `organisation.vorlagen`.

### GET /api/v1/g/{slug}/organisation/bring-slip-templates/{slip_template_id}/image

Lädt das Bild einer Vorlage.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** das Bild als `image/png`, `Cache-Control: private, no-store`
- **Fehler:** `404` für eine unbekannte oder fremde Vorlage und für eine Vorlage ohne Bild (`has_image` `false`), `403` ohne `organisation.lesen`.

### PUT /api/v1/g/{slug}/organisation/bring-slip-templates/{slip_template_id}/image

Ersetzt das Bild einer Vorlage. PNG, JPEG oder WebP bis 2 MB, gespeichert wird ein PNG von höchstens 1200 Pixeln.

- **Rolle:** Mitglied mit `organisation.vorlagen`. **Modul:** `organisation`.
- **Body:** `multipart/form-data` mit dem Feld `file`
- **Antwort `200`:** [`SlipTemplateOut`](modelle.md#sliptemplateout)
- **Fehler:** `404` für eine unbekannte oder fremde Vorlage, `403` ohne `organisation.vorlagen`, `422` für einen anderen Typ, eine zu große oder nicht lesbare Datei, `409` (`quota_exceeded`) bei vollem Speicher, `429` über dem Limit `upload`.

### DELETE /api/v1/g/{slug}/organisation/bring-slip-templates/{slip_template_id}/image

Entfernt das Bild einer Vorlage.

- **Rolle:** Mitglied mit `organisation.vorlagen`. **Modul:** `organisation`.
- **Antwort `200`:** [`SlipTemplateOut`](modelle.md#sliptemplateout) mit `has_image` `false`
- **Fehler:** `404` für eine unbekannte oder fremde Vorlage, `403` ohne `organisation.vorlagen`.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/bring-slips.pdf

Vergibt die Nummern der gewählten Zettel und liefert sie als PDF. Ohne Auswahl kommen die fest zugesagten Zusagen aller Kategorien mit Zettelvorlage.

**Brechende Änderung (#1285):** `pledge_id` heißt `pledge_ids`. Den alten Namen übergeht der Server wie jeden unbekannten Query-Parameter, dann kommen die Zettel aller festen Zusagen der Auswahl.

- **Rolle:** Mitglied mit `organisation.helfer`. **Modul:** `organisation`.
- **Parameter (Query):**
  - `day` (Datum, optional): nur Kategorien dieses Tages
  - `category_id` (UUID, optional): nur diese Kategorie
  - `pledge_ids` (UUID, mehrfach, höchstens 500, optional): nur diese Zusagen, auch unsichere
  - `tentative` (Bool, Standard `false`): unsichere Zusagen mitdrucken (ohne `pledge_ids`)
  - `blank` (Zahl 0 bis 100, Standard `0`): Leerzettel je Kategorie, die Nummern laufen weiter
  - `blank_only` (Bool, Standard `false`): nur Leerzettel, keine Zusagen
  - `format` (`a5` oder `a4`, Standard `a5`): `a5` setzt zwei auf A4 quer, `a4` einen je Seite
  - `duplex` (Bool, Standard `true`): beidseitig, die Rückseiten von A5 sind für das Wenden an der kurzen Kante vertauscht
- **Antwort `200`:** das PDF (`application/pdf`) als Download mit `Content-Disposition: attachment`, `Cache-Control: private, no-store`
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt, `403` ohne `organisation.helfer`, `422` für eine Kategorie oder Zusage, die nicht zur Auswahl gehört, eine Auswahl ohne Zettel, ein unbekanntes `format` oder mehr Zettel, als in ein PDF passen (dann wird nichts nummeriert), `429` über dem Limit `shifts`.

---

## Organisation: Verknüpfungen mit Inventar und Notenarchiv

Ein Projekt verweist auf Material aus dem Inventar (Vormerkung für einen Zeitraum) und auf Setlists aus dem Notenarchiv (#453). Es gelten die Regeln des Abschnitts „Organisation: Projekte“ (Nicht-Mitglied `404`, Meldung in `message`).

- **Rechte:** Lesen braucht `organisation.lesen`, jede Änderung `organisation.schreiben`, sonst `403`.
- **Module:** Die Routen der Vormerkungen antworten mit `404`, solange das Modul `inventar` der Gruppe ausgeschaltet ist oder der Nutzer das Inventar nicht lesen darf (`inventar.lesen`), die der Setlists, solange `noten` aus ist oder `noten.lesen` fehlt. Das gilt auch für `GET`, `PATCH` und `DELETE` einer einzelnen Vormerkung oder Verknüpfung.
- **Fremde Gruppen:** Ein unbekanntes Projekt, eine unbekannte Vormerkung oder Verknüpfung oder eine einer anderen Gruppe antwortet mit `404`.
- **Fehler `422`:** bei einem Gegenstand, den die Gruppe nicht sieht, einem Zeitraum mit Ende vor dem Anfang oder über einem Jahr, Einheiten, die nicht passen (über 1 bei einem Einzelstück, über dem Bestand), einer Setlist einer anderen Gruppe. Schon verknüpft ist `409` mit `already_exists`, eine erreichte Höchstzahl `409` mit `limit_reached`.
- **Vormerkung:** Eine Vormerkung eines Projekts ist eine echte Vormerkung. Im Zeitraum geht der Gegenstand an niemand anderen aus, siehe [Inventar: Ausgabe](#inventar-ausgabe). Wer `organisation.schreiben` oder `inventar.schreiben` hat, darf sie überstimmen (`override_reservation`) oder stornieren. Abgesagte und abgeschlossene Projekte sperren nicht, Bestände merken Einheiten vor. `hints` einer Vormerkung warnen, wenn der Gegenstand im Zeitraum ausgegeben oder in Reparatur ist oder doppelt vorgemerkt wurde.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/reservations

Listet die vorgemerkten Gegenstände des Projekts nach erstem Tag und Name, mit Hinweisen.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation` (und `inventar`).
- **Antwort `200`:** Liste von [`ReservationOut`](modelle.md#reservationout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt und bei ausgeschaltetem Inventar, `403` ohne `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/reservations

Merkt einen Gegenstand für einen Zeitraum des Projekts vor.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation` (und `inventar`).
- **Body:** [`ReservationInput`](modelle.md#reservationinput)
- **Antwort `201`:** [`ReservationOut`](modelle.md#reservationout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt und bei ausgeschaltetem Inventar, `403` ohne `organisation.schreiben`, `422` für einen unbekannten oder nicht sichtbaren Gegenstand, einen Gegenstand einer anderen Gruppe (freigegeben; vormerken lassen sich nur eigene Gegenstände), ein Ende vor dem Anfang, einen Zeitraum über einem Jahr oder Einheiten, die nicht passen.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/reservations/checklist

Macht aus den Vormerkungen die Checkliste „Material“ des Projekts oder ergänzt, was ihr fehlt.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation` (und `inventar`).
- **Antwort `200`:** [`MaterialChecklistOut`](modelle.md#materialchecklistout), `added` ist 0, wenn die Liste jeden Gegenstand schon hatte
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt und bei ausgeschaltetem Inventar, `403` ohne `organisation.schreiben`, `409` mit `conflict` ohne Vormerkungen.

### GET /api/v1/g/{slug}/organisation/reservations/{reservation_id}

Liest eine Vormerkung mit ihren Hinweisen.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation` (und `inventar`).
- **Antwort `200`:** [`ReservationOut`](modelle.md#reservationout)
- **Fehler:** `404` für eine unbekannte oder fremde Vormerkung und bei ausgeschaltetem Inventar, `403` ohne `organisation.lesen`.

### PATCH /api/v1/g/{slug}/organisation/reservations/{reservation_id}

Ändert Zeitraum, Einheiten oder Notiz einer Vormerkung, nur die gesendeten Felder. Der Gegenstand bleibt.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation` (und `inventar`).
- **Body:** [`ReservationPatch`](modelle.md#reservationpatch)
- **Antwort `200`:** [`ReservationOut`](modelle.md#reservationout)
- **Fehler:** `404` wie oben, `403` ohne `organisation.schreiben`, `422` für einen falschen Zeitraum oder Einheiten, die nicht passen.

### DELETE /api/v1/g/{slug}/organisation/reservations/{reservation_id}

Storniert die Vormerkung, der Gegenstand ist im Zeitraum wieder frei.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation` (und `inventar`).
- **Antwort `204`:** leer
- **Fehler:** `404` für eine unbekannte oder fremde Vormerkung und bei ausgeschaltetem Inventar, `403` ohne `organisation.schreiben`.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/committee

„Besprochen im Ausschuss“ (#772): Listet, wo das Protokoll des Ausschusses das Projekt behandelt hat, neueste Sitzung zuerst, mit dem Punkt und den Beschlüssen, die mit Punkt oder Projekt verknüpft sind. Vertrauliche Punkte und ihre Beschlüsse erscheinen nie. Ohne `ausschuss.lesen` oder bei ausgeschaltetem Modul `ausschuss` ist die Liste leer, ohne Fehler.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** Liste von [`ProjectDiscussionOut`](modelle.md#projectdiscussionout)
- **Fehler:** `403` ohne `organisation.lesen`, `404` für ein unbekanntes oder fremdes Projekt.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/cost-center

Meldet, ob das Projekt eine Kostenstelle der Buchhaltung ist (#693). Die Bücher gehören dem Verein und können in einer anderen Gruppe laufen, deshalb kommt hier nichts aus ihnen, nur ob es sie gibt und das Kürzel.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`.
- **Antwort `200`:** [`ProjectCostCenterOut`](modelle.md#projectcostcenterout).
- **Fehler:** `403` ohne `organisation.lesen`, `404` für ein unbekanntes oder fremdes Projekt.

### PUT /api/v1/g/{slug}/organisation/projects/{project_id}/cost-center

Macht das Projekt zur Kostenstelle oder beendet das. Beim Ausschalten wird eine Kostenstelle ohne Buchungen gelöscht und eine mit Buchungen archiviert, Gebuchtes bleibt zugeordnet. Ein Recht in der Buchhaltung ist nicht nötig.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation`.
- **Body:** [`ProjectCostCenterIn`](modelle.md#projectcostcenterin).
- **Antwort `200`:** [`ProjectCostCenterOut`](modelle.md#projectcostcenterout).
- **Fehler:** `403` ohne `organisation.schreiben`, `404` für ein unbekanntes oder fremdes Projekt, `409`, solange keine Gruppe des Vereins die Buchhaltung anhat.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/budget

Vergleicht Plan und Ist eines Projekts über alle Geschäftsjahre (#701), nur Summen und nie eine Buchung. Die Buchhaltung darf in einer anderen Gruppe laufen, entscheidend ist das Recht dort.

- **Rolle:** Mitglied mit `organisation.lesen`, dazu `buchhaltung.budget` oder `buchhaltung.lesen` in der führenden Gruppe der Buchhaltung. **Modul:** `organisation`.
- **Antwort `200`:** [`ProjectBudgetOut`](modelle.md#projectbudgetout).
- **Fehler:** `403` ohne `organisation.lesen` und ohne das Recht in der führenden Gruppe, `404` für ein unbekanntes oder fremdes Projekt, `409`, solange keine Gruppe des Vereins die Buchhaltung anhat.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/setlists

Listet die mit dem Projekt verknüpften Setlists nach ihrem Tag, mit den Pfaden von Setlist und Mappe.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation` (und `noten`).
- **Antwort `200`:** Liste von [`ReferenceOut`](modelle.md#referenceout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt und bei ausgeschaltetem Notenarchiv, `403` ohne `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/setlists

Verknüpft eine Setlist der Gruppe mit dem Projekt.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation` (und `noten`).
- **Body:** [`ReferenceInput`](modelle.md#referenceinput)
- **Antwort `201`:** [`ReferenceOut`](modelle.md#referenceout)
- **Fehler:** `404` für ein unbekanntes oder fremdes Projekt und bei ausgeschaltetem Notenarchiv, `403` ohne `organisation.schreiben`, `422` für eine Setlist einer anderen Gruppe oder eine unbekannte, `409` mit `already_exists` für eine, die schon verknüpft ist, und mit `limit_reached` bei der Höchstzahl.

### DELETE /api/v1/g/{slug}/organisation/references/{reference_id}

Löst die Verknüpfung mit einer Setlist, die Setlist bleibt.

- **Rolle:** Mitglied mit `organisation.schreiben`. **Modul:** `organisation` (und `noten`).
- **Antwort `204`:** leer
- **Fehler:** `404` für eine unbekannte oder fremde Verknüpfung und bei ausgeschaltetem Notenarchiv, `403` ohne `organisation.schreiben`.

---

## Organisation: Meine Aufgaben

Die Aufgaben, die dem Mitglied des Tokens zugewiesen sind (#444). Für Mitglieder, die nur ihre eigenen Aufgaben abhaken, ohne den Plan zu sehen.

- **Rechte:** Die Routen brauchen `organisation.eigene`, nicht `organisation.lesen`.
- **Modul und Gruppe:** Ist das Modul `organisation` der Gruppe ausgeschaltet, antworten alle Routen mit `404`. Ebenso ohne Mitgliedschaft in der Gruppe, also für einen App-Admin ohne Mitgliedschaft. Ein KI-Assistent am MCP-Server ruft die Routen als das angemeldete Mitglied auf und bekommt dessen eigene Aufgaben.
- **Fremde Aufgaben:** Eine Aufgabe, die einem anderen Mitglied zugewiesen ist, einer anderen Gruppe gehört oder nicht existiert, antwortet mit `404`.
- Nur Status, Notizen und das Abhaken eigener Checklistenpunkte sind möglich, mehr dürfen die Organisatoren (siehe oben).

### GET /api/v1/g/{slug}/organisation/mine

Listet die Aufgaben des Mitglieds: offene und kürzlich erledigte, dazu die zugewiesenen Checklistenpunkte und die Schichten und Zuständigkeiten im Schichtplan (nur lesend, #541).

- **Rolle:** Mitglied mit `organisation.eigene`. **Modul:** `organisation`.
- **Antwort `200`:** [`MyTasksOut`](modelle.md#mytasksout). Mit `ETag`: Ein Abruf mit `If-None-Match` antwortet `304` ohne Inhalt, solange sich nichts geändert hat (#1064).
- **Fehler:** `404` ohne Mitgliedschaft, `403` ohne `organisation.eigene`.

### POST /api/v1/g/{slug}/organisation/mine/{task_id}/status

Setzt den Status einer eigenen Aufgabe.

- **Rolle:** Mitglied mit `organisation.eigene`. **Modul:** `organisation`.
- **Body:** [`MyStatusInput`](modelle.md#mystatusinput): `open`, `in_progress` oder `done`.
- **Antwort `200`:** [`MyTaskOut`](modelle.md#mytaskout)
- **Fehler:** `404` für eine fremde, unbekannte Aufgabe oder ohne Mitgliedschaft, `403` ohne `organisation.eigene`, `422` bei `dropped` (`message` „Diesen Status setzen die Organisatoren.“) oder einem unbekannten Wert, `409` mit `closed` bei einer Aufgabe, die die Organisatoren auf „entfällt“ gesetzt haben, oder einer Aufgabe eines abgeschlossenen oder abgesagten Projekts.

### POST /api/v1/g/{slug}/organisation/mine/{task_id}/notes

Fügt einer eigenen Aufgabe eine Notiz hinzu.

- **Rolle:** Mitglied mit `organisation.eigene`. **Modul:** `organisation`.
- **Body:** [`NoteInput`](modelle.md#noteinput)
- **Antwort `201`:** [`MyTaskOut`](modelle.md#mytaskout)
- **Fehler:** `404` für eine fremde, unbekannte Aufgabe oder ohne Mitgliedschaft, `403` ohne `organisation.eigene`, `422` bei leerer oder zu langer Notiz, `409` mit `closed` bei einer entfallenen Aufgabe oder einer Aufgabe eines abgeschlossenen oder abgesagten Projekts.

### POST /api/v1/g/{slug}/organisation/mine/checklist-items/{checklist_item_id}/check

Hakt einen eigenen Checklistenpunkt ab oder nimmt den Haken zurück (#447). Eigen ist ein Punkt, dessen Zuständiger das Mitglied des Tokens ist.

- **Rolle:** Mitglied mit `organisation.eigene`. **Modul:** `organisation`.
- **Body:** [`CheckInput`](modelle.md#checkinput)
- **Antwort `200`:** [`MyChecklistItemOut`](modelle.md#mychecklistitemout)
- **Fehler:** `404` für einen fremden, unbekannten Punkt oder ohne Mitgliedschaft, `403` ohne `organisation.eigene`, `409` mit `closed` bei einem Punkt eines abgeschlossenen oder abgesagten Projekts („Das Projekt ist abgeschlossen, die Liste ändert sich nicht mehr.“).

### GET /api/v1/g/{slug}/organisation/mine/info-sheet.pdf

Zeichnet den eigenen Infozettel des Mitglieds als PDF (#607), so wie ihn die Organisatoren drucken. Ohne `project_id` kommt jedes Projekt, das nicht vorbei ist und in dem das Mitglied ab heute eine Schicht oder Zuständigkeit hat.

- **Rolle:** Mitglied mit `organisation.eigene`. **Modul:** `organisation`.
- **Query:**

| Parameter | Typ | Bedeutung |
|---|---|---|
| `project_id` | UUID, optional | nur dieses Projekt |
| `format` | `a5` (Standard) oder `a4` | wie beim Druck für alle |
| `duplex` | Bool, Standard `false` | beidseitig |

- **Antwort `200`:** das PDF (`application/pdf`) als Download, `Cache-Control: private, no-store`
- **Fehler:** `404` ohne Mitgliedschaft, bei ausgeschaltetem Modul oder wenn das Mitglied dort kein eigenes Blatt hat, `403` ohne `organisation.eigene`, `422` für ein unbekanntes `format`, `429` über dem Limit `shifts`.

### GET /api/v1/g/{slug}/organisation/print-templates

Listet die Druckvorlagen der Gruppe: je Art von Blatt die Standardtexte, mit denen jedes neue Projekt beginnt. Heute gibt es die Art `info_sheet` (Infozettel).

- **Rolle:** Mitglied mit `organisation.schichten`. **Modul:** `organisation`.
- **Antwort `200`:** Liste von [`PrintTemplateOut`](modelle.md#printtemplateout), je Art ein Eintrag
- **Fehler:** `403` ohne `organisation.schichten`.

### PUT /api/v1/g/{slug}/organisation/print-templates/{print_kind}

Speichert die Standardtexte einer Art von Blatt für die Gruppe. Der Body ersetzt alles: weggelassene Schlüssel werden leer gespeichert (der Text entfällt), unbekannte Schlüssel ignoriert. Projekte mit eigenen Texten bleiben unverändert. Danach ist `own` `true`.

- **Rolle:** Mitglied mit `organisation.schichten`. **Modul:** `organisation`.
- **Body:** [`PrintTemplateIn`](modelle.md#printtemplatein)
- **Antwort `200`:** [`PrintTemplateOut`](modelle.md#printtemplateout) wie gespeichert
- **Fehler:** `404` für eine unbekannte Art, `403` ohne `organisation.schichten`, `422` für einen zu langen Text (Grenze `max_length`). `errors` nennt den Text (`texts.intro`).

### DELETE /api/v1/g/{slug}/organisation/print-templates/{print_kind}

Stellt die eingebauten Texte einer Art von Blatt wieder her. Hat die Gruppe keine eigenen gespeichert, ändert sich nichts, die Antwort ist dieselbe.

- **Rolle:** Mitglied mit `organisation.schichten`. **Modul:** `organisation`.
- **Antwort `200`:** [`PrintTemplateOut`](modelle.md#printtemplateout) mit den eingebauten Texten (`own` ist `false`)
- **Fehler:** `404` für eine unbekannte Art, `403` ohne `organisation.schichten`.

---

## Organisation: Kassen

Kassen einer Veranstaltung (#698): Wechselgeld, Abschöpfungen und Endstand zählen, Ausgaben mit Beleg erfassen, Einnahmen aufteilen und zu zweit abschließen. Gerechnet wird so: Einnahmen = Abschöpfungen + Endstand − Wechselgeld + Ausgaben.

- **Einrichten, alle sehen und wieder öffnen:** `organisation.kasse` (Standardrollen Organisation und Vorstand).
- **Zählen, Ausgaben eintragen, aufteilen und bestätigen:** zusätzlich jedes Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat, aber nur an dieser Kasse. Das geht auch ohne `organisation.lesen`.
- **`404`** für alle anderen, für Kassen einer anderen Gruppe und bei ausgeschaltetem Modul: Dass es eine Kasse gibt, erfährt nur, wer mit ihr zu tun hat.
- **Antwort:** Jede Änderung liefert die ganze Kasse. `version` zählt ihre Änderungen. Wer eine ältere `version` mitschickt, bekommt `409` und lädt neu.
- **Beträge** sind Text mit zwei Nachkommastellen in Euro.

### GET /api/v1/g/{slug}/organisation/cash-registers

Listet die offenen Kassen laufender Projekte, für die der Aufrufende zuständig ist oder die er gezählt hat, für „Meine Aufgaben“.

- **Rolle:** Mitglied mit `organisation.eigene`. **Modul:** `organisation`.
- **Antwort `200`:** Liste von [`CashRegisterOut`](modelle.md#cashregisterout)
- **Fehler:** `403` ohne `organisation.eigene`, `404` bei ausgeschaltetem Modul.

### GET /api/v1/g/{slug}/organisation/cash-choices

Nennt Sachkonten, Geldkonten, steuerliche Bereiche und Steuerschlüssel, die eine Kasse für ihre Einnahmen vorschlagen kann. Führt der Verein keine Buchhaltung, ist `keeps_books` `false` und die Listen sind leer, die Kasse funktioniert trotzdem.

- **Rolle:** Mitglied mit `organisation.kasse`. **Modul:** `organisation`.
- **Antwort `200`:** [`CashChoicesOut`](modelle.md#cashchoicesout)
- **Fehler:** `403` ohne `organisation.kasse`, `404` bei ausgeschaltetem Modul.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/cash-registers

Listet die Kassen eines Projekts. Mit `organisation.kasse` alle, sonst nur die eigenen.

- **Rolle:** Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat. **Modul:** `organisation`.
- **Antwort `200`:** Liste von [`CashRegisterOut`](modelle.md#cashregisterout)
- **Fehler:** `404` für ein Projekt einer anderen Gruppe und für Mitglieder, die an keiner Kasse des Projekts arbeiten.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/cash-registers

Legt eine Kasse an, höchstens 50 je Projekt. Ohne `lines` bekommt sie eine Einnahmen-Zeile mit ihrem Namen.

- **Rolle:** Mitglied mit `organisation.kasse`. **Modul:** `organisation`.
- **Body:** [`CashRegisterInput`](modelle.md#cashregisterinput)
- **Antwort `201`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Fehler:** `403` ohne `organisation.kasse`, `404` für ein fremdes Projekt, `422` bei einem leeren Namen, einem fremden Bereich, Mitglied, Sach- oder Geldkonto oder einem Steuerschlüssel, den es für Einnahmen nicht gibt. `errors` nennt das Feld, in einer Zeile oder bei einer Person mit der Stelle in der Liste (`lines.1.tax_key`, `people.0.membership_id`).

### GET /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}

Liest eine Kasse mit Zählungen, Ausgaben, Bestätigungen und Ergebnis.

- **Rolle:** Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat. **Modul:** `organisation`.
- **Antwort `200`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Fehler:** `404` siehe oben.

### PUT /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}

Schreibt Namen, Zuständige und Einnahmen-Zeilen neu. Der Body ist die ganze Kasse: Eine Zeile ohne `id` ist neu, eine weggelassene wird gelöscht. Bestätigungen verfallen.

- **Rolle:** Mitglied mit `organisation.kasse`. **Modul:** `organisation`.
- **Body:** [`CashRegisterUpdate`](modelle.md#cashregisterupdate)
- **Antwort `200`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Fehler:** `403` ohne `organisation.kasse`, `404` und `409` siehe oben, `409` mit `closed` bei einer abgeschlossenen Kasse, `422` wie beim Anlegen.

### DELETE /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}

Löscht eine offene Kasse mit Zählungen, Ausgaben und Belegen. Eine abgeschlossene muss vorher wieder geöffnet werden.

- **Rolle:** Mitglied mit `organisation.kasse`. **Modul:** `organisation`.
- **Query:** `version` (Zahl, nein): Stand, den der Aufrufende gesehen hat; ein älterer antwortet mit `409`.
- **Antwort `204`:** leer
- **Fehler:** `403` ohne `organisation.kasse`, `404` siehe oben, `409` mit `closed` bei einer abgeschlossenen Kasse.

### POST /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/counts

Trägt eine Zählung ein: Wechselgeld (`float`) und Endstand (`final`) gibt es einmal, Abschöpfungen (`skim`) beliebig oft bis 50 Zählungen. Tutti summiert `pieces` selbst. Nur beim Wechselgeld reicht `amount` ohne Stückzahlen, sonst nur `0`, wenn nichts mehr in der Kasse ist.

- **Rolle:** Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat. **Modul:** `organisation`.
- **Body:** [`CashCountInput`](modelle.md#cashcountinput)
- **Antwort `201`:** [`CashRegisterOut`](modelle.md#cashregisterout), `200` mit der Kasse, wenn es eine Zählung mit dieser `client_id` in ihr schon gibt; dann ändert sich nichts
- **Fehler:** `404` siehe oben, `409` mit Fehlercode `client_id_taken`, wenn schon jemand anderes mit dieser `client_id` in dieser Kasse gezählt hat, `409` mit `closed` bei einer abgeschlossenen Kasse, mit `already_exists` bei einem zweiten Anfang oder Ende, `422` bei einem Stück, das es nicht gibt, einer Summe, die nicht passt, ohne Zählende oder bei einem Zeitpunkt in der Zukunft. `errors` nennt bei einem Stück den Wert (`pieces.2000`).

### PUT /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/counts/{cash_count_id}

Korrigiert eine Zählung, der Body ist die ganze Zählung. Bestätigungen verfallen.

- **Rolle:** Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat. **Modul:** `organisation`.
- **Body:** [`CashCountUpdate`](modelle.md#cashcountupdate)
- **Antwort `200`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Fehler:** `404` und `409` siehe oben, `422` wie beim Eintragen.

### DELETE /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/counts/{cash_count_id}

Löscht eine Zählung.

- **Rolle:** Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat. **Modul:** `organisation`.
- **Query:** `version` (Zahl, nein): Stand, den der Aufrufende gesehen hat; ein älterer antwortet mit `409`.
- **Antwort `200`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Fehler:** `404` siehe oben, `409` mit `closed` bei einer abgeschlossenen Kasse.

### POST /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/expenses

Trägt etwas ein, das bar aus der Kasse bezahlt wurde, höchstens 38 je Kasse, damit sie mit den Einnahmen in eine Buchung passen. Der Beleg folgt mit `PUT …/receipt`.

- **Rolle:** Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat. **Modul:** `organisation`.
- **Body:** [`CashExpenseInput`](modelle.md#cashexpenseinput)
- **Antwort `201`:** [`CashRegisterOut`](modelle.md#cashregisterout), `200` mit der Kasse, wenn es eine Ausgabe mit dieser `client_id` in ihr schon gibt; dann ändert sich nichts
- **Fehler:** `404` siehe oben, `409` mit Fehlercode `client_id_taken`, wenn schon jemand anderes mit dieser `client_id` in dieser Kasse eine Ausgabe eingetragen hat, `409` mit `closed` bei einer abgeschlossenen Kasse, `422` bei leerem Text oder einem Betrag von 0.

### PUT /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}

Korrigiert eine Ausgabe, ihr Beleg bleibt.

- **Rolle:** Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat. **Modul:** `organisation`.
- **Body:** [`CashExpenseUpdate`](modelle.md#cashexpenseupdate)
- **Antwort `200`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Fehler:** `404` und `409` siehe oben, `422` wie beim Eintragen.

### DELETE /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}

Löscht eine Ausgabe mit ihrem Beleg.

- **Rolle:** Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat. **Modul:** `organisation`.
- **Query:** `version` (Zahl, nein): Stand, den der Aufrufende gesehen hat; ein älterer antwortet mit `409`.
- **Antwort `200`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Fehler:** `404` siehe oben, `409` mit `closed` bei einer abgeschlossenen Kasse.

### PUT /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}/receipt

Speichert den Beleg einer Ausgabe als Foto oder PDF, ein vorhandener wird ersetzt. Fotos werden aufgerichtet und ohne Metadaten gespeichert.

- **Rolle:** Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat. **Modul:** `organisation`.
- **Body:** `multipart/form-data` mit `file` (Pflicht, höchstens `MAX_UPLOAD_MB` des Servers)
- **Antwort `200`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Fehler:** `404` siehe oben, `409` mit Fehlercode `quota_exceeded`, `409` mit `closed` bei einer abgeschlossenen Kasse, `422` bei einer Datei, die weder Bild noch PDF ist, `429` beim Limit „upload“.

### DELETE /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}/receipt

Löscht den Beleg einer Ausgabe.

- **Rolle:** Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat. **Modul:** `organisation`.
- **Antwort `200`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Fehler:** `404` siehe oben, `409` mit `closed` bei einer abgeschlossenen Kasse.

### GET /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/files/{cash_file_id}

Liefert einen Beleg oder die gespeicherte Abrechnung der Kasse.

- **Rolle:** Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat. **Modul:** `organisation`.
- **Antwort `200`:** die Datei
- **Fehler:** `404` siehe oben und für eine Datei, die nicht zur Kasse gehört.

### GET /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/sheet

Liefert die Kassenabrechnung als PDF. Nach dem Abschluss ist es die gespeicherte Fassung mit den Belegen dahinter, vorher der bisherige Stand. Vor der ersten Zählung ist es ein Zählblatt zum Ausfüllen von Hand.

- **Rolle:** Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat. **Modul:** `organisation`.
- **Antwort `200`:** PDF
- **Fehler:** `404` siehe oben.

### POST /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/split

Teilt die Einnahmen auf die Zeilen auf. Nur nötig, wenn die Kasse mehrere Zeilen hat, und erst nach dem Endstand. Die Anteile müssen zusammen `income` ergeben.

- **Rolle:** Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat. **Modul:** `organisation`.
- **Body:** [`CashSplitInput`](modelle.md#cashsplitinput)
- **Antwort `200`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Fehler:** `404` und `409` siehe oben, `422` ohne Endstand, wenn die Anteile nicht aufgehen, oder bei einer Zeile, die nicht zur Kasse gehört. Gehen die Anteile nicht auf, nennt `errors` `shares`, bei einem falschen Betrag die Stelle in der Liste (`shares.1.amount`).

### POST /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/confirm

Bestätigt die Zahlen, die der Aufrufende gesehen hat. Die zweite Bestätigung schließt die Kasse ab, wenn mindestens eine der beiden Personen weder gezählt noch eine Zählung eingetragen oder geändert hat (#1126, das Wechselgeld zu Beginn zählt nicht). Dabei entsteht die Abrechnung als PDF, und führt der Verein eine Buchhaltung, ein Vorschlag mit dem Projekt als Kostenstelle.

- **Rolle:** Mitglied mit `organisation.kasse`, sonst Mitglied mit `organisation.eigene`, das für die Kasse zuständig ist oder sie gezählt hat. **Modul:** `organisation`.
- **Body:** [`CashConfirmInput`](modelle.md#cashconfirminput)
- **Antwort `200`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Fehler:** `403` über den MCP-Server: Bestätigen kann nur ein Mensch in Tutti. `404` und `409` siehe oben, `409` mit `conflict`, wenn noch etwas fehlt (`missing`), mit `already_done`, wenn der Aufrufende schon bestätigt hat, `422`, wenn er kein Mitglied der Gruppe ist.

### POST /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/reopen

Öffnet eine abgeschlossene Kasse zum Korrigieren. Die Bestätigungen und das gespeicherte PDF fallen weg, der Grund steht im Verlauf. Ein schon gebuchter Vorschlag bekommt den Stand `changed`.

- **Rolle:** Mitglied mit `organisation.kasse`. **Modul:** `organisation`.
- **Body:** [`CashReopenInput`](modelle.md#cashreopeninput)
- **Antwort `200`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Fehler:** `403` ohne `organisation.kasse` und immer für einen Aufruf über den MCP-Server (KI-Assistent, #1078), `404` siehe oben, `422` bei einer offenen Kasse oder ohne Grund.

### GET /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/events

Liefert den Verlauf der Kasse (Protokollart `organisation.cash_register`), neueste Einträge zuerst. Dieselben Regeln und Modelle wie bei `GET /api/v1/g/{slug}/scores/{score_set_id}/events`.

- **Rolle:** Mitglied mit `organisation.kasse` und `organisation.lesen`. **Modul:** `organisation`.
- **Query:** `event` (Text, höchstens 32 Zeichen).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`EventPageOut`](modelle.md#eventpageout)
- **Fehler:** `404` für Mitglieder ohne diese Rechte und siehe oben.

### POST /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/events

Fügt dem Verlauf der Kasse eine Korrektur hinzu (`event` = `correction`).

- **Rolle:** Mitglied mit `organisation.kasse` und `organisation.lesen`. **Modul:** `organisation`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Antwort `201`:** [`EventOut`](modelle.md#eventout)
- **Fehler:** `404` wie oben, `422` bei einer leeren Notiz oder mehr als 2000 Zeichen.

---

## Organisation: Getränke nach Verbrauch

Getränke einer Veranstaltung (#1005): was geliefert wurde, was übrig blieb und was die Kassen hätten einnehmen müssen. Gerechnet wird so: Verbrauch = (geliefert − voll zurück) × Portionen − Rest. Verkauft = Verbrauch − Freigetränke − Bruch. Soll = verkauft × Verkaufspreis.

- **Recht:** überall `organisation.kasse` (Standardrollen Organisation und Vorstand), es geht um Geld des Vereins. Das Modul Buchhaltung ist nicht nötig.
- **`404`** für ein Projekt, einen Artikel oder eine Lieferung einer anderen Gruppe und bei ausgeschaltetem Modul, `403` ohne das Recht.
- **Antwort:** Jede Änderung liefert die ganze Abrechnung. `version` zählt die Änderungen eines Artikels oder einer Lieferung. Wer eine ältere mitschickt, bekommt `409` und lädt neu.
- **Vergleich:** Ein Artikel gehört auf Wunsch zu einer Kasse, zu einer ihrer Einnahmenzeilen oder zu einem Bereich des Schichtplans. Das Ist kommt aus den gezählten Kassen, von Hand gibt es keins einzutragen.
- **Mengen:** `delivered` und `returned` zählen ganze Gebinde, `leftover`, `free` und `broken` Portionen. Beträge sind Text mit zwei Nachkommastellen in Euro.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/drinks

Liefert Artikel, Lieferungen, Verbrauch, Soll-Einnahmen und den Vergleich mit den Kassen. Ohne Artikel sind die Listen leer.

- **Rolle:** Mitglied mit `organisation.kasse`. **Modul:** `organisation`.
- **Antwort `200`:** [`DrinksOut`](modelle.md#drinksout)
- **Fehler:** `404` siehe oben.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/drinks/sheet

Liefert die Getränkeabrechnung als PDF im Design der Gruppe.

- **Rolle:** Mitglied mit `organisation.kasse`. **Modul:** `organisation`.
- **Antwort `200`:** PDF
- **Fehler:** `404` siehe oben, `429` beim Limit „shifts“.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/drinks/articles

Legt einen Artikel an, er steht am Ende der Liste.

- **Rolle:** Mitglied mit `organisation.kasse`. **Modul:** `organisation`.
- **Body:** [`DrinkArticleInput`](modelle.md#drinkarticleinput)
- **Antwort `201`:** [`DrinksOut`](modelle.md#drinksout)
- **Fehler:** `404` siehe oben, `409` mit `already_exists` bei einem Namen, den es im Projekt schon gibt, und mit `limit_reached` bei mehr als 100 Artikeln, `422` bei einer Kasse, Zeile oder einem Bereich eines anderen Projekts.

### PUT /api/v1/g/{slug}/organisation/drink-articles/{drink_article_id}

Ändert Name, Gebinde, Preise und Zuordnung eines Artikels, seine Mengen bleiben.

- **Rolle:** Mitglied mit `organisation.kasse`. **Modul:** `organisation`.
- **Body:** [`DrinkArticleUpdate`](modelle.md#drinkarticleupdate)
- **Antwort `200`:** [`DrinksOut`](modelle.md#drinksout)
- **Fehler:** `404` siehe oben, `409`, wenn sich der Artikel seit `version` geändert hat, `422` wie beim Anlegen.

### DELETE /api/v1/g/{slug}/organisation/drink-articles/{drink_article_id}

Löscht einen Artikel mit allen Mengen, auch aus den Lieferungen. Eine Lieferung, die nichts anderes gebracht hat, fällt weg.

- **Rolle:** Mitglied mit `organisation.kasse`. **Modul:** `organisation`.
- **Query:** `version` (Zahl): Stand, den der Aufrufende gesehen hat; ohne ihn gilt der aktuelle
- **Antwort `200`:** [`DrinksOut`](modelle.md#drinksout)
- **Fehler:** `404` siehe oben, `409`, wenn er sich seit `version` geändert hat.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/drinks/sources

Listet andere Projekte der Gruppe, die Artikel haben, die neuesten zuerst.

**Brechende Änderung (#1275):** Die Liste kommt seitenweise und enthält alle Projekte, bisher höchstens 50.

- **Rolle:** Mitglied mit `organisation.kasse`. **Modul:** `organisation`.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`DrinkSourcePage`](modelle.md#drinksourcepage)
- **Fehler:** `404` siehe oben.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/drinks/copy

Übernimmt Artikel mit Gebinde und Preisen aus einem anderen Projekt, ohne Mengen und Kassen. Artikel, deren Namen es hier schon gibt, bleiben unverändert.

- **Rolle:** Mitglied mit `organisation.kasse`. **Modul:** `organisation`.
- **Body:** [`DrinksCopyInput`](modelle.md#drinkscopyinput)
- **Antwort `201`:** [`DrinksCopiedOut`](modelle.md#drinkscopiedout)
- **Fehler:** `404` siehe oben, auch für das andere Projekt, `409` mit `limit_reached`, wenn es zu viele Artikel würden.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/drinks/deliveries

Trägt eine Lieferung ein.

- **Rolle:** Mitglied mit `organisation.kasse`. **Modul:** `organisation`.
- **Body:** [`DrinkDeliveryInput`](modelle.md#drinkdeliveryinput)
- **Antwort `201`:** [`DrinksOut`](modelle.md#drinksout)
- **Fehler:** `404` siehe oben, auch für einen Artikel, den das Projekt nicht hat, `422` ohne eine Anzahl über 0. `errors` nennt dann `items`, bei einer falschen Anzahl die Stelle in der Liste (`items.1.quantity`).

### PUT /api/v1/g/{slug}/organisation/drink-deliveries/{drink_delivery_id}

Korrigiert eine Lieferung. Der Body beschreibt sie ganz: Was fehlt, war nicht dabei.

- **Rolle:** Mitglied mit `organisation.kasse`. **Modul:** `organisation`.
- **Body:** [`DrinkDeliveryUpdate`](modelle.md#drinkdeliveryupdate)
- **Antwort `200`:** [`DrinksOut`](modelle.md#drinksout)
- **Fehler:** `404` siehe oben, `409`, wenn sie sich seit `version` geändert hat, `422` wie beim Eintragen.

### DELETE /api/v1/g/{slug}/organisation/drink-deliveries/{drink_delivery_id}

Löscht eine Lieferung.

- **Rolle:** Mitglied mit `organisation.kasse`. **Modul:** `organisation`.
- **Query:** `version` (Zahl): Stand, den der Aufrufende gesehen hat; ohne ihn gilt der aktuelle
- **Antwort `200`:** [`DrinksOut`](modelle.md#drinksout)
- **Fehler:** `404` siehe oben, `409`, wenn sie sich seit `version` geändert hat.

### PUT /api/v1/g/{slug}/organisation/projects/{project_id}/drinks/rest

Trägt ein, was voll zurückging, übrig blieb, verschenkt wurde oder kaputtging. Artikel, die nicht genannt sind, behalten ihre Zahlen.

- **Rolle:** Mitglied mit `organisation.kasse`. **Modul:** `organisation`.
- **Body:** [`DrinksRestInput`](modelle.md#drinksrestinput)
- **Antwort `200`:** [`DrinksOut`](modelle.md#drinksout)
- **Fehler:** `404` siehe oben, auch für einen Artikel, den das Projekt nicht hat, `409`, wenn sich einer seit seiner `version` geändert hat. Dann ist nichts gespeichert. `422` bei einer Anzahl, die nicht passt, `errors` nennt die Stelle in der Liste (`articles.1.broken`).

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/drinks/events

Liefert den Verlauf der Getränke (Protokollart `organisation.drinks`), neueste Einträge zuerst. Dieselben Regeln und Modelle wie bei `GET /api/v1/g/{slug}/scores/{score_set_id}/events`.

- **Rolle:** Mitglied mit `organisation.kasse` und `organisation.lesen`. **Modul:** `organisation`.
- **Query:** `event` (Text, höchstens 32 Zeichen).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`EventPageOut`](modelle.md#eventpageout)
- **Fehler:** `404` für Mitglieder ohne diese Rechte und siehe oben.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/drinks/events

Fügt dem Verlauf der Getränke eine Korrektur hinzu (`event` = `correction`).

- **Rolle:** Mitglied mit `organisation.kasse` und `organisation.lesen`. **Modul:** `organisation`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Antwort `201`:** [`EventOut`](modelle.md#eventout)
- **Fehler:** `404` wie oben, `422` bei einer leeren Notiz oder mehr als 2000 Zeichen.

---

## Organisation: Feedback zur Veranstaltung

Feedback, das Beteiligte während einer Veranstaltung notieren (#620): was lief gut oder schlecht, was soll beim nächsten Mal anders sein. Die Einträge lassen sich später auswerten und als Änderung in eine Vorlage übernehmen. Ein Eintrag hat immer einen Autor, anonym geht nicht.

- **Erfassen:** Mitglied mit `organisation.lesen` oder mit `organisation.eigene`, wenn es im Projekt eingeteilt ist (Projektleitung, zuständig für eine Aufgabe, ein Arbeitspaket oder einen Checklistenpunkt, in einer Schicht). Wer nicht auswertet, sieht, ändert und löscht nur die eigenen Einträge.
- **Auswerten** (Status ändern, zusammenführen, Änderung der Vorlage vorbereiten): `organisation.feedback` oder Projektleitung. Wer auswertet, sieht alle Einträge des Projekts. Das Bestätigen einer Änderung der Vorlage braucht zusätzlich `organisation.vorlagen`.
- **`404`** für ein Projekt oder einen Eintrag einer anderen Gruppe, für ein Projekt, in dem der Aufrufende kein Feedback erfassen darf, für den Eintrag eines anderen Mitglieds ohne Recht zum Auswerten, für einen Eintrag eines anderen als des Projekts im Pfad, bei ausgeschaltetem Modul und für Nicht-Mitglieder. `403` ohne `organisation.lesen` und `organisation.eigene`. Die Routen sind auch offline erfassbar, siehe [Feedback erfassen, auch ohne Netz](ablaeufe.md#feedback-erfassen-auch-ohne-netz).

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/feedback

Listet die Einträge eines Projekts. Wer auswertet, bekommt alle, sonst nur die eigenen. Einträge, die in einen anderen zusammengeführt wurden, stehen nicht einzeln da, sondern in `merged` des Eintrags, in den sie aufgingen.

**Brechende Änderung (#1275):** `author` heißt `author_id`.

- **Rolle:** siehe oben. **Modul:** `organisation`.
- **Query** (alle optional): `category` ([`FeedbackCategory`](modelle.md#feedbackcategory) oder `none` für Einträge ohne Kategorie), `author_id` (UUID des Kontos), `status` ([`FeedbackStatus`](modelle.md#feedbackstatus)), `q` (Wörter im Text, höchstens 200 Zeichen, Groß- und Kleinschreibung egal), `sort` (`newest` (Standard), `oldest`, `category`, `status`, `importance`).
- **Antwort `200`:** Liste von [`FeedbackOut`](modelle.md#feedbackout)
- **Fehler:** `404` und `403` siehe oben, `422` bei einem unbekannten Wert in `category`, `status` oder `sort`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/feedback

Notiert einen Eintrag, der Autor ist der Aufrufende. Mit `client_id` ist der Aufruf idempotent, damit die App einen offline erfassten Eintrag gefahrlos erneut senden kann.

- **Rolle:** siehe oben. **Modul:** `organisation`.
- **Body:** [`FeedbackInput`](modelle.md#feedbackinput). Nur `text` ist Pflicht.
- **Antwort `201`:** [`FeedbackOut`](modelle.md#feedbackout), der neue Eintrag. **`200`** mit dem zuerst angelegten Eintrag, wenn dieselbe `client_id` schon einen Eintrag desselben Projekts und Autors benennt.
- **Fehler:** `409` mit Fehlercode `client_id_taken`, wenn die `client_id` einen Eintrag eines anderen Projekts oder Autors benennt. `422` bei leerem oder zu langem Text oder einem Arbeitspaket, einer Aufgabe oder Schicht eines anderen Projekts. `404` und `403` siehe oben.
- **`noted_at`:** Der Zeitpunkt, an dem die App den Eintrag erfasst hat. Ein Zeitpunkt in der Zukunft gilt als jetzt. Ohne `noted_at` gilt der Zeitpunkt des Aufrufs.

### GET /api/v1/g/{slug}/organisation/feedback/{feedback_id}

Liest einen Eintrag mit den in ihn zusammengeführten Einträgen und seinen Fotos.

- **Rolle:** siehe oben. **Modul:** `organisation`.
- **Antwort `200`:** [`FeedbackOut`](modelle.md#feedbackout)
- **Fehler:** `404` und `403` siehe oben.

### PATCH /api/v1/g/{slug}/organisation/feedback/{feedback_id}

Ändert einen Eintrag, nur die gesendeten Felder. Autor und Zeitpunkt bleiben. Wer nicht auswertet, ändert nur die eigenen Einträge (Text, Kategorie, Wichtigkeit, Verknüpfungen). `null` entfernt Kategorie, Wichtigkeit und Verknüpfungen.

- **Rolle:** siehe oben. **Modul:** `organisation`.
- **Body:** [`FeedbackPatch`](modelle.md#feedbackpatch)
- **Antwort `200`:** [`FeedbackOut`](modelle.md#feedbackout)
- **Fehler:** `403` für einen geänderten `status` ohne `organisation.feedback` und ohne Projektleitung (derselbe Status wie schon gesetzt wird angenommen). `422` bei einem gesendeten `null` für `text` oder `status` („Das Feld … braucht einen Wert.“) und bei Werten, die eine Regel verletzen. Verknüpfungen zu fremden Aufgaben, Arbeitspaketen und Schichten gehen mit nur `organisation.eigene` nicht (bereits gesetzte bleiben). `404` siehe oben.

### DELETE /api/v1/g/{slug}/organisation/feedback/{feedback_id}

Löscht einen Eintrag mit seinen Fotos (samt Dateien, der Speicher des Kontos wird wieder frei). Einträge, die in ihn zusammengeführt waren, stehen wieder einzeln in der Liste.

- **Rolle:** siehe oben (eigener Eintrag, oder wer auswertet). **Modul:** `organisation`.
- **Antwort `204`:** leer
- **Fehler:** `404` und `403` siehe oben.

### POST /api/v1/g/{slug}/organisation/feedback/{feedback_id}/photo

Hängt ein Foto an einen Eintrag. Es wird als Foto des Projekts gespeichert und trägt `feedback_id`, ist aber so privat wie der Eintrag: Die Dokumentrouten (Liste, Datei, Vorschau) und der Abgleich zeigen es nur Verfasser und Auswertenden, für alle anderen antworten sie mit `404` bzw. lassen es weg. Es wird aufgerichtet und ohne Metadaten (EXIF, GPS) neu geschrieben, HEIC wird zu JPEG.

- **Rolle:** siehe oben. **Modul:** `organisation`.
- **Body:** `multipart/form-data` mit `file` (Pflicht, ein Bild, höchstens `MAX_UPLOAD_MB` des Servers)
- **Antwort `201`:** [`DocumentOut`](modelle.md#documentout)
- **Fehler:** `409` mit Fehlercode `quota_exceeded` (Speicher des Kontos voll, siehe [README, Fehler](README.md#fehler)) und mit `limit_reached`, wenn das Projekt schon die Höchstzahl an Dokumenten hat. `422` bei einer Datei, die kein Bild ist. `429` beim Limit „upload“. `404` und `403` siehe oben, `404` auch, wenn das Projekt inzwischen gelöscht wurde.

### GET /api/v1/g/{slug}/organisation/feedback/{feedback_id}/photos/{photo_id}/file

Sendet die Datei eines Fotos zu einem Eintrag und antwortet auf `Range` mit `206`. Das ist der Weg für alle, die den Eintrag sehen dürfen, auch für den Verfasser ohne `organisation.lesen` (nur mit `organisation.eigene`); `file_path` und `preview_path` in `photos` zeigen hierher.

- **Rolle:** siehe oben (eigener Eintrag, oder wer auswertet). **Modul:** `organisation`.
- **Antwort `200`** (`206` mit `Range`): die Datei mit ihrem Namen
- **Fehler:** `404` für ein Dokument, das kein Foto dieses Eintrags ist, und für einen Eintrag, den der Aufrufende nicht sehen darf. `404` und `403` siehe oben.

### GET /api/v1/g/{slug}/organisation/feedback/{feedback_id}/photos/{photo_id}/preview

Sendet das JPEG-Vorschaubild eines Fotos zu einem Eintrag, Rechte wie bei der Datei.

- **Rolle:** siehe oben. **Modul:** `organisation`.
- **Antwort `200`:** `image/jpeg`
- **Fehler:** `404` ohne Vorschau und wie bei der Datei.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/feedback/merge

Führt Einträge, die dasselbe sagen, zu einem zusammen. Autoren und Texte bleiben am Ziel erhalten.

- **Rolle:** Mitglied mit `organisation.feedback` oder Projektleitung. **Modul:** `organisation`.
- **Body:** [`FeedbackMergeInput`](modelle.md#feedbackmergeinput)
- **Antwort `200`:** [`FeedbackOut`](modelle.md#feedbackout), das Ziel mit den zusammengeführten Einträgen in `merged`
- **Fehler:** `403` ohne das Recht zum Auswerten. `404` für einen Eintrag einer anderen Gruppe oder eines anderen Projekts. `409` mit `already_done`, wenn das Ziel selbst schon in einen anderen aufging. `422`, wenn nichts zum Zusammenführen bleibt.

### POST /api/v1/g/{slug}/organisation/feedback/{feedback_id}/apply-to-template

Macht aus einem Eintrag mit Status `adopt` eine Änderung einer Vorlage: eine neue Aufgabe, einen neuen Checklistenpunkt oder eine verschobene Aufgabe. Mit `confirm: false` (Standard) schreibt die Route nichts und antwortet nur, was sich ändern würde, damit die App es vorher zeigen kann. Mit `confirm: true` wird die Änderung geschrieben, der Eintrag der Vorlage nennt das Projekt als `origin`, und der Eintrag wird `done` mit der Zusammenfassung der Änderung.

- **Rolle:** Mitglied mit `organisation.feedback` oder Projektleitung (Vorschau), mit `confirm: true` zusätzlich `organisation.vorlagen`. **Modul:** `organisation`.
- **Body:** [`ApplyToTemplateInput`](modelle.md#applytotemplateinput). Arbeitspaket, Checkliste und Aufgabe der Vorlage (`package_id`, `checklist_id`, `task_id`) nennen die Kurzschlüssel aus dem Dokument von `GET …/templates/{template_id}` (`p1`, `c1`, `t1`). Ids der Zeilen nimmt die Route nicht.
- **Antwort `200`:** [`TemplateChangeOut`](modelle.md#templatechangeout) mit `applied` = `false` (Vorschau) bzw. `true`
- **Fehler:** `403` ohne das Recht zum Auswerten, und für `confirm: true` ohne `organisation.vorlagen`. `404` siehe oben. `422`, wenn der Eintrag nicht `adopt` ist, in einen anderen aufging, ein Schlüssel nicht zur Vorlage gehört (die Meldung nennt das Feld), keine Vorlage passt (ohne `template_id` gilt die Vorlage, aus der das Projekt entstand) oder die Änderung eine Regel der Vorlagen verletzt.

### POST /api/v1/g/{slug}/organisation/feedback/{feedback_id}/unmerge

Nimmt einen zusammengeführten Eintrag wieder aus seinem Ziel: Er steht danach einzeln in der Liste, Autor und Text unverändert. War er nicht zusammengeführt, ändert sich nichts, die Antwort ist dieselbe (idempotent).

- **Rolle:** Mitglied mit `organisation.feedback` oder Projektleitung. **Modul:** `organisation`.
- **Antwort `200`:** [`FeedbackOut`](modelle.md#feedbackout), der Eintrag selbst
- **Fehler:** `403` ohne das Recht zum Auswerten. `404` für einen Eintrag einer anderen Gruppe, bei ausgeschaltetem Modul und für Nicht-Mitglieder.

## Organisation: Offline-Abgleich

### GET /api/v1/g/{slug}/organisation/sync

Was sich in der Planung der Gruppe seit dem letzten Abgleich geändert hat (#451): neue und geänderte Projekte, Arbeitspakete, Aufgaben, Meilensteine, Checklisten mit ihren Punkten, Notizen und Dokumente, der Schichtplan (Tage, Bereiche, Schichten, Plätze und Verantwortliche), die eigenen Feedback-Einträge (#620), die Kassen mit Zählungen, Ausgaben und Bestätigungen (#706), dazu Einträge, die gelöscht wurden. Die Grundlage der Offline-Planung der App für den Festtag, siehe [Planung offline abgleichen](ablaeufe.md#planung-offline-abgleichen). Der Schichtplan kommt nur mit Namen (Entscheidung vom 06.12.2026): Telefon, E-Mail und Notizen aus der Helferkartei stehen nie in der Antwort. **Feedback:** `feedback` enthält nur die Einträge, die das Konto selbst notiert hat, nie die anderer Mitglieder (auch nicht für Auswertende); ihre Fotos stehen in `documents` mit `feedback_id`, zusammengeführte Einträge nennen ihr Ziel in `merged_into_id`. **Kassen:** `cash_registers` enthält nur Kassen, die das Mitglied auch in der Liste der Kassen sieht (alle mit `organisation.kasse`, sonst die, für die es zuständig ist oder die es gezählt hat). Eine Kasse, die es nicht mehr sehen darf, steht nach ihrer nächsten Änderung in `deleted`. `project_name`, `area_name` und die Namen der Personen haben den Stand der letzten Änderung der Kasse; Projekt und Bereich nimmt die App deshalb über `project_id` und `area_id` aus ihren eigenen Zeilen. Wer nur `organisation.eigene` hat, ruft diese Route nicht auf (`403`) und liest seine Kassen über `GET …/cash-registers`. Helferkartei, Kontakte und Mitbringliste gehören nicht dazu, sie enthalten Daten von Personen ohne Konto und bleiben online. Nur Lesen, Schreiben bleibt online mit den Routen oben.

- **Rolle:** Mitglied mit `organisation.lesen`. **Modul:** `organisation`. Ist das Modul in der Gruppe ausgeschaltet, antwortet der Server mit `404`.
- **Query:** `since` = Cursor aus der vorigen Antwort (weggelassen oder leer: vollständiger Abgleich), `limit` = Einträge je Seite, 1 bis 1000, Standard 200 (Objekte aller Arten und Löschungen zusammen).
- **Antwort `200`:** [`OrganisationSyncOut`](modelle.md#organisationsyncout). Die Objekte kommen als einfache Zeilen ohne die Zahlen, die die Seiten berechnen (Fortschritt, nächster Meilenstein, Zustand eines Meilensteins, überfällige Aufgaben, Konflikte im Zeitplan); die App rechnet sie aus den Zeilen, die sie hält. Aufgaben und Meilensteine tragen in `depends_on`, worauf sie warten. Punkte einer Checkliste stehen in `checklist_items`, Dokumente in `documents` wie bei `GET …/projects/{project_id}/documents`, die Dateien lädt die App über `file_path`. Der Schichtplan steht in `shift_days`, `shift_areas`, `shifts`, `shift_assignments` und `shift_roles`; Schichten tragen ihre `version` wie bei `PATCH …/shifts/{shift_id}`, damit die App Änderungen nach dem Festtag mit Konfliktprüfung senden kann. Plätze und Verantwortliche tragen den angezeigten Namen (`name`): bei einer Person aus der Helferkartei, die mit einem Mitglied verbunden ist, dessen aktuellen Anzeigenamen, sonst Vor- und Nachname, bei einem Platzhalter die Gruppe; eine gelöschte Person steht als `kind` = `deleted` mit „Person gelöscht“. Ändert sich ein Name (Helferkartei oder Anzeigename des Mitglieds), kommen die betroffenen Plätze und Verantwortlichen wieder. Ein Objekt steht höchstens einmal je Seite mit seinem aktuellen Stand. `has_more` wahr heißt: sofort mit `cursor` weiter abfragen.
  - **Fassungen der Ordnungen** (#800, `bylaw_versions`): Nur Fassungen im Stand `in_force` und `superseded` kommen in den Abgleich, mit ihrer Gliederung aus Paragraphen und Absätzen in der Form der [Satzungs-API](modelle.md#committeebylawversiondetailout) und mit `bylaw_kind`, `bylaw_title` und `bylaw_position` der Ordnung, damit die App die Satzung offline anzeigt. Entwürfe und nur beschlossene Fassungen bleiben online. Offline gilt die Fassung mit dem spätesten `in_force_from`, das nicht nach heute liegt: Eine Fassung mit künftigem Tag hat schon den Stand `in_force` (#1088). `decision_id` nennt den Beschluss, der die Fassung beschlossen hat, nur solange er im Abgleich vorkommt (nicht der eines vertraulichen Punktes). Eine Fassung, die diese Stände verlässt, und jede gelöschte Fassung, auch beim Löschen der Ordnung, steht als `bylaw_version` in `deleted`; wird die Ordnung umbenannt, kommen ihre Fassungen neu. Der Abgleich verlangt `ausschuss.lesen`, und dieses Recht schließt das Lesen der Satzung ein; wer ihn aufrufen darf, bekommt die Fassungen. Die Route prüft das Recht zusätzlich als Absicherung (ohne Leserecht der Satzung kämen weder Fassungen noch Löschvermerke), heute filtert sie damit nicht. Fassungen, die schon vor Migration `0112` galten, bringt das nächste Delta jeder App.
  - **Vollabgleich** (ohne `since`): Art für Art (Projekte, Pakete, Aufgaben, Meilensteine, Checklisten, Punkte, Notizen, Dokumente, Feedback, Schichttage, Bereiche, Schichten, Plätze, Verantwortliche, Kassen), jede nach `id`, `full` ist auf allen Seiten wahr.
  - **Delta** (mit `since`): Einträge in der Reihenfolge ihrer Änderung. Ein Objekt kommt wieder, wenn es selbst geändert wird. Dazu kommt eine Aufgabe oder ein Meilenstein wieder, wenn eine Abhängigkeit dazukommt oder wegfällt oder ein Vorgänger gelöscht wird, und alles, was in einem gelöschten Arbeitspaket lag (Aufgaben, Meilensteine, Checklisten, Notizen, dann ohne Paket), sowie die Dokumente einer gelöschten Aufgabe. `deleted` nennt gelöschte Objekte mit ihrer Art. Ein gelöschtes Projekt nimmt alles mit, was darin lag, eine gelöschte Checkliste ihre Punkte; diese stehen nicht einzeln in `deleted`. Zeilen des Schichtplans stehen dagegen immer einzeln in `deleted`, auch wenn ein Tag, ein Bereich, eine Schicht oder das ganze Projekt sie mitnimmt.
- **Fehler:** `410` mit dem Code `cursor_expired`, wenn der Cursor unlesbar ist, aus der Zukunft stammt, älter ist als der Stand, ab dem die Gruppe Löschungen noch kennt (90 Tage), oder sich die Mitglieder der Gruppe oder die eigenen Rechte geändert haben (#1120). Die App macht dann einen vollständigen Abgleich ohne `since`. `422` für ein `limit` außerhalb des Bereichs. `401` ohne gültiges Token, `403` ohne `organisation.lesen`, `404` für ein Nicht-Mitglied und bei ausgeschaltetem Modul.

---

## Ausschuss

Sitzungen und Protokolle des Vereinsausschusses (#590). Dazu die Einrichtung (#593): Rubriken, Sitzungsvorlagen und die Besetzung des Ausschusses. Dazu die Sitzungen mit Tagesordnung (#594). Beschlüsse und Aufgaben folgen mit den nächsten Issues des Meilensteins „Ausschuss“. Lesen braucht `ausschuss.lesen`, Einrichtung und Vorlagen `ausschuss.vorlagen`, Sitzungen und Punkte planen `ausschuss.schreiben`, eine Sitzung löschen `ausschuss.freigeben`.

**Vertrauliche Punkte:** Ohne `ausschuss.vertraulich` fehlen sie vollständig: Sie stehen weder in Listen noch in Zählungen (`items`) noch in der Nummerierung (`number`), ihre Ids antworten mit `404`. Einen Punkt vertraulich setzen (`confidential: true`) braucht das Recht (`403`). Ein geschlossenes Protokoll (`signing`, `final`) und eine neuere Version eines Punkts antworten mit `409`, ein Wert, der eine Regel verletzt, mit `422`. Fremde Gruppen und ein ausgeschaltetes Modul antworten mit `404`.

### GET /api/v1/g/{slug}/committee

Meldet, dass die Gruppe das Modul nutzt, und dient Clients als Prüfung, ob das Modul eingeschaltet ist und das Token es lesen darf.

- **Rolle:** Mitglied mit `ausschuss.lesen` (Standardrolle Ausschuss und Vorstand, nicht „Mitglied“). **Modul:** `ausschuss`.
- **Antwort `200`:** [`CommitteeInfoOut`](modelle.md#committeeinfoout).
- **Fehler:** `403` ohne `ausschuss.lesen`, `404`, wenn die Gruppe das Modul ausgeschaltet hat oder das Token kein Mitglied der Gruppe ist.

### GET /api/v1/g/{slug}/committee/overview

Die Startseite des Ausschusses (#600): die laufende oder nächste Sitzung mit ihrer Tagesordnung, die eigenen offenen Aufgaben, die überfälligen Aufgaben des Ausschusses, Einladungen ohne Entscheidung, Geburtstage bis zur nächsten Sitzung, das zuletzt abgeschlossene Protokoll und die Protokolle in Arbeit. Ohne `ausschuss.vertraulich` erscheint nichts Vertrauliches: kein Punkt, keine Aufgabe und kein Beschluss eines vertraulichen Punkts, weder in den Listen noch in den Summen (`open_total`, `overdue_total`, `own_total`, `items`, `decisions`, `tasks`).

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`CommitteeOverviewOut`](modelle.md#committeeoverviewout)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` bei ausgeschaltetem Modul oder für ein Token ohne Mitgliedschaft in der Gruppe.

### GET /api/v1/g/{slug}/committee/search

Sucht in allem, was der Ausschuss behandelt hat (#600): Punkte (Titel, Vorbereitung, Ergebnis), Beschlüsse (Text, Bedingung), Aufgaben (Titel, Notiz), Themen und den Text der geltenden Fassungen der Ordnungen (Trefferart `bylaw`, nur für Leser der Satzung, `can_read_bylaws`; Entwürfe und abgelöste Fassungen werden nicht durchsucht). Die Suche ist eine deutsche Volltextsuche mit der Schreibweise einer Websuche: Mehrere Wörter müssen alle vorkommen (UND), `or` verknüpft alternativ, `-wort` schließt ein Wort aus, `"genaue Phrase"` sucht die Wortfolge. Ohne solche Operatoren findet sie zusätzlich ähnliche Schreibweisen, ein Tippfehler trifft das Wort also trotzdem. Nicht durchsucht werden abgesagte Sitzungen und hochgeladene Dateien. Ohne `ausschuss.vertraulich` werden vertrauliche Punkte samt ihren Beschlüssen und Aufgaben und vertrauliche Themen weder gefunden noch gezählt: `total` und die Seiten sind, als gäbe es sie nicht. Die besten Treffer stehen zuerst.

**Brechende Änderung (#1285):** In der Antwort heißt `query` jetzt `q`.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Parameter:** `q` (Text, ja, 1 bis 200 Zeichen): der Suchtext; Leerzeichen am Rand werden vor der Prüfung entfernt, ein Text aus Leerzeichen ist leer. `year` (Zahl, nein, 1900 bis 2200): Jahr der Sitzung, bei Themen das Jahr der Einreichung, bei Ordnungen das Jahr des Inkrafttretens. `rubric_id` (UUID, nein): nur diese Rubrik (Punkte, Beschlüsse, Aufgaben, Themen); Treffer in Ordnungen entfallen dabei; eine Rubrik einer anderen Gruppe findet nichts.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`CommitteeSearchOut`](modelle.md#committeesearchout). Titel (`title_parts`) und Ausschnitt eines Treffers (`excerpt`) bestehen aus Teilen, nie aus HTML; die gefundenen Wörter tragen `marked: true`. `path` ist die Seite des Treffers unterhalb von `/g/{slug}` der Web-App, mit dem Anker `#item-<id>`. Bei `kind` = `bylaw` ist `id` die Id des Absatzes, der Titel `§ 8 Überschrift`, `bylaw_id` und `bylaw_title` nennen die Ordnung, `path` ist `/committee/satzung/{bylaw_id}#p8_5` (bzw. `#p8` ohne Absatznummer), `year` das Jahr des Inkrafttretens, die `meeting_*`-Felder sind `null`.
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` bei ausgeschaltetem Modul, fremder Gruppe oder für ein Token ohne Mitgliedschaft, `422` bei fehlendem oder leerem `q` und bei ungültigen Parametern.

### GET /api/v1/g/{slug}/committee/rubrics

Listet die Rubriken der Tagesordnung in ihrer Reihenfolge, mit der Zahl der Sitzungen und Vorlagen, die sie nutzen (#593).

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Parameter:** `include_archived` (Bool, nein, Standard `true`): `false` lässt archivierte Rubriken weg.
- **Antwort `200`:** Liste von [`RubricOut`](modelle.md#rubricout)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` bei ausgeschaltetem Modul oder für ein Nicht-Mitglied.

### POST /api/v1/g/{slug}/committee/rubrics

Legt eine Rubrik am Ende der Reihenfolge an.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`RubricInput`](modelle.md#rubricinput). Pflicht ist `name`.
- **Antwort `201`:** [`RubricOut`](modelle.md#rubricout)
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `422` bei leerem oder zu langem Namen, `409` mit `already_exists`, wenn die Gruppe schon eine Rubrik mit diesem Namen hat (Groß- und Kleinschreibung zählt nicht).

### PUT /api/v1/g/{slug}/committee/rubrics/order

Sortiert die Rubriken: Die genannten Ids stehen danach vorn in dieser Reihenfolge, alle übrigen folgen in ihrer bisherigen.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeOrderInput`](modelle.md#committeeorderinput)
- **Antwort `200`:** Liste aller Rubriken der Gruppe in der neuen Reihenfolge, [`RubricOut`](modelle.md#rubricout)
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` für eine unbekannte oder fremde Rubrik, `422` bei einer Id, die doppelt vorkommt.

### POST /api/v1/g/{slug}/committee/rubrics/defaults

Legt die üblichen Rubriken eines Vereins an, die der Gruppe noch fehlen: Vorstand, Musik, Jugend, Organisation, Finanzen, Marketing, Veranstaltungen, Sonstiges. Das passiert nur auf diesen Aufruf, nie von selbst. Die Namen folgen der Sprache der Anfrage (`Accept-Language`); eine vorhandene Rubrik, auch eine archivierte, zählt als vorhanden, wenn ihr Name dem deutschen oder englischen Namen entspricht.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Antwort `201`:** Liste der neu angelegten Rubriken, [`RubricOut`](modelle.md#rubricout); leer, wenn schon alle da sind
- **Fehler:** `403` ohne `ausschuss.vorlagen`.

### GET /api/v1/g/{slug}/committee/rubrics/{rubric_id}

Liest eine Rubrik.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`RubricOut`](modelle.md#rubricout)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` für eine unbekannte oder fremde Rubrik.

### PATCH /api/v1/g/{slug}/committee/rubrics/{rubric_id}

Benennt eine Rubrik um, archiviert sie oder setzt ihre Zuständigen (`responsible_ids`, #842: sie gelten für alle Themen der Rubrik; die Themen bekommen eine neue Änderungsnummer für den Abgleich der App). Vergangene Sitzungen behalten den Namen, den sie beim Anlegen kopiert haben.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`RubricPatch`](modelle.md#rubricpatch)
- **Antwort `200`:** [`RubricOut`](modelle.md#rubricout)
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` für eine unbekannte oder fremde Rubrik, `422` wie beim Anlegen, dazu bei einem gesendeten `null` für `name`, `archived` oder `responsible_ids` und für ein Mitglied einer anderen Gruppe.

### DELETE /api/v1/g/{slug}/committee/rubrics/{rubric_id}

Löscht eine Rubrik, die keine Sitzung und keine Vorlage nutzt. Sonst bleibt nur das Archivieren.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Antwort `204`:** leer
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` für eine unbekannte oder fremde Rubrik, `409` (`in_use`), solange eine Sitzung oder eine Vorlage die Rubrik nutzt (`meetings` oder `templates` in `RubricOut` größer als 0).

### GET /api/v1/g/{slug}/committee/rubrics/{rubric_id}/events

Liefert den Verlauf der Rubrik (Protokollart `ausschuss.rubric`), neueste Einträge zuerst. Dieselben Regeln und dieselben Modelle wie bei `GET /api/v1/g/{slug}/scores/{score_set_id}/events`.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Query:** `event` (Text, höchstens 32 Zeichen, nur dieses Ereignis).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`EventPageOut`](modelle.md#eventpageout). Ereignis `correction` ist eine Korrektur, die übrigen Ereignisse beschreiben, was an dem Objekt geändert wurde (`data.changes` = `{Feld: [alt, neu]}`).
- **Fehler:** `404` für eine unbekannte oder fremde Rubrik (auch bei ausgeschaltetem Modul), `403` ohne `ausschuss.lesen`.

### POST /api/v1/g/{slug}/committee/rubrics/{rubric_id}/events

Fügt dem Verlauf der Rubrik eine Korrektur hinzu (`event` = `correction`). Frühere Einträge bleiben unverändert.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Antwort `201`:** [`EventOut`](modelle.md#eventout)
- **Fehler:** `404` und `403` wie oben (`403` ohne `ausschuss.vorlagen`), `422` bei leerer oder nur aus Leerraum bestehender Notiz („Bitte eine Notiz angeben.“) oder mehr als 2000 Zeichen.

### GET /api/v1/g/{slug}/committee/templates

Listet die Sitzungsvorlagen der Gruppe mit ihren Rubriken, die Standardvorlage zuerst, dann nach Name.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** Liste von [`CommitteeTemplateOut`](modelle.md#committeetemplateout)
- **Fehler:** `403` ohne `ausschuss.lesen`.

### POST /api/v1/g/{slug}/committee/templates

Legt eine Vorlage an. Die erste Vorlage einer Gruppe wird ihr Standard; `is_default` macht eine weitere zum Standard und nimmt die Markierung der bisherigen. `rules` legt die Regeln der Ordnung fest (Beschlussfähigkeit, Mehrheit, Stichentscheid, Unterschriftszeilen, #754); Weggelassenes nimmt den Standard (Anteil `share`: Hälfte der Mitglieder, Online zählt, einfache Mehrheit, kein Stichentscheid, Leitung nicht aus Ämtern, `chair` und `minutes` unterschreiben). `assembly` legt die Art der Sitzung und die Fristen einer Mitgliederversammlung fest (`kind`, `notice_days`, `notice_form`, `motion_days`, `extraordinary`, #755); Weggelassenes nimmt den Standard (Ausschusssitzung, keine Fristen). Für eine Vorlage der Art `general_assembly` gilt in `rules` nur `quorum_mode` `any` (eine Mitgliederversammlung zählt keinen Anteil, die Satzung entscheidet über ihre Beschlussfähigkeit); bei dieser Art ist der Standard deshalb `any`, nur ein ausdrücklich gesendetes `share` ist `422`.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeTemplateInput`](modelle.md#committeetemplateinput). Pflicht ist `name`.
- **Antwort `201`:** [`CommitteeTemplateOut`](modelle.md#committeetemplateout)
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` für eine Rubrik einer anderen Gruppe, `422` bei leerem oder zu langem Namen, Uhrzeiten außerhalb der Viertelstunden, einem Ende vor dem Beginn, einer Rubrik, die zweimal genannt wird, einem unbekannten Baustein, mehr als 50 Rubriken einem Anteil in `rules` über 1 oder unter 1/100 oder `rules.quorum_mode` `share` bei der Art `general_assembly`. `409` mit `archived` bei einer archivierten Rubrik. `errors` nennt das Feld mit seinem Weg in der Anfrage, etwa `sections.1.rubric_id` oder `rules.quorum_numerator`.

### GET /api/v1/g/{slug}/committee/templates/{committee_template_id}

Liest eine Vorlage mit ihren Rubriken.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`CommitteeTemplateOut`](modelle.md#committeetemplateout)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` für eine unbekannte oder fremde Vorlage.

### PATCH /api/v1/g/{slug}/committee/templates/{committee_template_id}

Ändert eine Vorlage, nur die gesendeten Felder. `sections` ersetzt alle Rubriken in der genannten Reihenfolge, ohne `sections` bleiben sie. `is_default: true` nimmt die Markierung der bisherigen Standardvorlage, `false` lässt die Gruppe ohne Standard. Sitzungen, die aus der Vorlage entstanden sind, ändern sich nie, auch nicht in ihren Regeln. Bei der Art `general_assembly` bleibt `rules.quorum_mode` `any`; `share` ist `422`, auch wenn die Art erst im selben Aufruf auf `general_assembly` wechselt. In `rules` ändern sich nur die gesendeten Felder. In `assembly` ändern sich nur die gesendeten Felder; die Fristen lassen sich mit `null` leeren.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeTemplatePatch`](modelle.md#committeetemplatepatch)
- **Antwort `200`:** [`CommitteeTemplateOut`](modelle.md#committeetemplateout)
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` für eine unbekannte oder fremde Vorlage oder Rubrik, `422` wie beim Anlegen, dazu bei einem gesendeten `null` für `name` oder `is_default`. Eine archivierte Rubrik darf bleiben, wenn die Vorlage sie schon hatte.

### DELETE /api/v1/g/{slug}/committee/templates/{committee_template_id}

Löscht eine Vorlage. Sitzungen, die daraus entstanden sind, bleiben ohne die Verknüpfung bestehen.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Antwort `204`:** leer
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` für eine unbekannte oder fremde Vorlage.

### GET /api/v1/g/{slug}/committee/templates/{committee_template_id}/events

Liefert den Verlauf der Sitzungsvorlage (Protokollart `ausschuss.template`), neueste Einträge zuerst. Dieselben Regeln und dieselben Modelle wie bei `GET /api/v1/g/{slug}/scores/{score_set_id}/events`.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Query:** `event` (Text, höchstens 32 Zeichen, nur dieses Ereignis).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`EventPageOut`](modelle.md#eventpageout). Ereignis `correction` ist eine Korrektur, die übrigen Ereignisse beschreiben, was an dem Objekt geändert wurde (`data.changes` = `{Feld: [alt, neu]}`).
- **Fehler:** `404` für eine unbekannte oder fremde Vorlage (auch bei ausgeschaltetem Modul), `403` ohne `ausschuss.lesen`.

### POST /api/v1/g/{slug}/committee/templates/{committee_template_id}/events

Fügt dem Verlauf der Sitzungsvorlage eine Korrektur hinzu (`event` = `correction`). Frühere Einträge bleiben unverändert.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Antwort `201`:** [`EventOut`](modelle.md#eventout)
- **Fehler:** `404` und `403` wie oben (`403` ohne `ausschuss.vorlagen`), `422` bei leerer oder nur aus Leerraum bestehender Notiz („Bitte eine Notiz angeben.“) oder mehr als 2000 Zeichen.

### POST /api/v1/g/{slug}/committee/templates/{committee_template_id}/copy

Kopiert eine Vorlage mit Rubriken, Bausteinen und Textvorgaben. Die Kopie ist nie der Standard.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeTemplateCopyInput`](modelle.md#committeetemplatecopyinput), darf `{}` sein
- **Antwort `201`:** [`CommitteeTemplateOut`](modelle.md#committeetemplateout)
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` für eine unbekannte oder fremde Vorlage, `422` bei einem zu langen Namen.

### POST /api/v1/g/{slug}/committee/templates/general-assembly-default

Legt die Vorlage „Mitgliederversammlung“ mit den festen Punkten einer Tagesordnung an (#755): Rubriken, Bausteine und `assembly` mit `kind` `general_assembly`. Idempotent über die Art: Hat die Gruppe schon eine Vorlage der Art `general_assembly`, gleich unter welchem Namen, kommt sie unverändert zurück und `created` ist `false`. Die Vorlage wird nie zum Standard. Gibt es dagegen eine Vorlage gleichen Namens einer anderen Art (z. B. eine Sitzungsvorlage „Mitgliederversammlung“), wird nichts angelegt und die Antwort ist `409`.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`AssemblyTemplateOut`](modelle.md#assemblytemplateout)
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` bei ausgeschaltetem Modul, für ein Nicht-Mitglied und für eine fremde Gruppe, `422`, wenn die Vorlage nicht angelegt werden kann (die Meldung nennt den Grund).

### GET /api/v1/g/{slug}/committee/seats

Listet die Besetzung des Ausschusses in ihrer Reihenfolge. Die Besetzung vergibt keine Rechte, sie ist eine Liste von Personen; Rechte kommen nur aus Rollen.

**Brechende Änderung (#1285):** `active_from` und `active_to` heißen `starts_on` und `ends_on`.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Parameter:** `current` (Bool, nein, Standard `false`): `true` lässt Plätze weg, deren letzter Tag vorbei ist.
- **Antwort `200`:** Liste von [`SeatOut`](modelle.md#seatout)
- **Fehler:** `403` ohne `ausschuss.lesen`.

### POST /api/v1/g/{slug}/committee/seats

Fügt einen Platz am Ende der Besetzung hinzu. Mit `office_id` gehört der Platz zu einem Amt (siehe `…/offices`): Eine leere `function` nimmt dann den Namen des Amts, und ein leeres `elected_until` wird bei `elected_on` aus der Amtsdauer (`term_years`) des Amts vorgeschlagen, aber nur bei `kind` `elected` oder `appointed`. Ersatzwahl und kommissarisch (`by_election`, `acting`) bekommen kein vorgeschlagenes Ende. Liegt das vorgeschlagene Ende im Jahr über 9999, wird keins vorgeschlagen (kein Fehler).

**Brechende Änderung (#1285):** `active_from` und `active_to` heißen `starts_on` und `ends_on`.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`SeatInput`](modelle.md#seatinput). Pflicht ist `membership_id` oder `name`.
- **Antwort `201`:** [`SeatOut`](modelle.md#seatout)
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `422` ohne Mitglied und Namen, bei einem Mitglied einer anderen Gruppe, einem Amt einer anderen Gruppe, einem Ende vor dem Beginn, einem Ende der Amtszeit (`elected_until`) vor `elected_on` oder zu langen Texten. `409` mit `already_exists` bei einem Rufnamen, den die Gruppe schon vergeben hat (Groß- und Kleinschreibung zählt nicht). Ohne Mitglied und Namen nennt `errors` `membership_id`.

### PUT /api/v1/g/{slug}/committee/seats/order

Sortiert die Besetzung wie `PUT …/rubrics/order`.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeOrderInput`](modelle.md#committeeorderinput)
- **Antwort `200`:** Liste aller Plätze der Gruppe in der neuen Reihenfolge, [`SeatOut`](modelle.md#seatout)
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` für einen unbekannten oder fremden Platz, `422` bei einer Id, die doppelt vorkommt.

### GET /api/v1/g/{slug}/committee/seats/{seat_id}

Liest einen Platz.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`SeatOut`](modelle.md#seatout)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` für einen unbekannten oder fremden Platz.

### PATCH /api/v1/g/{slug}/committee/seats/{seat_id}

Ändert einen Platz, nur die gesendeten Felder. Wer ausscheidet, bekommt ein Enddatum in `ends_on`; der Platz bleibt, damit alte Protokolle stimmen. Wer `membership_id` oder `name` sendet, ersetzt die Person: Es zählt nur, was gesendet wird (`name` mit `membership_id: null` macht aus einem Mitglied einen freien Namen). Sendet die Anfrage `office_id` ohne `function` und entsprach die Funktion dem Namen des alten Amts, folgt sie dem Namen des neuen Amts; eine eigene Funktion bleibt.

**Brechende Änderung (#1285):** `active_from` und `active_to` heißen `starts_on` und `ends_on`.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`SeatPatch`](modelle.md#seatpatch)
- **Antwort `200`:** [`SeatOut`](modelle.md#seatout)
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` für einen unbekannten oder fremden Platz, `422` wie beim Hinzufügen.

### DELETE /api/v1/g/{slug}/committee/seats/{seat_id}

Löscht einen Platz. Protokolle behalten die Namen, die sie zeigen. Wer nur ausscheidet, bekommt besser ein Enddatum.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Antwort `204`:** leer
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` für einen unbekannten oder fremden Platz.

### GET /api/v1/g/{slug}/committee/seats/{seat_id}/events

Liefert den Verlauf des Platzes (Protokollart `ausschuss.seat`), neueste Einträge zuerst. Dieselben Regeln und dieselben Modelle wie bei `GET /api/v1/g/{slug}/scores/{score_set_id}/events`.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Query:** `event` (Text, höchstens 32 Zeichen, nur dieses Ereignis).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`EventPageOut`](modelle.md#eventpageout). Ereignis `correction` ist eine Korrektur, die übrigen Ereignisse beschreiben, was an dem Objekt geändert wurde (`data.changes` = `{Feld: [alt, neu]}`).
- **Fehler:** `404` für einen unbekannten oder fremden Platz (auch bei ausgeschaltetem Modul), `403` ohne `ausschuss.lesen`.

### POST /api/v1/g/{slug}/committee/seats/{seat_id}/events

Fügt dem Verlauf des Platzes eine Korrektur hinzu (`event` = `correction`). Frühere Einträge bleiben unverändert.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Antwort `201`:** [`EventOut`](modelle.md#eventout)
- **Fehler:** `404` und `403` wie oben (`403` ohne `ausschuss.vorlagen`), `422` bei leerer oder nur aus Leerraum bestehender Notiz („Bitte eine Notiz angeben.“) oder mehr als 2000 Zeichen.

### GET /api/v1/g/{slug}/committee/offices

Listet die Ämter des Ausschusses in ihrer Reihenfolge (Vorsitz, Kassier, Kassenprüfung …). Ämter vergeben keine Rechte.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** Liste von [`OfficeOut`](modelle.md#officeout)
- **Fehler:** `403` ohne `ausschuss.lesen`.

### POST /api/v1/g/{slug}/committee/offices

Legt ein Amt am Ende der Reihenfolge an.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`OfficeInput`](modelle.md#officeinput)
- **Antwort `201`:** [`OfficeOut`](modelle.md#officeout) mit `held` 0
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `409` mit `already_exists` bei einem Namen, den die Gruppe schon vergeben hat (Groß- und Kleinschreibung zählt nicht), `422` bei `seats_min` außerhalb von 0 bis 50, `seats_max` unter `seats_min` oder über 50, `term_years` außerhalb von 1 bis 10 oder zu langen Texten.

### PUT /api/v1/g/{slug}/committee/offices/order

Sortiert die Ämter: Die genannten Ids stehen danach vorn in dieser Reihenfolge, alle übrigen folgen in ihrer bisherigen.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeOrderInput`](modelle.md#committeeorderinput)
- **Antwort `200`:** Liste aller Ämter der Gruppe in der neuen Reihenfolge, [`OfficeOut`](modelle.md#officeout)
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` für ein unbekanntes oder fremdes Amt und bei ausgeschaltetem Modul, `422` bei einer Id, die doppelt vorkommt.

### POST /api/v1/g/{slug}/committee/offices/defaults

Legt die üblichen Ämter eines Vereins an, die der Gruppe noch fehlen: 1. Vorsitz, 2. Vorsitz, Kassier, Schriftführung, Dirigent (bestellt), Jugendleitung, Beisitzer (0 bis 4 Plätze) und Kassenprüfer (2 Plätze, außerhalb des Ausschusses). Das passiert nur auf diesen Aufruf. Die Namen folgen der Sprache der Anfrage (`Accept-Language`); ein Amt mit dem deutschen oder englischen Namen zählt als vorhanden.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Antwort `201`:** Liste der neu angelegten Ämter, [`OfficeOut`](modelle.md#officeout); leer, wenn schon alle da sind
- **Fehler:** `403` ohne `ausschuss.vorlagen`.

### GET /api/v1/g/{slug}/committee/offices/history

Die Chronik: wer wann welches Amt hielt, beendete Plätze eingeschlossen. Sortiert nach Beginn (ohne Datum zuerst), dann nach der Reihenfolge der Besetzung. Plätze ohne Amt und ohne Funktion fehlen.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Parameter:** `office_id` (UUID, nein): nur dieses Amt. `membership_id` (UUID, nein): nur Plätze dieses Mitglieds.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`ChroniclePage`](modelle.md#chroniclepage)
- **Fehler:** `403` ohne `ausschuss.lesen`.

### GET /api/v1/g/{slug}/committee/offices/hints

Hinweise zur Besetzung der Ämter. Sie sperren nichts. Welche Hinweise erscheinen, steuert `GET …/office-settings`. Der Code `overstaffed` (Ämter mit mehr laufenden Plätzen als `seats_max`; `people` nennt die Namen der Ämter) ist immer aktiv, ebenso `no_office` (Personen mit einem Platz ohne Amt, obwohl die Gruppe Ämter führt, #1453): Sie zählen weder für die Teilnahmeliste noch für die Beschlussfähigkeit.

- **Rolle:** Mitglied mit `ausschuss.lesen`. Der Code `no_read` (Personen im Ausschuss ohne Rolle, die Protokolle zu lesen) erscheint nur für Aufrufer mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Antwort `200`:** Liste von [`HintOut`](modelle.md#hintout); leer, wenn alles in Ordnung ist
- **Fehler:** `403` ohne `ausschuss.lesen`.

### PATCH /api/v1/g/{slug}/committee/offices/{office_id}

Ändert ein Amt, nur die gesendeten Felder. `bylaw_ref: null` entfernt den Verweis, bei den übrigen Feldern ist `null` `422`.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`OfficePatch`](modelle.md#officepatch)
- **Antwort `200`:** [`OfficeOut`](modelle.md#officeout)
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` für ein unbekanntes oder fremdes Amt, `422` wie beim Anlegen.

### DELETE /api/v1/g/{slug}/committee/offices/{office_id}

Löscht ein Amt. Die Plätze bleiben bestehen, verlieren das Amt (`office_id` wird `null`) und behalten dessen Namen als `function`, damit die Chronik lesbar bleibt (eine vorhandene `function` bleibt).

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Antwort `204`:** leer
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` für ein unbekanntes oder fremdes Amt.

### GET /api/v1/g/{slug}/committee/offices/{office_id}/events

Liefert den Verlauf des Amts (Protokollart `ausschuss.office`), neueste Einträge zuerst. Dieselben Regeln und dieselben Modelle wie bei `GET /api/v1/g/{slug}/scores/{score_set_id}/events`.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Query:** `event` (Text, höchstens 32 Zeichen, nur dieses Ereignis).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`EventPageOut`](modelle.md#eventpageout). Ereignis `correction` ist eine Korrektur, die übrigen Ereignisse beschreiben, was an dem Objekt geändert wurde (`data.changes` = `{Feld: [alt, neu]}`).
- **Fehler:** `404` für ein unbekanntes oder fremdes Amt (auch bei ausgeschaltetem Modul), `403` ohne `ausschuss.lesen`.

### POST /api/v1/g/{slug}/committee/offices/{office_id}/events

Fügt dem Verlauf des Amts eine Korrektur hinzu (`event` = `correction`). Frühere Einträge bleiben unverändert.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Antwort `201`:** [`EventOut`](modelle.md#eventout)
- **Fehler:** `404` und `403` wie oben (`403` ohne `ausschuss.vorlagen`), `422` bei leerer oder nur aus Leerraum bestehender Notiz („Bitte eine Notiz angeben.“) oder mehr als 2000 Zeichen.

### GET /api/v1/g/{slug}/committee/elections-due

Was die nächste Mitgliederversammlung entscheiden muss: Plätze, deren Amtszeit bis zum Stichtag endet, und Ämter unter ihrer Mindestzahl. Der Stichtag ist der Parameter `cutoff`, sonst die Einstellung `next_assembly_on`, sonst heute plus ein Jahr (`source` sagt, welcher gilt). Ersatzwahlen (`by_election`) und kommissarische Plätze (`acting`) sind immer fällig. Nur laufende Plätze zählen. `vacancies` nennt Ämter mit weniger Besetzten als `seats_min`. Ämter, die der Ausschuss selbst bestellt, sind getrennt ausgewiesen: Jeder Eintrag in `seats` und `vacancies` hat das Feld `appointed` (`true` = der Ausschuss bestellt das Amt, `false` = die Mitgliederversammlung wählt).

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Parameter:** `cutoff` (Datum, nein): Tag der Versammlung.
- **Antwort `200`:** [`ElectionsDueOut`](modelle.md#electionsdueout)
- **Fehler:** `403` ohne `ausschuss.lesen`, `422` bei einem ungültigen Datum.

### GET /api/v1/g/{slug}/committee/office-settings

Liest die Einstellungen der Ämter der Gruppe; solange nichts gesetzt wurde, gelten die Standardwerte.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`OfficeSettingsBody`](modelle.md#officesettingsbody)
- **Fehler:** `403` ohne `ausschuss.lesen`.

### PUT /api/v1/g/{slug}/committee/office-settings

Ersetzt die Einstellungen der Ämter. Fehlende Felder nehmen ihren Standardwert.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`OfficeSettingsBody`](modelle.md#officesettingsbody)
- **Antwort `200`:** [`OfficeSettingsBody`](modelle.md#officesettingsbody), wie gespeichert
- **Fehler:** `403` ohne `ausschuss.vorlagen`.

### GET /api/v1/g/{slug}/committee/meetings

Listet die Sitzungen der Gruppe: erst die kommenden, die nächste zuerst, dann die vergangenen, die jüngste zuerst. Vertrauliche Punkte fehlen ohne `ausschuss.vertraulich` vollständig (nicht aufgeführt, nicht gezählt, nicht nummeriert).

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Parameter:** `status` ([`MeetingStatus`](modelle.md#meetingstatus), nein): nur Sitzungen in diesem Status. `year` (Zahl 1900 bis 2200, nein): nur Sitzungen dieses Jahres.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`CommitteeMeetingPage`](modelle.md#committeemeetingpage); `items` zählt nur die Punkte, die der Aufrufer sieht.
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` bei ausgeschaltetem Modul oder für ein Nicht-Mitglied, `422` bei ungültigem `status` oder `year`.

### POST /api/v1/g/{slug}/committee/meetings

Legt eine Sitzung an und trägt die Mitglieder des Ausschusses am Tag der Sitzung als erwartete Teilnehmer ein: Hat die Gruppe Ämter, sind das nur Personen in Ämtern mit `in_committee`, also keine Kassenprüfer, auch bei einer Mitgliederversammlung (#1448); ohne Ämter ist es die ganze Besetzung. Ohne `template_id` gilt die Standardvorlage der Gruppe, falls es eine gibt. Titel, Ort und Zeiten kommen aus der Vorlage, wo sie fehlen, dazu ihre Rubriken als Abschnitte. Mit `imported: true` (#603) entsteht eine übernommene Sitzung für ein altes Protokoll: Der Tag darf nicht in der Zukunft liegen, die Besetzung wird nicht als erwartet eingetragen und die Standardvorlage nicht angewandt. Abgeschlossen wird sie mit `import-close`, nicht mit `status`. `assembly` ergänzt die Regeln der Vorlage für diese Sitzung (Art `general_assembly`, Fristen, außerordentlich); `published_on`, `voters_present` und `guests` (#755) halten Tag der Einladung und Zahlen fest. Bei einer Mitgliederversammlung zeigt `assembly` der Antwort die Fristen mit Warnungen, sonst ist es `null`. `kind` und Fristen kopiert die Sitzung aus der Vorlage.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeMeetingInput`](modelle.md#committeemeetinginput)
- **Antwort `201`:** [`CommitteeMeetingOut`](modelle.md#committeemeetingout). Pflicht ist `day`.
- **Fehler:** `403` ohne `ausschuss.schreiben` und für einen KI-Assistenten, der `published_on` ändert, `404` für eine Vorlage einer anderen Gruppe, `422` bei einem Wert, der eine Regel verletzt, etwa ohne Titel und ohne Vorlage, Uhrzeiten außerhalb der Viertelstunden oder einem Ende vor dem Beginn.

### POST /api/v1/g/{slug}/committee/meetings/import

Übernimmt ein altes Protokoll (#603) auf dem einfachen Weg: Der Server legt eine übernommene Sitzung (`imported: true`) ohne Abschnitte, Besetzung und Aufgaben an und hängt das Original als Dokument der Sitzung an. Wer `ausschuss.freigeben` hat und kein KI-Assistent ist, bekommt die Sitzung sofort abgeschlossen (`status: final`), sonst bleibt sie ein Entwurf (`status: review`), den jemand mit dem Recht über `import-close` abschließt. Der Upload zählt zum Speicher des Kontos.

- **Rolle:** Mitglied mit `ausschuss.schreiben`; der sofortige Abschluss braucht zusätzlich `ausschuss.freigeben`. **Modul:** `ausschuss`.
- **Body:** `multipart/form-data`

  | Feld | Typ | Pflicht | Bedeutung |
  |---|---|---|---|
  | `day` | Datum | ja | Tag der Sitzung, heute oder früher |
  | `title` | Text | ja | Titel, 1 bis 200 Zeichen |
  | `file` | Datei | ja | das Original, ein PDF oder ein Bild, höchstens `MAX_UPLOAD_MB` des Servers; der Server prüft den Inhalt, nicht den Namen |
  | `confidential` | bool | nein | Standard `false`; `true` macht das Original vertraulich und braucht `ausschuss.vertraulich` |

- **Antwort `201`:** [`CommitteeMeetingOut`](modelle.md#committeemeetingout)
- **Fehler:** `403` ohne `ausschuss.schreiben` und für `confidential` ohne `ausschuss.vertraulich` (ein KI-Assistent hat das Recht nie), `404` bei ausgeschaltetem Modul oder für ein Token ohne Mitgliedschaft in der Gruppe, `409` mit Fehlercode `quota_exceeded` (Speicher des Kontos voll, siehe [README, Fehler](README.md#fehler)), `422` für einen Tag in der Zukunft, eine falsche Datei (Typ, Inhalt, Größe) oder einen Titel, der eine Regel verletzt, `429` beim Limit „upload“.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/import-close

Schließt eine übernommene Sitzung ab („Übernahme abschließen“, #603). Die Sitzung geht aus `review`, wo übernommene Sitzungen beginnen, unmittelbar nach `final`: ohne Unterschrift, ohne Mail und ohne Benachrichtigung. Ihre offenen Aufgaben werden auf erledigt gesetzt, ihre Beschlüsse bekommen die nächsten freien Nummern im Jahr der Sitzung, in der Reihenfolge des Abschlusses.

- **Rolle:** Mitglied mit `ausschuss.freigeben`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`CommitteeMeetingOut`](modelle.md#committeemeetingout) mit `status: final`
- **Fehler:** `403` ohne `ausschuss.freigeben` und immer für einen Aufruf über den MCP-Server (KI-Assistent, #602: ein Assistent bewahrt das Original nur auf, eine Person schließt ab), `404` für eine unbekannte oder fremde Sitzung und bei ausgeschaltetem Modul, `409` mit `conflict`, wenn die Sitzung nicht übernommen wurde (`imported: false`) oder schon abgeschlossen oder abgesagt ist.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}

Liest eine Sitzung mit Abschnitten, Punkten und Teilnahme. Vertrauliche Punkte fehlen ohne `ausschuss.vertraulich` vollständig (nicht aufgeführt, nicht gezählt, nicht nummeriert). Die Nummern der Punkte zählen nur die sichtbaren. Ein Abschnitt mit den Bausteinen `appointments` oder `birthdays` trägt deren Inhalt in `appointments` und `birthdays` (#596); eine abgeschlossene Sitzung zeigt den Stand beim Abschluss.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`CommitteeMeetingOut`](modelle.md#committeemeetingout); `rules` ist die Kopie der Regeln aus der Vorlage, `quorum` die Beschlussfähigkeit (#754): live aus Besetzung und Teilnahme, bei abgeschlossenem Protokoll der Stand beim Abschluss, `null` bei übernommenen und vor #754 abgeschlossenen Protokollen. Sie ist eine Anzeige und sperrt nichts.
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` für eine unbekannte oder fremde Sitzung.

### PATCH /api/v1/g/{slug}/committee/meetings/{meeting_id}

Ändert eine Sitzung, nur die gesendeten Felder. `day` verschiebt sie auf einen anderen Tag. Wer `chair_membership_id` oder `chair_name` sendet, ersetzt die Leitung (das nicht gesendete Feld wird geleert), ebenso `minutes_by_*` beim Protokoll. `assembly`, `published_on`, `voters_present` und `guests` (#755) gelten wie beim Anlegen; in `assembly` ändern sich nur die gesendeten Felder. `rules` (#1449) ändert die Regeln der Ordnung (Beschlussfähigkeit, Mehrheit, Stichentscheid, Leitung, Unterschriftszeilen) einer geplanten Sitzung mit denselben Feldern und Prüfungen wie bei der Vorlage; Tagesordnung und Teilnahme bleiben. Um die Regeln der Vorlage zu übernehmen, sendet man die Werte aus `GET …/committee/templates/{committee_template_id}` (`template_id` der Sitzung).

- **Rolle:** Mitglied mit `ausschuss.schreiben`; für `rules` stattdessen `ausschuss.vorlagen`. Wer beides in einer Anfrage sendet, braucht beide Rechte. **Modul:** `ausschuss`.
- **Body:** [`CommitteeMeetingPatch`](modelle.md#committeemeetingpatch)
- **Antwort `200`:** [`CommitteeMeetingOut`](modelle.md#committeemeetingout)
- **Fehler:** `403` ohne `ausschuss.schreiben` (bei `rules` ohne `ausschuss.vorlagen`) und für einen KI-Assistenten, der `published_on` ändert, `404` für eine unbekannte oder fremde Sitzung, `409`, wenn das Protokoll geschlossen ist (`signing`, `final`), und mit `conflict` für `rules` einer Sitzung, die nicht `planned` ist, oder wenn `casting_vote` ausgeschaltet wird, obwohl ein Beschluss der Sitzung per Stichentscheid fiel (möglich, wenn sie abgesagt und wieder angesetzt wurde), `422` bei einem gesendeten `null` für `day` oder `title`, bei einem neuen `day` einer Sitzung, die nicht `planned` ist, und bei einem Wert, der eine Regel verletzt, etwa ein Anteil der Mitglieder (`quorum_mode` `share`) für eine Mitgliederversammlung.

### DELETE /api/v1/g/{slug}/committee/meetings/{meeting_id}

Löscht eine Sitzung mit ihren Punkten, Beschlüssen, Aufgaben, Dokumenten und ihrem Verlauf. Themen des Themenspeichers bleiben.

- **Rolle:** Mitglied mit `ausschuss.freigeben`. **Modul:** `ausschuss`.
- **Antwort `204`:** leer
- **Fehler:** `403` ohne `ausschuss.freigeben`, `404` für eine unbekannte oder fremde Sitzung, `409`, solange das Protokoll in `signing` oder `final` steht, und auf Dauer, sobald es einmal abgeschlossen war (frühere Fassung) oder ein Beschluss der Sitzung eine Nummer hat (#1112).

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/events

Liefert den Verlauf der Sitzung (Protokollart `ausschuss.meeting`), neueste Einträge zuerst. Dieselben Regeln und dieselben Modelle wie bei `GET /api/v1/g/{slug}/scores/{score_set_id}/events`.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Query:** `event` (Text, höchstens 32 Zeichen, nur dieses Ereignis).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`EventPageOut`](modelle.md#eventpageout). Ereignis `correction` ist eine Korrektur, die übrigen Ereignisse beschreiben, was an dem Objekt geändert wurde (`data.changes` = `{Feld: [alt, neu]}`).
- **Fehler:** `404` für eine unbekannte oder fremde Sitzung (auch bei ausgeschaltetem Modul), `403` ohne `ausschuss.lesen`.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/events

Fügt dem Verlauf der Sitzung eine Korrektur hinzu (`event` = `correction`). Frühere Einträge bleiben unverändert.

- **Rolle:** Mitglied mit `ausschuss.freigeben`. **Modul:** `ausschuss`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Antwort `201`:** [`EventOut`](modelle.md#eventout)
- **Fehler:** `404` und `403` wie oben (`403` ohne `ausschuss.freigeben`), `422` bei leerer oder nur aus Leerraum bestehender Notiz („Bitte eine Notiz angeben.“) oder mehr als 2000 Zeichen.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/cancel

Sagt eine geplante oder laufende Sitzung ab. Themen, die nur sie eingeplant hatte, werden wieder offen.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`CommitteeMeetingOut`](modelle.md#committeemeetingout) mit `status` `cancelled`
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für eine unbekannte oder fremde Sitzung, `409` mit `conflict` aus jedem anderen Status.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/reinstate

Setzt eine abgesagte Sitzung wieder an (Status `planned`); ihre Themen sind wieder eingeplant.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`CommitteeMeetingOut`](modelle.md#committeemeetingout) mit `status` `planned`
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für eine unbekannte oder fremde Sitzung, `409` mit `conflict`, wenn sie nicht abgesagt ist.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/save-as-template

Speichert den Aufbau einer Sitzung als neue Vorlage: Ort, Zeiten, Abschnitte und Bausteine. Kein Punkt, kein Text, keine Person, kein Beschluss und keine Teilnahme wird kopiert. Die Vorlage ist nie der Standard.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeSaveAsTemplateInput`](modelle.md#committeesaveastemplateinput)
- **Antwort `201`:** [`CommitteeTemplateOut`](modelle.md#committeetemplateout)
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` für eine unbekannte oder fremde Sitzung, `422` bei leerem oder zu langem Namen.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/sections

Fügt der Tagesordnung am Ende eine Rubrik hinzu, entweder aus einer Rubrik der Gruppe (ihr Name wird übernommen) oder mit einem eigenen Namen. Sind `rubric_id` und `name` gesetzt, gilt die Rubrik.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeSectionInput`](modelle.md#committeesectioninput)
- **Antwort `201`:** [`CommitteeMeetingOut`](modelle.md#committeemeetingout) mit dem neuen Abschnitt am Ende
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für eine unbekannte oder fremde Sitzung, für eine Rubrik einer anderen Gruppe und bei ausgeschaltetem Modul, `409`, wenn das Protokoll geschlossen ist, `422` ohne Rubrik und ohne Namen.

### DELETE /api/v1/g/{slug}/committee/meetings/{meeting_id}/sections/{section_id}

Entfernt eine Rubrik ohne Punkte aus der Tagesordnung. Hat sie noch Punkte, auch vertrauliche, ist das `409`; die Meldung nennt den Grund nicht, damit ein Aufrufer ohne `ausschuss.vertraulich` nichts über vertrauliche Punkte erfährt.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Antwort `204`:** leer
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für eine unbekannte oder fremde Sitzung, für einen Abschnitt, der nicht zu dieser Sitzung gehört (auch wenn er in der Gruppe existiert), und bei ausgeschaltetem Modul, `409`, wenn das Protokoll geschlossen ist oder (`in_use`) die Rubrik noch Punkte hat.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/items

Fügt einen Punkt am Ende eines Abschnitts der Sitzung hinzu. Ohne `preparation` beginnt die Vorbereitung mit der Textvorgabe der Vorlage. `confidential: true` braucht zusätzlich `ausschuss.vertraulich`.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeItemInput`](modelle.md#committeeiteminput)
- **Antwort `201`:** [`CommitteeItemOut`](modelle.md#committeeitemout)
- **Fehler:** `403` ohne `ausschuss.schreiben` oder bei `confidential` ohne `ausschuss.vertraulich`, `404` für eine unbekannte oder fremde Sitzung und für einen Abschnitt, der nicht zur Sitzung gehört, `409`, wenn das Protokoll geschlossen ist, `422` bei einem Wert, der eine Regel verletzt, etwa leerem Titel.

### PATCH /api/v1/g/{slug}/committee/items/{committee_item_id}

Ändert einen Punkt, nur die gesendeten Felder. `version` ist Pflicht und muss die Version sein, die der Aufrufer gesehen hat; `preparation` und `result` lassen sich mit `null` leeren. Die Antwort trägt die neue Version. `confidential: true` gilt auch für das Thema des Punkts und dessen Punkte in anderen Sitzungen (#1087); `false` öffnet nur diesen Punkt, das Thema bleibt vertraulich.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeItemPatch`](modelle.md#committeeitempatch)
- **Antwort `200`:** [`CommitteeItemOut`](modelle.md#committeeitemout)
- **Fehler:** `403` ohne `ausschuss.schreiben` oder bei `confidential` ohne `ausschuss.vertraulich`, `404` für einen unbekannten oder fremden Punkt und für einen vertraulichen Punkt ohne `ausschuss.vertraulich`, `409` bei einer anderen (neueren) Version oder geschlossenem Protokoll, `422` bei einem Wert, der eine Regel verletzt, auch bei `null` für `title` oder `confidential`.
- **Ausgang:** `outcome` (`open`, `done`, `deferred`) ändert sich zusammen mit dem Text unter derselben Versionsprüfung; `deferred` legt den Punkt in den Themenspeicher. Mit `outcome` im Body wird der Ausgang gesetzt, ohne ihn bleibt er.
- **`409` bei fremder Version:** Der Body ist [`CommitteeItemConflictOut`](modelle.md#committeeitemconflictout) mit dem Code `version_conflict`: `detail` enthält neben `message` auch `current` (der Punkt, wie er auf dem Server jetzt steht, mit neuer `version`) und `submitted` (die gesendeten Felder), damit die App beide Stände zeigen kann. Bei geschlossenem Protokoll ist der Code `closed`, ohne die beiden Felder.

### DELETE /api/v1/g/{slug}/committee/items/{committee_item_id}

Löscht einen Punkt. Ein Thema, das nur er eingeplant hatte, wird wieder offen.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Parameter:** `version` (Zahl, ja, Query): die Version, die der Aufrufer gesehen hat.
- **Antwort `204`:** leer
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für einen unbekannten oder fremden Punkt und für einen vertraulichen Punkt ohne `ausschuss.vertraulich`, `409` bei einer anderen Version, geschlossenem Protokoll oder (`in_use`) bei einem vertraulichen Punkt, der noch Beschlüsse, Aufgaben oder Dokumente hat.

### GET /api/v1/g/{slug}/committee/linkable-projects

Sucht Projekte der Organisation, die sich mit einem Punkt oder Beschluss verknüpfen lassen (#772). Laufende Projekte stehen vorn, höchstens 20 Treffer.

- **Rolle:** Mitglied mit `ausschuss.lesen` und `organisation.lesen`. **Modul:** `ausschuss`.
- **Parameter (Query):** `q` (Text, höchstens 100 Zeichen, nein): Teil des Namens, leer für die wahrscheinlichsten.
- **Antwort `200`:** Liste von [`LinkableProjectOut`](modelle.md#linkableprojectout)
- **Fehler:** `403` ohne `organisation.lesen`, `404`, wenn das Modul `organisation` der Gruppe ausgeschaltet ist, `422` bei zu langem `q`.

### GET /api/v1/g/{slug}/committee/items/{committee_item_id}/links

Listet die Projekte, mit denen ein Punkt verknüpft ist, in der Reihenfolge der Anlage. Ohne `organisation.lesen` (oder bei ausgeschalteter Organisation) tragen sie keinen Namen, kein Projekt und keinen Stand: `label` ist `Verknüpftes Projekt`, `project_id` ist `null`, `visible` ist `false`.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** Liste von [`CommitteeProjectLinkOut`](modelle.md#committeeprojectlinkout)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` für einen unbekannten oder fremden Punkt und für einen vertraulichen Punkt ohne `ausschuss.vertraulich`.

### POST /api/v1/g/{slug}/committee/items/{committee_item_id}/links

Verknüpft einen Punkt mit einem Projekt der Organisation. Ein Punkt kann mehrere Projekte haben, höchstens 10.

- **Rolle:** Mitglied mit `ausschuss.schreiben` und `organisation.lesen`. **Modul:** `ausschuss`; das Modul `organisation` muss eingeschaltet sein.
- **Body:** [`CommitteeProjectLinkInput`](modelle.md#committeeprojectlinkinput)
- **Antwort `201`:** [`CommitteeProjectLinkOut`](modelle.md#committeeprojectlinkout)
- **Fehler:** `403` ohne `ausschuss.schreiben` oder ohne `organisation.lesen`, `404` für einen unbekannten oder fremden Punkt, für ein Projekt einer anderen Gruppe und bei ausgeschalteter Organisation, `409`, wenn das Protokoll geschlossen oder das Projekt schon verknüpft ist (`already_exists`) oder der Punkt schon 10 Projekte hat (`limit_reached`).

### DELETE /api/v1/g/{slug}/committee/items/{committee_item_id}/links/{committee_item_link_id}

Löst die Verknüpfung. Text, der schon aus dem Stand des Projekts ins Ergebnis des Punkts übernommen wurde, bleibt stehen. Wie beim Verknüpfen braucht es `organisation.lesen`: Wer das Projekt nicht sehen darf, löst es auch nicht.

- **Rolle:** Mitglied mit `ausschuss.schreiben` und `organisation.lesen`. **Modul:** `ausschuss`; das Modul `organisation` muss eingeschaltet sein.
- **Antwort `204`:** leer
- **Fehler:** `403` ohne `ausschuss.schreiben` oder ohne `organisation.lesen`, `404` für eine Verknüpfung eines anderen Punkts, einen unbekannten Punkt und bei ausgeschalteter Organisation, `409`, wenn das Protokoll geschlossen ist.

### GET /api/v1/g/{slug}/committee/items/{committee_item_id}/links/{committee_item_link_id}/status

Liest den Stand des verknüpften Projekts jetzt, zum Ansehen vor dem Übernehmen. Der Stand besteht aus Checklisten (Fortschritt und was seit der letzten Sitzung abgehakt wurde), Aufgaben, Meilensteinen und Notizen, nie aus Helfern, Schichten oder Kontakten. „Seit“ ist die vorherige gehaltene Sitzung der Gruppe, in der dasselbe Projekt an einem nicht vertraulichen Punkt verknüpft war (`since`); ohne eine solche bleiben die Teile „seit“ leer. Ein gelöschtes Projekt antwortet mit `gone: true` und `stand: null`, kein Fehler.

- **Rolle:** Mitglied mit `ausschuss.lesen` und `organisation.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`CommitteeProjectStatusOut`](modelle.md#committeeprojectstatusout)
- **Fehler:** `403` ohne `organisation.lesen`, `404` für eine Verknüpfung eines anderen Punkts, einen unbekannten Punkt und bei ausgeschalteter Organisation.

### POST /api/v1/g/{slug}/committee/items/{committee_item_id}/links/{committee_item_link_id}/status/adopt

Übernimmt den Stand des Projekts ins Protokoll: Die gewählten Teile hängen als Markdown unter das Ergebnis des Punkts (danach frei bearbeitbar, die Version des Punkts steigt um 1), und der Stand wird am Link gespeichert (`taken_at`, `adopted`), sodass das geschlossene Protokoll ihn behält, was später mit dem Projekt geschieht. Erneutes Übernehmen hängt einen neuen Block an. Ohne `parts` kommen alle Teile. Übernommen wird nur, solange die Sitzung läuft (`running`) oder der Entwurf geprüft wird (`review`), wie in der Oberfläche. Der Text steht danach im Ergebnis und ist für alle sichtbar, die das Protokoll lesen dürfen; Notizen stehen als Klartext ohne Markdown-Zeichen.

- **Rolle:** Mitglied mit `ausschuss.schreiben` und `organisation.lesen`. **Modul:** `ausschuss`; das Modul `organisation` muss eingeschaltet sein.
- **Body:** [`CommitteeProjectAdoptInput`](modelle.md#committeeprojectadoptinput)
- **Antwort `200`:** [`CommitteeProjectAdoptOut`](modelle.md#committeeprojectadoptout) mit dem Punkt (neues Ergebnis, neue `version`) und der Verknüpfung
- **Fehler:** `403` ohne `ausschuss.schreiben` oder ohne `organisation.lesen`, `404` für eine Verknüpfung eines anderen Punkts und bei ausgeschalteter Organisation, `409`, wenn das Protokoll geschlossen ist oder `version` nicht die aktuelle des Punkts ist, `409` mit `conflict` für eine Sitzung, die weder läuft noch im Entwurf geprüft wird, und für ein gelöschtes Projekt, `422` für unbekannte Teile oder wenn nichts zu übernehmen ist.

### GET /api/v1/g/{slug}/committee/decisions/{decision_id}/links

Listet die Projekte, mit denen ein Beschluss verknüpft ist, verborgen wie bei einem Punkt ohne `organisation.lesen`.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** Liste von [`CommitteeProjectLinkOut`](modelle.md#committeeprojectlinkout)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` für einen unbekannten oder fremden Beschluss und für den eines vertraulichen Punkts ohne `ausschuss.vertraulich`.

### POST /api/v1/g/{slug}/committee/decisions/{decision_id}/links

Verknüpft einen Beschluss mit einem Projekt; er erscheint dann unter „Besprochen im Ausschuss“ des Projekts. Höchstens 10 Projekte je Beschluss.

- **Rolle:** Mitglied mit `ausschuss.schreiben` und `organisation.lesen`. **Modul:** `ausschuss`; das Modul `organisation` muss eingeschaltet sein.
- **Body:** [`CommitteeProjectLinkInput`](modelle.md#committeeprojectlinkinput)
- **Antwort `201`:** [`CommitteeProjectLinkOut`](modelle.md#committeeprojectlinkout)
- **Fehler:** `403` ohne `ausschuss.schreiben` oder ohne `organisation.lesen`, `404` für einen unbekannten oder fremden Beschluss, für ein Projekt einer anderen Gruppe und bei ausgeschalteter Organisation, `409`, wenn das Protokoll geschlossen oder das Projekt schon verknüpft ist (`already_exists`) oder der Beschluss schon 10 Projekte hat (`limit_reached`).

### DELETE /api/v1/g/{slug}/committee/decisions/{decision_id}/links/{committee_decision_link_id}

Löst die Verknüpfung eines Beschlusses mit einem Projekt. Wie beim Verknüpfen braucht es `organisation.lesen`.

- **Rolle:** Mitglied mit `ausschuss.schreiben` und `organisation.lesen`. **Modul:** `ausschuss`; das Modul `organisation` muss eingeschaltet sein.
- **Antwort `204`:** leer
- **Fehler:** `403` ohne `ausschuss.schreiben` oder ohne `organisation.lesen`, `404` für eine Verknüpfung eines anderen Beschlusses, einen unbekannten Beschluss und bei ausgeschalteter Organisation, `409`, wenn das Protokoll geschlossen ist.

### PUT /api/v1/g/{slug}/committee/meetings/{meeting_id}/order

Sortiert Abschnitte und Punkte einer Sitzung in einem Aufruf. Nicht genannte Abschnitte behalten ihren Platz. Ein Punkt unter einem anderen Abschnitt wandert dorthin, nicht genannte Punkte bleiben, wo sie sind; vertrauliche Punkte, die der Aufrufer nicht sieht, bewegen sich so nie.

**Brechende Änderung (#1285):** `sections` und `items` heißen `section_ids` und `item_ids`.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeMeetingOrderInput`](modelle.md#committeemeetingorderinput)
- **Antwort `200`:** [`CommitteeMeetingOut`](modelle.md#committeemeetingout) in der neuen Reihenfolge
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für eine Id, die kein Abschnitt oder sichtbarer Punkt der Sitzung ist, `409`, wenn das Protokoll geschlossen ist, `422` bei einer Id, die doppelt vorkommt. `errors` nennt die Liste mit der doppelten Id (`section_ids` oder `item_ids`).

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/carry-over

Listet die offenen Punkte der vorigen Sitzung, die sich übernehmen lassen. Die vorige Sitzung ist die letzte frühere, die nicht abgesagt ist. Punkte, die schon auf dieser Tagesordnung stehen (übernommen oder aus ihrem Thema eingeplant), fehlen. Vertrauliche Punkte erscheinen nur mit `ausschuss.vertraulich`.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** Liste von [`CommitteeCarryOverOut`](modelle.md#committeecarryoverout) in der Reihenfolge der vorigen Tagesordnung; leer ohne vorige Sitzung
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` für eine unbekannte oder fremde Sitzung.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/carry-over

Übernimmt gewählte offene Punkte der vorigen Sitzung. Jeder neue Punkt landet im Abschnitt derselben Rubrik (ein Abschnitt wird ergänzt, wenn es keinen gibt) und verweist auf dasselbe Thema, damit er nicht erneut angeboten wird.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeCarryOverInput`](modelle.md#committeecarryoverinput)
- **Antwort `201`:** Liste von [`CommitteeItemOut`](modelle.md#committeeitemout) in der Reihenfolge der Ids
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für eine unbekannte oder fremde Sitzung, `409`, wenn das Protokoll geschlossen ist, `422` für eine Id, die kein Kandidat ist (unbekannt, schon übernommen oder vertraulich für den Aufrufer, nicht zu unterscheiden) oder doppelt vorkommt.

### PUT /api/v1/g/{slug}/committee/meetings/{meeting_id}/attendance/me

Beantwortet die Einladung für sich selbst: kommt, kommt online oder entschuldigt. Der Aufrufer muss am Tag der Sitzung zum Ausschuss gehören (wie beim Anlegen der Sitzung) oder schon auf der Liste stehen; sein Eintrag in der Teilnahme erhält den Status.

- **Rolle:** Mitglied mit `ausschuss.lesen`; ein App-Admin ohne Mitgliedschaft in der Gruppe bekommt `404`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeOwnAttendanceInput`](modelle.md#committeeownattendanceinput)
- **Antwort `200`:** [`CommitteeAttendanceOut`](modelle.md#committeeattendanceout)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` für eine unbekannte oder fremde Sitzung, `409`, wenn das Protokoll geschlossen oder die Sitzung nicht `planned` oder `running` ist (`closed`), `422` bei einem anderen Status als `present`, `online` oder `excused`, und wenn der Aufrufer am Tag nicht zum Ausschuss gehört und nicht auf der Liste steht.

### PUT /api/v1/g/{slug}/committee/meetings/{meeting_id}/attendances

Ersetzt die ganze Teilnehmerliste einer Sitzung: Mitglieder und Gäste (freier Name) mit ihrem Status. Wer nicht in der Liste steht, wird entfernt, Gäste also durch Weglassen. Jede Änderung steht im Verlauf der Sitzung.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeAttendancesInput`](modelle.md#committeeattendancesinput), höchstens 200 Einträge
- **Antwort `200`:** Liste von [`CommitteeAttendanceOut`](modelle.md#committeeattendanceout) in der gesendeten Reihenfolge
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für eine unbekannte oder fremde Sitzung (auch bei ausgeschaltetem Modul), `409`, wenn das Protokoll geschlossen ist, `422`, wenn eine Person doppelt vorkommt, ein Eintrag weder `membership_id` noch `name` hat oder ein Mitglied zu einer anderen Gruppe gehört. `errors` nennt das Feld mit seiner Stelle in der Liste (`entries.1.membership_id`).

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/status

Setzt das Protokoll auf einen anderen Status. Erlaubt sind `planned` nach `running` nach `review` nach `final`, zurück von `running` nach `planned` und von `review` nach `running`, sowie `signing` oder `final` nach `review` (Wieder öffnen). Eine übernommene Sitzung (`imported`) beginnt in `review`; `planned`, `running` und `final` antworten für sie mit `409`, sie wird mit `import-close` abgeschlossen. Der Abschluss (`review` nach `final`) schreibt den Schnappschuss des Protokolls, sperrt die Sitzung und legt auf Wunsch die nächste Sitzung an, alles in einer Transaktion. Der Abschluss führt nach `signing` (#756), wenn in der Sitzung eine Person für eine Unterschriftszeile (`chair`, `minutes`) eingetragen ist: Das Protokoll ist dann geschlossen und wartet auf die Unterschriften ([`POST …/signatures`](#post-apiv1gslugcommitteemeetingsmeeting_idsignatures)), nach der letzten wird es `final`. Ohne eingetragene Person führt der Abschluss wie bisher direkt nach `final`. Wieder öffnen (aus `signing` oder `final`) lässt alle Unterschriften verfallen; die bisherige Fassung bleibt unter `…/versions` lesbar.

- **Rolle:** Mitglied mit `ausschuss.schreiben`; Abschluss und Wieder öffnen brauchen zusätzlich `ausschuss.freigeben`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeStatusInput`](modelle.md#committeestatusinput). Pflicht ist `status`; `reason` ist beim Wieder öffnen Pflicht, `next_meeting` nur beim Abschluss erlaubt.
- **Antwort `200`:** [`CommitteeMeetingOut`](modelle.md#committeemeetingout) mit dem neuen `status`; beim Abschluss `signing` oder `final`, je nachdem, ob eine Unterschrift verlangt wird
- **Fehler:** `403` immer für einen Aufruf über den MCP-Server (KI-Assistent), wenn der Schritt `final` oder `signing` ist oder die Sitzung abgeschlossen ist (#602: ein Assistent schließt, unterzeichnet und öffnet Protokolle nicht), `403` für Abschluss oder Wieder öffnen ohne `ausschuss.freigeben` oder ohne `ausschuss.schreiben`, `404` für eine unbekannte oder fremde Sitzung und für eine Vorlage einer anderen Gruppe in `next_meeting`, `422` für einen Schritt, den es nicht gibt (etwa `planned` nach `review`), den Schritt `final` bei einer übernommenen Sitzung (dafür gilt `import-close`), ein Wieder öffnen ohne `reason`, `next_meeting` bei einem anderen Schritt als dem Abschluss oder eine nächste Sitzung, die nicht nach dem Tag dieser Sitzung liegt.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/signatures

Liest, wer das Protokoll unterschreiben muss, wer es getan hat und welche Unterschriften verfallen sind (#756). `required` nennt die Zeilen, für die in der Sitzung eine Person eingetragen ist (`chair`, `minutes`), in der Reihenfolge der Unterschriftszeilen, mit `can_sign` für den Aufrufer. `snapshot_sha256` ist die Prüfsumme des gespeicherten Schnappschusses; genau sie sendet eine Unterschrift mit. `signatures` sind die gültigen, `revoked` die verfallenen Unterschriften früherer Fassungen (die zuletzt verfallene zuerst); `revoked` ist für einen Aufrufer ohne `ausschuss.lesen` (nur `ausschuss.eigene`) leer. `drawing` ist nur bei der eigenen Unterschrift des Aufrufers gesetzt (eigenes Konto als Unterzeichnender, oder die am eigenen Gerät geleistete), sonst `null`, und über den MCP-Server immer `null`; die Zeichnung anderer steht nur im PDF, auf der Prüfseite und im Gruppen- und Kontoexport (Umzug). `sign_without_drawing` sagt, ob die Gruppe eine Bestätigung ohne Zeichnung (`kind: confirmed`) erlaubt (#1352), dafür braucht die App `GET …/signing-settings` nicht. `confidential_left_out: true` heißt, dass das Protokoll vertrauliche Punkte enthält, die der Aufrufer ohne `ausschuss.vertraulich` nicht bekommt (#1360): Die App weist vor der Unterschrift darauf hin wie die Seite „Protokoll unterzeichnen“. Wie viele und welche es sind, sagt die API nicht; über den MCP-Server steht das Feld ebenso da. Den Text zum Unterschreiben liefert [`GET …/minutes`](#get-apiv1gslugcommitteemeetingsmeeting_idminutes). Das Protokoll muss `signing` oder `final` sein.

- **Rolle:** Mitglied mit `ausschuss.lesen`, oder eine Person, von der eine Unterschrift verlangt wird (auch mit `ausschuss.eigene` allein), einschließlich der Protokollführung, die für eine Person ohne Konto am Gerät unterschreibt. **Modul:** `ausschuss`.
- **Antwort `200`:** [`CommitteeSignaturesOut`](modelle.md#committeesignaturesout)
- **Fehler:** `404` für eine unbekannte oder fremde Sitzung, für einen Aufrufer ohne `ausschuss.lesen`, der nicht als Unterzeichnender betroffen ist, für ein Protokoll, das nicht `signing` oder `final` ist (wie im Web), und bei ausgeschaltetem Modul.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/signatures

Gibt die eigene Unterschrift unter das Protokoll (#756). Unterschreiben kann nur die eingetragene Person, angemeldet mit dem eigenen Konto. Eine Person ohne Konto (Name als Freitext) unterschreibt am Gerät der Protokollführung, die angemeldet ist; die Unterschrift trägt dann `on_device_name`. Die Gruppe kann das ausschalten und `confirmed` ohne Zeichnung erlauben ([`GET …/signing-settings`](#get-apiv1gslugcommitteesigning-settings)). Nach der letzten fehlenden Unterschrift wechselt das Protokoll von `signing` nach `final`.

- **Rolle:** wie bei `GET …/signatures`; unterschrieben wird immer nur für sich selbst. **Modul:** `ausschuss`.
- **Body:** [`CommitteeSignInput`](modelle.md#committeesigninput)
- **Antwort `201`:** [`CommitteeSignaturesOut`](modelle.md#committeesignaturesout) nach dieser Unterschrift
- **Fehler:** `403` für die Zeile einer anderen Person (außer die Protokollführung am Gerät, wo die Gruppe es erlaubt) und immer für einen Aufruf über den MCP-Server (ein KI-Assistent unterschreibt nie), `404` für eine unbekannte oder fremde Sitzung, einen unbeteiligten Aufrufer, ein Protokoll, das nicht `signing` oder `final` ist (etwa in `review`, dort also `404` statt `409`), und bei ausgeschaltetem Modul, `409`, wenn das Protokoll nicht mehr im Status `signing` steht (also `final`), die Zeile schon unterschrieben ist oder `snapshot_sha256` nicht die Prüfsumme des gespeicherten Schnappschusses ist (das Protokoll hat sich geändert, die aktuelle Fassung ansehen), `422` bei einer Zeichnung, die kein einfacher Pfad ist (erlaubt sind nur die Befehle `M L C Q Z` mit Zahlen, höchstens 40000 Zeichen), bei fehlender Zeichnung für `drawn`, bei einer Zeichnung für `confirmed`, bei `confirmed`, wenn die Gruppe es nicht erlaubt, und bei einer Rolle ohne Unterschriftszeile.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/verify

Prüft die bei den Unterschriften gespeicherten Prüfsummen gegen den Schnappschuss, wie er jetzt gespeichert ist (#756). `matches` je Signatur ist nur `true`, wenn der Schnappschuss passt und zusätzlich die Prüfsumme über die eigenen Felder der Unterschrift (Rolle, Person, Konto, Gerät, Art, Zeichnung, Zeitpunkt) noch stimmt; `ok` folgt daraus. Verlässt die Person später die Gruppe oder wird ihr Konto gelöscht, bleibt ihre Unterschrift gültig (#1086). Eine Änderung des Schnappschusses oder einer Unterschrift in der Datenbank zeigt sich als `ok: false` und `matches: false`.

- **Rolle:** wie bei `GET …/signatures`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`CommitteeVerifyOut`](modelle.md#committeeverifyout)
- **Fehler:** `404` wie bei `GET …/signatures`, auch für ein Protokoll, das nicht `signing` oder `final` ist.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/versions

Listet die früheren geschlossenen Fassungen eines wieder geöffneten Protokolls (#756), die neueste Wiedereröffnung zuerst, je mit ihren verfallenen Unterschriften. Die Unterschriften gehören über eine feste Verknüpfung zu genau einer Fassung: Wurde ein Protokoll mehrfach mit unverändertem Text abgeschlossen und wieder geöffnet, bleiben die Fassungen und ihre Unterschriften getrennt. `drawing` ist nur bei der eigenen Unterschrift des Aufrufers gesetzt, sonst `null`, über den MCP-Server immer `null`.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** Liste von [`CommitteeMeetingVersionOut`](modelle.md#committeemeetingversionout); leer, solange das Protokoll nie wieder geöffnet wurde
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` für eine unbekannte oder fremde Sitzung oder ein ausgeschaltetes Modul.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/versions/{meeting_version_id}/minutes

Liest eine frühere Fassung des Protokolls, wie sie damals war (#756). Die Antwort hat das Layout von `GET …/minutes`, im Kopf steht `status: superseded`, `imported` ist `false`, `finalised_at` und `snapshot_sha256` stammen aus der Fassung. Vertrauliche Einträge fehlen ohne `ausschuss.vertraulich`, auch solche, die erst später vertraulich wurden (#1087), verknüpfte Projekte behalten ohne `organisation.lesen` weder Titel noch Stand (wie in `GET …/minutes`).

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`CommitteeMinutesOut`](modelle.md#committeeminutesout)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` für eine unbekannte oder fremde Sitzung, für eine Fassung einer anderen Sitzung und bei ausgeschaltetem Modul.

### GET /api/v1/g/{slug}/committee/signing-settings

Liest, was die Gruppe beim Unterschreiben erlaubt (#756). Solange nichts gesetzt wurde, gelten die Standardwerte (`sign_without_drawing: false`, `sign_on_device: true`).

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`CommitteeSigningSettingsBody`](modelle.md#committeesigningsettingsbody)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` bei ausgeschaltetem Modul.

### PUT /api/v1/g/{slug}/committee/signing-settings

Setzt die Einstellungen der Gruppe zum Unterschreiben (#756); der Body ersetzt alle Einstellungen.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeSigningSettingsBody`](modelle.md#committeesigningsettingsbody)
- **Antwort `200`:** [`CommitteeSigningSettingsBody`](modelle.md#committeesigningsettingsbody) wie gespeichert
- **Fehler:** `403` ohne `ausschuss.vorlagen` und immer für einen Aufruf über den MCP-Server (KI-Assistent, #602: was beim Unterschreiben erlaubt ist, entscheidet eine Person), `404` bei ausgeschaltetem Modul, `422` bei einem Wert, der kein Wahrheitswert ist.

### GET /api/v1/g/{slug}/committee/reminder-settings

Liest, ob und wann die Zuständigen der Themen vor einer Sitzung eine Erinnerung per E-Mail bekommen (#842). Solange nichts gesetzt wurde, gelten die Standardwerte (`enabled: false`, `days_before: 3`, `hour: 18`). Die Mail braucht das E-Mail-Relais der Instanz (`SMTP_HOST`).

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`CommitteeReminderSettingsBody`](modelle.md#committeeremindersettingsbody)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` bei ausgeschaltetem Modul.

### PUT /api/v1/g/{slug}/committee/reminder-settings

Setzt die Einstellungen der Erinnerung (#842); der Body ersetzt alle Einstellungen. Die Erinnerung geht ab `days_before` Tagen vor dem Sitzungstag um `hour` Uhr (Ortszeit der Instanz) an jede Person, die für ein Thema der Tagesordnung zuständig ist (Thema und Rubrik zusammen), einmal je Sitzung und Person. Wird die Sitzung auf einen anderen Tag verschoben oder nach einer Absage wieder angesetzt, geht sie noch einmal raus (#1089). Vertrauliche Punkte und Themen erscheinen nur bei Personen mit `ausschuss.vertraulich`.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeReminderSettingsBody`](modelle.md#committeeremindersettingsbody)
- **Antwort `200`:** [`CommitteeReminderSettingsBody`](modelle.md#committeeremindersettingsbody) wie gespeichert
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` bei ausgeschaltetem Modul, `422` bei `days_before` außerhalb 1 bis 14, `hour` außerhalb 0 bis 23 oder einem Wert, der kein Wahrheitswert ist.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/checks

Listet die Hinweise vor dem Abschluss. Sie sperren nie: `items_without_result` (Punkte ohne Ergebnis, ausgenommen verschobene), `tasks_without_person` (offene Aufgaben ohne Person) und `no_next_meeting` (keine spätere Sitzung geplant). Vertrauliche Punkte und ihre Aufgaben zählen nur mit `ausschuss.vertraulich`, die Liste verrät sie sonst nicht.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** Liste von [`CommitteeCheckOut`](modelle.md#committeecheckout); leer, wenn alles in Ordnung ist
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` für eine unbekannte oder fremde Sitzung.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/minutes

Liest das Protokoll in einem Stück für die App oder einen Assistenten. `meeting.quorum` und `meeting.rules` zeigen Beschlussfähigkeit und Regeln, je Beschluss stehen `majority`, `casting_vote` und `quorate` (#754); in vor #754 abgeschlossenen Protokollen sind sie `null`. Der Schnappschuss hat die Version 6. `birthdays` ist nach dem Abschluss leer (#1112), gefüllt nur vor dem Abschluss und in Protokollen, die vor dem 23.12.2026 abgeschlossen wurden. Eine abgeschlossene Sitzung (`signing`, `final`) antwortet aus ihrem Schnappschuss, spätere Änderungen von Namen, Rubriken oder Terminen erscheinen nicht. Jede andere liefert dasselbe Layout aus den Live-Daten. Vertrauliche Punkte, Beschlüsse, Aufgaben und Verknüpfungen fehlen ohne `ausschuss.vertraulich`; die Nummern der Punkte zählen nur die sichtbaren, ohne Lücke. Für eine Mitgliederversammlung (#755) stehen `meeting.kind`, `meeting.assembly` (Fristen, Tag der Einladung, Anwesende), je Beschluss `kind`, `discharge_body` und `announced` sowie die Wahlergebnisse in `elections` im Protokoll; in früher abgeschlossenen Protokollen sind sie `null` bzw. leer. Verknüpfte Projekte (#772) stehen in `links` (Punkte) und `decision_links` (Beschlüsse, neu in Version 6; in früheren Schnappschüssen leer); ohne `organisation.lesen` ist `ref_id` `null` und `label` `Verknüpftes Projekt`, und `status_snapshot` fehlt. Im Sync-Abruf stehen `links` und `decision_links` wie hier, ohne `organisation.lesen` geschwärzt. `deferred_topics` und `wanted_topics` werden gegen den heutigen Stand der Themen geprüft (#795): ein seitdem gelöschtes Thema fehlt, ein seitdem vertrauliches ohne `ausschuss.vertraulich` (gilt auch für `…/versions/{id}/minutes`).

Wer unterschreiben muss, liest das geschlossene Protokoll (`signing`, `final`) seit 27.12.2026 (#1352) auch ohne `ausschuss.lesen`, in der Fassung, die auch die Seite „Protokoll unterzeichnen“ zeigt: Kopf, Anwesenheit, Punkte, Beschlüsse, Aufgaben und Wahlen, mit derselben `snapshot_sha256` wie in [`GET …/signatures`](#get-apiv1gslugcommitteemeetingsmeeting_idsignatures). `appointments`, `birthdays`, `links`, `decision_links`, `deferred_topics` und `wanted_topics` sind für diese Person leer, ebenso `meeting.online_url`, `note` der Aufgaben und bei einer Mitgliederversammlung die Namen in `attendance` (die Zahlen stehen in `meeting.assembly`).

- **Rolle:** Mitglied mit `ausschuss.lesen`, oder bei einem geschlossenen Protokoll eine Person, von der eine Unterschrift verlangt wird (wie bei `GET …/signatures`, auch mit `ausschuss.eigene` allein). **Modul:** `ausschuss`.
- **Antwort `200`:** [`CommitteeMinutesOut`](modelle.md#committeeminutesout)
- **Fehler:** `403` ohne `ausschuss.lesen`, wenn der Aufrufer dieses Protokoll nicht unterzeichnen muss oder es nicht geschlossen ist (auch für eine unbekannte oder fremde Sitzung), `404` mit `ausschuss.lesen` für eine unbekannte oder fremde Sitzung.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/agenda.pdf

Druckt die Tagesordnung der Sitzung als PDF (#599). Die Antwort ist die Datei (`application/pdf`), `Content-Disposition: inline` mit dem Dateinamen `2027_05_12_Ausschusssitzung.pdf` (Datum der Sitzung); die Fassung ohne Vertrauliches heißt `2027_05_12_Ausschusssitzung_ohne_Vertrauliches.pdf`. Die Fassung ohne Vertrauliches lässt vertrauliche Punkte samt Aufgaben, Beschlüssen und Dokumenten weg, die Nummerierung der Punkte bleibt ohne Lücke. „Eingeladen“ nennt die Personen der Teilnahmeliste, also ohne Kassenprüfer, solange niemand sie dort ergänzt; ohne Liste die Mitglieder des Ausschusses am Tag der Sitzung (#1452). Die Sprache des PDFs folgt der Anfrage (`Accept-Language`).

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Parameter (Query):**

  | Name | Typ | Standard | Bedeutung |
  |---|---|---|---|
  | `confidential` | Wahrheitswert | `false` | Vollfassung mit vertraulichen Punkten; braucht `ausschuss.vertraulich` |
  | `hide_empty` | Wahrheitswert | `false` | Rubriken ohne Inhalt weglassen |
  | `omit_preparation` | Wahrheitswert | `false` | Vorbereitung der Punkte weglassen |
  | `signature_lines` | Wahrheitswert | `false` | bei der Tagesordnung ohne Wirkung |

- **Antwort `200`:** `application/pdf`
- **Fehler:** `403` ohne `ausschuss.lesen` oder bei `confidential=true` ohne `ausschuss.vertraulich`, `404` für eine unbekannte oder fremde Sitzung oder ein ausgeschaltetes Modul, `429` beim Rate-Limit `committee_pdf` (30 je 60 Sekunden und Benutzer, gemeinsam mit dem Protokoll-PDF und der Weboberfläche).

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/minutes.pdf

Druckt das Protokoll der Sitzung als PDF (#599). Antwort, Dateiname, Fassung ohne Vertrauliches und Sprache wie bei `agenda.pdf`. Solange die Sitzung nicht den Status `final` hat, trägt jede Seite das Wasserzeichen „Entwurf“.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Parameter (Query):** `confidential` (Standard `false`, Vollfassung, braucht `ausschuss.vertraulich`), `hide_empty` (Rubriken ohne Inhalt weglassen), `omit_preparation` (Vorbereitung weglassen) und `signature_lines` (Standard `false`, fügt Unterschriftszeilen für Leitung und Protokollführung hinzu).
- **Antwort `200`:** `application/pdf`
- **Fehler:** wie bei `agenda.pdf`.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/assembly

Liest die Vorbereitung einer Mitgliederversammlung (#755): die Fristen mit Warnungen (`assembly`), was am Sitzungstag zu wählen ist (`elections_due`: Plätze, deren Amtszeit endet, und fehlende Plätze) und die bisher erfassten Wahlergebnisse (`elections`). Die Warnungen sperren nichts. Die Anträge in `assembly.timeline.motions` enthalten vertrauliche Themen nur mit `ausschuss.vertraulich`.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`AssemblyOut`](modelle.md#assemblyout)
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für eine unbekannte oder fremde Sitzung und bei ausgeschaltetem Modul, `422` für eine Ausschusssitzung (`kind` `committee`).

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/invitation

Liest die Einladung zu einer Mitgliederversammlung (#971) als Daten und als fertigen Text: Tag, Zeit, Ort, Form der Bekanntmachung, Frist für Anträge, die Tagesordnung mit den Titeln der Punkte und die angekündigten Satzungsänderungen. `text` ist derselbe Text wie auf der Seite und in der Textdatei, für das Amtsblatt oder die Website. Vertrauliche Punkte und Vorbereitungstexte stehen nie darin.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`AssemblyInvitationOut`](modelle.md#assemblyinvitationout)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` für eine unbekannte oder fremde Sitzung, für eine Ausschusssitzung und bei ausgeschaltetem Modul.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/invitation.pdf

Druckt die Einladung zu einer Mitgliederversammlung auf dem Briefkopf der Gruppe als PDF (#971). Die Antwort ist die Datei (`application/pdf`), der Dateiname steht in `filename` der Einladung. Die Sprache folgt der Anfrage (`Accept-Language`).

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** `application/pdf`
- **Fehler:** wie bei `…/invitation`; dazu `429` beim Rate-Limit `committee_pdf` (gemeinsam mit den anderen PDFs des Ausschusses und der Weboberfläche).

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/elections

Listet die Wahlergebnisse einer Sitzung in ihrer Reihenfolge.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Antwort `200`:** Liste von [`ElectionOut`](modelle.md#electionout)
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für eine unbekannte oder fremde Sitzung.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/elections

Hält das Ergebnis einer Wahl fest. `office_id` nennt ein Amt der Gruppe; ohne Amt steht `office_name` als Name. `seat_id` ist der Platz der Vorgängerin oder des Vorgängers, den die Wahl ablöst. Je Wahl wird höchstens eine Person als gewählt (`elected`) markiert; Kandidaten sind Mitglieder (`membership_id`) oder freie Namen (`name`).

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`ElectionInput`](modelle.md#electioninput)
- **Antwort `201`:** [`ElectionOut`](modelle.md#electionout)
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für eine unbekannte oder fremde Sitzung und für ein Amt, einen Platz oder ein Mitglied einer anderen Gruppe, `409` bei abgeschlossenem Protokoll, `422` für eine Ausschusssitzung oder eine verletzte Regel (die Meldung nennt sie). `errors` nennt bei einer Kandidatur ihre Stelle in der Liste (`candidates.1.membership_id`).

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/elections/prepare

Legt für jeden Platz und jedes fehlende Amt, das die Sitzung zu wählen hat (`elections_due`), eine leere Ergebniszeile an. Idempotent: Wer schon eine Zeile hat, bekommt keine zweite.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Antwort `200`:** Liste von [`ElectionOut`](modelle.md#electionout), nur die jetzt angelegten Zeilen (leer, wenn nichts fehlt)
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für eine unbekannte oder fremde Sitzung, `409` bei abgeschlossenem Protokoll, `422` für eine Ausschusssitzung.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/elections/{election_id}

Liest ein Wahlergebnis.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`ElectionOut`](modelle.md#electionout)
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für eine unbekannte Wahl, eine Wahl einer anderen Sitzung oder Gruppe.

### PATCH /api/v1/g/{slug}/committee/meetings/{meeting_id}/elections/{election_id}

Ändert ein Wahlergebnis, das noch nicht übernommen ist; nur gesendete Felder ändern sich, `candidates` ersetzt die ganze Liste.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`ElectionPatch`](modelle.md#electionpatch)
- **Antwort `200`:** [`ElectionOut`](modelle.md#electionout)
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für eine unbekannte oder fremde Wahl und für ein Amt, einen Platz oder ein Mitglied einer anderen Gruppe, `409` bei abgeschlossenem Protokoll, `422` für ein übernommenes Ergebnis (`adopted`) oder eine verletzte Regel.

### DELETE /api/v1/g/{slug}/committee/meetings/{meeting_id}/elections/{election_id}

Löscht ein Wahlergebnis, das noch nicht übernommen ist.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Antwort `204`:** leer
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für eine unbekannte oder fremde Wahl, `409` bei abgeschlossenem Protokoll, `422` für ein übernommenes Ergebnis.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/elections/{election_id}/adopt

Übernimmt ein angenommenes Ergebnis in die Besetzung der Ämter: Es entsteht ein Platz (`adopted_seat_id`), der den Platz der Vorgängerin oder des Vorgängers ablöst. Idempotent: Ein schon übernommenes Ergebnis gibt denselben Platz zurück. Ein KI-Assistent über den MCP-Server darf das nicht, eine Person macht es in Tutti.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`ElectionOut`](modelle.md#electionout) mit `adopted` `true`
- **Fehler:** `403` ohne `ausschuss.vorlagen` und für einen Aufruf über den MCP-Server, `404` für eine unbekannte oder fremde Sitzung oder Wahl, `422`, wenn die Sitzung noch nicht stattgefunden hat, niemand gewählt ist, die gewählte Person nicht angenommen hat (`accepted` nicht `true`), der Platz inzwischen gelöscht wurde oder die Amtszeit in einem Jahr begänne, das nicht gemeint sein kann (#1183, etwa weil der Tag der Sitzung früher mit einem Tippfehler gespeichert wurde). Dann hilft `term_starts_on` der Wahl.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/documents

Listet die Dokumente, Fotos und Links einer Sitzung und ihrer Punkte (#599), nach Anlage. Dokumente vertraulicher Punkte fehlen ohne `ausschuss.vertraulich` in der Liste.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** Liste von [`CommitteeDocumentOut`](modelle.md#committeedocumentout)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` für eine unbekannte oder fremde Sitzung oder ein ausgeschaltetes Modul.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/documents

Legt ein Dokument, Foto oder einen Link an der Sitzung oder an einem ihrer Punkte an. Genau eines von `file` und `url` ist zu senden. Ein Foto wird aufgerichtet und ohne Metadaten neu geschrieben (HEIC wird zu JPEG), ein Dokument ist ein PDF oder ein Bild. Der Upload zählt zum Speicher des Kontos.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** `multipart/form-data`

  | Feld | Typ | Pflicht | Bedeutung |
  |---|---|---|---|
  | `file` | Datei | eines von `file`, `url` | Höchstens `MAX_UPLOAD_MB` des Servers. Der Server prüft den Inhalt, nicht den Namen |
  | `kind` | `photo` oder `document` | nein | [`AttachmentKind`](modelle.md#attachmentkind), Standard `document`, gilt nur für eine Datei |
  | `url` | Text | eines von `file`, `url` | Adresse eines Links, `http` oder `https` |
  | `title` | Text | nein | Titel statt des Dateinamens oder der Adresse, höchstens 200 Zeichen |
  | `item_id` | UUID | nein | Punkt derselben Sitzung, zu dem das Dokument gehört; ohne: die Sitzung selbst |

- **Antwort `201`:** [`CommitteeDocumentOut`](modelle.md#committeedocumentout)
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für eine unbekannte oder fremde Sitzung und für einen Punkt einer anderen Gruppe oder einen vertraulichen ohne `ausschuss.vertraulich`, `409` für eine abgeschlossene Sitzung (`signing`, `final`) und mit Fehlercode `quota_exceeded` (Speicher des Kontos voll, siehe [README, Fehler](README.md#fehler)), `422` bei falscher Datei (Typ, Inhalt, Größe), ungültigem Link, einem Punkt einer anderen Sitzung, zu vielen Dokumenten oder wenn beide oder keines von `file` und `url` gesendet werden, `429` beim Limit „upload“. `errors` nennt das Feld, bei einem Punkt einer anderen Sitzung `item_id`.

### GET /api/v1/g/{slug}/committee/documents/{committee_document_id}

Liest die Angaben zu einem Dokument.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`CommitteeDocumentOut`](modelle.md#committeedocumentout)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` für ein unbekanntes oder fremdes Dokument und für eines eines vertraulichen Punkts ohne `ausschuss.vertraulich`.

### DELETE /api/v1/g/{slug}/committee/documents/{committee_document_id}

Löscht ein Dokument oder einen Link mit Datei und Vorschau. Der Speicher des Kontos wird frei.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Antwort `204`:** leer
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` wie beim Lesen, `409` bei abgeschlossener Sitzung.

### GET /api/v1/g/{slug}/committee/documents/{committee_document_id}/file

Lädt die Datei eines Dokuments. Die Route beantwortet `Range` mit `206`, die Antwort darf einen Tag lang privat zwischengespeichert werden (`Cache-Control: private, max-age=86400`).

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200` oder `206`:** die Datei mit `Content-Type` und Dateinamen
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` wie beim Lesen, für einen Link (er hat keine Datei) oder wenn die Datei fehlt.

### GET /api/v1/g/{slug}/committee/documents/{committee_document_id}/preview

Lädt die JPEG-Vorschau eines Dokuments (`inline`), nur da, wenn `preview_path` in [`CommitteeDocumentOut`](modelle.md#committeedocumentout) gesetzt ist. Beantwortet ebenfalls `Range`.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200` oder `206`:** `image/jpeg`
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` wie beim Lesen oder ohne Vorschau.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/recipients

Nennt, was ein Versand verschicken würde, und wer es bekommen kann: die Personen der Besetzung mit E-Mail-Adresse, die das Protokoll lesen dürfen. Die Tagesordnung geht an die Besetzung am Tag der Sitzung, das Protokoll an die heutige (#1088). `in_committee` sagt, wer davon zum Ausschuss gehört; nur diese sollte eine App vorauswählen (#1452). Adressen nennt die Antwort nie.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`CommitteeRecipientsOut`](modelle.md#committeerecipientsout)
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für eine unbekannte oder fremde Sitzung, `409` mit Fehlercode `mail_not_configured`, solange kein Mailserver eingerichtet ist.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/send

Verschickt die Tagesordnung (vor und während der Sitzung) oder das Protokoll (danach) per E-Mail, je Person eine Mail. Beschlüsse stehen mit ihrem Ergebnis darin, nach dem Abschluss auch mit ihrer Nummer. Vertrauliche Punkte stehen nie in der Mail oder im PDF-Anhang, auch nicht mit `ausschuss.vertraulich`. Die Sitzung bekommt einen Verlaufseintrag `sent` mit dem Namen des Absenders, dem Zeitpunkt und den Namen der Empfänger, nie mit Adressen.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeSendInput`](modelle.md#committeesendinput)
- **Antwort `200`:** [`CommitteeSendOut`](modelle.md#committeesendout)
- **Fehler:** `403` immer für einen Aufruf über den MCP-Server (KI-Assistent; #602: ein Assistent sendet nichts an den Ausschuss), `403` ohne `ausschuss.schreiben`, `404` für eine unbekannte oder fremde Sitzung, `409` mit Fehlercode `mail_not_configured`, solange kein Mailserver eingerichtet ist, `409` mit `conflict` für eine abgesagte Sitzung, `422` für eine Person, die kein Empfänger ist, `502`, wenn der Mailserver keine der Mails angenommen hat, `429` beim Rate-Limit `committee_mail` (10 je Stunde und Benutzer, gemeinsam mit der Weboberfläche, `Retry-After` nennt die Sekunden).

### GET /api/v1/g/{slug}/committee/appointments

Listet die Termine und Einladungen des Ausschusses nach erstem Tag und Uhrzeit (#596). Termine über mehrere Tage und über den Jahreswechsel gehören dazu. `hints` vergleichen die Termine dieser Antwort miteinander: `overlap` (gleicher Tag, Zeiten überschneiden sich oder fehlen) und `same_weekend`. Das Projekt (`project`) nennt nur, wer auch `organisation.lesen` hat, sonst ist es `null`.

**Brechende Änderung (#1275):** `from` und `to` heißen `starts_on` und `ends_on`.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Parameter:** `status` (Text, nein): nur dieser Status, siehe [`AppointmentStatus`](modelle.md#appointmentstatus). `starts_on` (Datum, nein): nur Termine, die an diesem Tag oder später noch laufen. `ends_on` (Datum, nein): nur Termine, die an diesem Tag oder früher beginnen.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`CommitteeAppointmentPage`](modelle.md#committeeappointmentpage)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` bei ausgeschaltetem Modul oder fremder Gruppe, `422` bei einem ungültigen Parameter.

### POST /api/v1/g/{slug}/committee/appointments

Legt einen eigenen Termin oder eine Einladung an. Termine haben keine `version`: Die letzte Änderung gewinnt.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeAppointmentInput`](modelle.md#committeeappointmentinput)
- **Antwort `201`:** [`CommitteeAppointmentOut`](modelle.md#committeeappointmentout)
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` bei ausgeschaltetem Modul, `422` bei einer verletzten Regel mit deutscher Meldung: ein eigener Termin, der nicht `accepted` oder `cancelled` ist, ein Ende vor dem Beginn, `reply_sent` bei einem eigenen Termin oder einer Einladung ohne Entscheidung, ein `project_id`, das es in der Gruppe nicht gibt oder ohne `organisation.lesen` verknüpft wird.

### PATCH /api/v1/g/{slug}/committee/appointments/{appointment_id}

Ändert einen Termin; nur gesendete Felder ändern sich. Die Herkunft (`origin`) lässt sich nicht ändern. Ein Statuswechsel setzt `reply_sent` zurück, außer es wird mitgesendet. Eine zugesagte Einladung erscheint ohne weiteren Schritt unter den kommenden Terminen. `null` leert die optionalen Felder; `title`, `starts_on` und `reply_sent` nehmen kein `null`. `project_id` auf `null` entfernt das Projekt, ein Projekt setzen braucht `organisation.lesen`. Ohne `organisation.lesen` bleibt die Verknüpfung unverändert, ein gesendetes `project_id` wird still ignoriert.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeAppointmentPatch`](modelle.md#committeeappointmentpatch)
- **Antwort `200`:** [`CommitteeAppointmentOut`](modelle.md#committeeappointmentout)
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für einen unbekannten oder fremden Termin, `422` bei einer verletzten Regel oder `null` in einem Feld, das nicht leer sein darf (die Meldung nennt die Felder).

### DELETE /api/v1/g/{slug}/committee/appointments/{appointment_id}

Löscht einen Termin. Abgeschlossene Protokolle behalten ihn in ihrem Schnappschuss.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für einen unbekannten oder fremden Termin.

### GET /api/v1/g/{slug}/committee/birthdays

Listet die Geburtstage nach Tag und Name (#596). Ein Geburtstag ist ein einzelner Tag ohne Geburtsjahr; das Alter ist eine freie Angabe. Geburtstage haben keinen eigenen Verlauf; das Änderungsprotokoll der Gruppe sagt nur, dass einer eingetragen, geändert oder gelöscht wurde, ohne Namen. Ein Geburtstag verfällt ein Jahr nach seinem Tag und wird dann gelöscht.

**Brechende Änderung (#1275):** Die Liste kommt seitenweise, `from` und `to` heißen `starts_on` und `ends_on`.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Parameter:** `starts_on` (Datum, nein): nur dieser Tag oder später. `ends_on` (Datum, nein): nur dieser Tag oder früher.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`CommitteeBirthdayPage`](modelle.md#committeebirthdaypage)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` bei ausgeschaltetem Modul oder fremder Gruppe, `422` bei einem ungültigen Parameter.

### POST /api/v1/g/{slug}/committee/birthdays

Legt einen Geburtstag an. Er hat keine `version`: Die letzte Änderung gewinnt.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeBirthdayInput`](modelle.md#committeebirthdayinput)
- **Antwort `201`:** [`CommitteeBirthdayOut`](modelle.md#committeebirthdayout)
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` bei ausgeschaltetem Modul, `422` bei einer verletzten Regel: unbekannte `member_kind`, Alter außerhalb von 0 bis 150, ungültiger `gift_amount` (negativ oder zu groß).

### GET /api/v1/g/{slug}/committee/birthdays/register

Listet die runden Geburtstage der Mitgliederkartei, die der Ausschuss übernehmen kann (#960, #721): nur Mitglieder mit der Einwilligung „Geburtstag“, runde Alter (jedes zehnte, ab 70 jedes fünfte). Nichts wird gespeichert, das Geburtsjahr steht nie in der Antwort.

**Brechende Änderung (#1275):** `from` und `to` heißen `starts_on` und `ends_on`.

- **Rolle:** Mitglied mit `ausschuss.schreiben` und `mitglieder.lesen`. **Modul:** `ausschuss`, die Liste ist leer, solange `mitglieder` ausgeschaltet ist.
- **Parameter:** `starts_on` (Datum, nein): erster Tag, Standard heute. `ends_on` (Datum, nein): letzter Tag, Standard ein Jahr später; mehr als drei Jahre werden gekürzt, liegt `ends_on` vor `starts_on`, ist die Liste leer.
- **Antwort `200`:** Liste von [`RegisterBirthdayOut`](modelle.md#registerbirthdayout)
- **Fehler:** `403` ohne `ausschuss.schreiben` oder ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul oder fremder Gruppe, `422` bei einem ungültigen Parameter.

### POST /api/v1/g/{slug}/committee/birthdays/from-register

Übernimmt einen runden Geburtstag der Mitgliederkartei als Geburtstag des Ausschusses (#960, #721), wo Geschenk, Ständchen und Besucher gepflegt werden. Der Geburtstag wird aus der Kartei neu berechnet, übernommen wird nur, was die Liste anbietet. Das Geburtsjahr wird nicht kopiert.

- **Rolle:** Mitglied mit `ausschuss.schreiben` und `mitglieder.lesen`. **Modul:** `ausschuss`.
- **Body:** [`RegisterBirthdayTake`](modelle.md#registerbirthdaytake)
- **Antwort `201`:** [`CommitteeBirthdayOut`](modelle.md#committeebirthdayout)
- **Fehler:** `403` ohne `ausschuss.schreiben` oder ohne `mitglieder.lesen`, `404` wenn die Kartei an diesem Tag keinen solchen Geburtstag anbietet, `409` wenn der Ausschuss schon einen Geburtstag mit diesem Namen und Tag hat, `422` wenn der Ausschuss einen Wert ablehnt (z. B. ein Name über 200 Zeichen).

### PATCH /api/v1/g/{slug}/committee/birthdays/{birthday_id}

Ändert einen Geburtstag; nur gesendete Felder ändern sich. `age`, `member_kind`, `gift_amount` und `visitors` nehmen `null` zum Leeren.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeBirthdayPatch`](modelle.md#committeebirthdaypatch)
- **Antwort `200`:** [`CommitteeBirthdayOut`](modelle.md#committeebirthdayout)
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für einen unbekannten oder fremden Geburtstag, `422` bei einer verletzten Regel oder `null` in einem Feld, das nicht leer sein darf.

### DELETE /api/v1/g/{slug}/committee/birthdays/{birthday_id}

Löscht einen Geburtstag. Protokolle, die vor #1112 (23.12.2026) abgeschlossen wurden, behalten ihn in ihrem Schnappschuss, spätere enthalten keine Geburtstage.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für einen unbekannten oder fremden Geburtstag.

### GET /api/v1/g/{slug}/committee/letters

Listet die Schreiben des Ausschusses (#1433), Entwürfe zuerst, dann die neuesten, ohne ihre Texte. Schreiben sind für alle mit `ausschuss.lesen` sichtbar, vertrauliche gibt es nicht. Das Projekt (`project`) nennt nur, wer auch `organisation.lesen` hat, sonst ist es `null`.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Parameter:** `status` (Text, nein): `draft` oder `sent`. `project_id` (UUID, nein): nur Schreiben dieses Projekts, ohne `organisation.lesen` ist die Liste dann leer. `q` (Text, nein): Text in Betreff, Schreiben oder Name eines Empfängers.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`CommitteeLetterPage`](modelle.md#committeeletterpage)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` bei ausgeschaltetem Modul oder fremder Gruppe, `422` bei einem ungültigen Parameter.

### POST /api/v1/g/{slug}/committee/letters

Legt einen Entwurf an, auf Wunsch aus einer Vorlage (`letter_template_id`). Was fehlt, füllt der Server: Betreff, Anrede, Text und Gruß aus der Vorlage, den Ort aus dem letzten Schreiben der Gruppe, Name und Amt aus dem letzten Schreiben des Aufrufers, als Datum heute. Mit `project_id` werden `{projekt}`, `{tag}` und `{ort}` beim Speichern ersetzt. Schreiben haben keine `version`: Die letzte Änderung gewinnt.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeLetterInput`](modelle.md#committeeletterinput)
- **Antwort `201`:** [`CommitteeLetterOut`](modelle.md#committeeletterout)
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` bei ausgeschaltetem Modul oder einer Vorlage, die es in der Gruppe nicht gibt, `422` bei einer verletzten Regel: kein Betreff, ein Eintrag des Adressbuchs, den es nicht gibt oder der doppelt vorkommt, ein `project_id`, das es in der Gruppe nicht gibt oder ohne `organisation.lesen` verknüpft wird.

### GET /api/v1/g/{slug}/committee/letters/{letter_id}

Liest ein Schreiben mit Texten und Empfängern. `open_points` nennt die Platzhalter, die noch keinen Wert haben; mit ihnen lässt es sich nicht als verschickt markieren.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`CommitteeLetterOut`](modelle.md#committeeletterout)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` für ein unbekanntes oder fremdes Schreiben.

### PATCH /api/v1/g/{slug}/committee/letters/{letter_id}

Ändert einen Entwurf; nur gesendete Felder ändern sich. `recipients` ersetzt die ganze Liste: Ein Eintrag mit `id` bleibt der Empfänger, der er war, fehlende werden entfernt. `null` leert die optionalen Felder, `subject`, `written_on` und `recipients` nehmen es nicht. `project_id` auf `null` entfernt das Projekt. Ohne `organisation.lesen` bleibt die Verknüpfung unverändert, ein gesendetes `project_id` wird still ignoriert.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeLetterPatch`](modelle.md#committeeletterpatch)
- **Antwort `200`:** [`CommitteeLetterOut`](modelle.md#committeeletterout)
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für ein unbekanntes oder fremdes Schreiben, `409` (`closed`) für ein verschicktes, `422` bei einer verletzten Regel.

### DELETE /api/v1/g/{slug}/committee/letters/{letter_id}

Löscht ein Schreiben. Ein verschicktes geht mit seinem abgelegten PDF und braucht zusätzlich `ausschuss.freigeben`.

- **Rolle:** Mitglied mit `ausschuss.schreiben` (verschicktes Schreiben: zusätzlich `ausschuss.freigeben`). **Modul:** `ausschuss`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `ausschuss.schreiben` oder für ein verschicktes Schreiben ohne `ausschuss.freigeben`, `404` für ein unbekanntes oder fremdes Schreiben.

### POST /api/v1/g/{slug}/committee/letters/{letter_id}/mark-sent

Markiert ein Schreiben als verschickt: Der Server legt das PDF ab, setzt `sent_on` auf heute und schließt das Schreiben. Zurück geht das nicht, eine Kopie lässt sich weiter bearbeiten. Tutti verschickt selbst nichts.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`CommitteeLetterOut`](modelle.md#committeeletterout)
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für ein unbekanntes oder fremdes Schreiben, `409` (`closed`), wenn es schon verschickt ist, `409` (`quota_exceeded`) bei vollem Speicher, `422` ohne Text, mit einem Platzhalter ohne Wert oder über 150 Seiten.

### POST /api/v1/g/{slug}/committee/letters/{letter_id}/copy

Legt einen neuen Entwurf mit denselben Texten und Empfängern an, Datum ist heute. Das geht mit Entwürfen und mit verschickten Schreiben.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Antwort `201`:** [`CommitteeLetterOut`](modelle.md#committeeletterout)
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für ein unbekanntes oder fremdes Schreiben.

### GET /api/v1/g/{slug}/committee/letters/{letter_id}/events

Liefert den Verlauf des Schreibens (Protokollart `ausschuss.letter`), neueste Einträge zuerst. Dieselben Regeln und dieselben Modelle wie bei `GET /api/v1/g/{slug}/scores/{score_set_id}/events`.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Query:** `event` (Text, höchstens 32 Zeichen, nur dieses Ereignis).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`EventPageOut`](modelle.md#eventpageout). Ereignis `correction` ist eine Korrektur, die übrigen Ereignisse beschreiben, was an dem Objekt geändert wurde (`data.changes` = `{Feld: [alt, neu]}`).
- **Fehler:** `404` für ein unbekanntes oder fremdes Schreiben (auch bei ausgeschaltetem Modul), `403` ohne `ausschuss.lesen`.

### POST /api/v1/g/{slug}/committee/letters/{letter_id}/events

Fügt dem Verlauf des Schreibens eine Korrektur hinzu (`event` = `correction`). Frühere Einträge bleiben unverändert.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Antwort `201`:** [`EventOut`](modelle.md#eventout)
- **Fehler:** `404` und `403` wie oben (`403` ohne `ausschuss.schreiben`), `422` bei leerer oder nur aus Leerraum bestehender Notiz („Bitte eine Notiz angeben.“) oder mehr als 2000 Zeichen.

### GET /api/v1/g/{slug}/committee/letters/{letter_id}/pdf

Druckt ein Schreiben im Design der Gruppe (Logo, Hauptfarbe, Schmuckschrift, Absender und Fußzeile), die Anschrift sitzt im Fenster eines DIN-Umschlags. Ohne `recipient_id` stehen die Schreiben an alle Empfänger hintereinander. Ein Entwurf wird frisch gezeichnet, ein verschicktes Schreiben kommt aus der Ablage. `Content-Disposition: inline`, `Cache-Control: private, no-store`.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Parameter:** `recipient_id` (UUID, nein): nur das Schreiben an diesen Empfänger.
- **Antwort `200`:** `application/pdf`
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` für ein unbekanntes oder fremdes Schreiben, einen Empfänger, den es nicht hat, oder eine fehlende Datei, `422` für einen Entwurf über 150 Seiten, `429` beim Rate-Limit `committee_pdf`.

### GET /api/v1/g/{slug}/committee/letter-templates

Listet die Briefvorlagen nach Name (#1433).

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** Liste von [`LetterTemplateOut`](modelle.md#lettertemplateout)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` bei ausgeschaltetem Modul oder fremder Gruppe.

### POST /api/v1/g/{slug}/committee/letter-templates

Legt eine Briefvorlage an, höchstens 100 je Gruppe.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`LetterTemplateInput`](modelle.md#lettertemplateinput)
- **Antwort `201`:** [`LetterTemplateOut`](modelle.md#lettertemplateout)
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` bei ausgeschaltetem Modul, `422` bei einer verletzten Regel.

### PATCH /api/v1/g/{slug}/committee/letter-templates/{letter_template_id}

Ändert eine Briefvorlage; nur gesendete Felder ändern sich, `null` leert alle außer `name`. Schreiben daraus bleiben, wie sie sind.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`LetterTemplatePatch`](modelle.md#lettertemplatepatch)
- **Antwort `200`:** [`LetterTemplateOut`](modelle.md#lettertemplateout)
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` für eine unbekannte oder fremde Vorlage, `422` bei einer verletzten Regel.

### DELETE /api/v1/g/{slug}/committee/letter-templates/{letter_template_id}

Löscht eine Briefvorlage. Schreiben daraus bleiben.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` für eine unbekannte oder fremde Vorlage.

### GET /api/v1/g/{slug}/committee/letter-settings

Liest Absender und Fußzeile, die auf jedem Schreiben stehen (#1433). Beide sind leer, solange nichts eingetragen ist.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`LetterSettingsBody`](modelle.md#lettersettingsbody)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` bei ausgeschaltetem Modul oder fremder Gruppe.

### PUT /api/v1/g/{slug}/committee/letter-settings

Setzt Absender und Fußzeile im Ganzen, ein fehlendes Feld wird leer. Verschickte Schreiben behalten ihre.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`LetterSettingsBody`](modelle.md#lettersettingsbody)
- **Antwort `200`:** [`LetterSettingsBody`](modelle.md#lettersettingsbody)
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` bei ausgeschaltetem Modul, `422` bei einer Fußzeile mit zu vielen Zeilen.

### GET /api/v1/g/{slug}/committee/tasks

Listet die Aufgaben des Ausschusses nach Fälligkeit, solche ohne Frist zuletzt (#597). Eine Aufgabe entsteht an einem Tagesordnungspunkt; `suggested_due` schlägt für eine offene Aufgabe ohne Frist den Tag der nächsten Sitzung vor und wird nie gespeichert. Aufgaben vertraulicher Punkte fehlen ohne `ausschuss.vertraulich` in jeder Liste. Die eigenen Aufgaben eines Mitglieds ohne `ausschuss.lesen` sind Sache der persönlichen Endpunkte. Offene Aufgaben übernommener Sitzungen (#603, ein Entwurf, in dem eine Aufgabe wieder geöffnet wurde) fehlen in jeder Liste, Zählung und Überfälligkeit, außer die Liste ist auf ihre Sitzung (`meeting_id`) beschränkt.

**Brechende Änderung (#1275):** `person` und `meeting` heißen `membership_id` und `meeting_id`.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Parameter:** `status` (Text, nein): nur dieser Status, siehe [`CommitteeTaskStatus`](modelle.md#committeetaskstatus). `overdue` (Bool, nein, Standard `false`): nur offene Aufgaben, deren Frist vor heute liegt. `membership_id` (UUID, nein): nur Aufgaben dieser Mitgliedschaft, auch die der Plätze, die sie heute besetzt. `name` (Text, nein): nur Aufgaben einer Person mit diesem freien Namen. `meeting_id` (UUID, nein): nur Aufgaben aus dieser Sitzung.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`CommitteeTaskPage`](modelle.md#committeetaskpage)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` bei ausgeschaltetem Modul oder fremder Gruppe, `422` bei einem ungültigen Parameter.

### POST /api/v1/g/{slug}/committee/tasks

Legt eine Aufgabe an einem Tagesordnungspunkt an, Status `open`, in einer übernommenen Sitzung (#603) gleich `done` (`completed_at` ist der Tag der Sitzung, mittags UTC, `completed_by` der Aufrufer). Es geht nie eine Mail oder Benachrichtigung hinaus. Ohne `due_on` nennt die Antwort in `suggested_due` den Tag der nächsten Sitzung.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeTaskInput`](modelle.md#committeetaskinput). Pflicht sind `item_id` und `title`.
- **Antwort `201`:** [`CommitteeTaskOut`](modelle.md#committeetaskout)
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für einen unbekannten oder fremden Punkt oder einen vertraulichen ohne `ausschuss.vertraulich`, `409` bei abgeschlossenem Protokoll (neue Aufgaben nur in offenen Sitzungen), `422` bei einer verletzten Regel mit deutscher Meldung: eine Person, die nicht genau eines von Mitglied, Platz oder Name ist, ein Mitglied oder Platz einer anderen Gruppe. `errors` nennt bei einer Person ihre Stelle in der Liste (`assignees.1.membership_id`).

### PATCH /api/v1/g/{slug}/committee/tasks/{committee_task_id}

Ändert eine Aufgabe; nur gesendete Felder ändern sich. Auch nach Abschluss der Sitzung änderbar sind Status, Frist (`due_on`), Personen (`assignees`, ersetzt die ganze Liste) und Notiz; der Titel nicht. `status` `done` setzt `completed_at`, jeder andere Status leert es.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeTaskPatch`](modelle.md#committeetaskpatch)
- **Antwort `200`:** [`CommitteeTaskOut`](modelle.md#committeetaskout)
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für eine unbekannte oder fremde Aufgabe oder die eines vertraulichen Punkts ohne `ausschuss.vertraulich`, `409` mit `closed` für einen neuen Titel oder Punkt nach Abschluss des Protokolls, einen anderen Stand als `done` bei einer an ein Projekt übergebenen Aufgabe und einen anderen Stand als `done` oder `dropped` bei einer Aufgabe einer übernommenen Sitzung, `422` bei einer verletzten Regel, etwa `null` für `title`, `status` oder `assignees` (die Meldung nennt die Felder).

### DELETE /api/v1/g/{slug}/committee/tasks/{committee_task_id}

Löscht eine Aufgabe mit ihren Personen. Abgeschlossene Protokolle behalten sie in ihrem Schnappschuss.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für eine unbekannte oder fremde Aufgabe oder die eines vertraulichen Punkts ohne `ausschuss.vertraulich`, `409` wenn das Protokoll der Sitzung abgeschlossen ist.

### POST /api/v1/g/{slug}/committee/tasks/{committee_task_id}/handover

Übergibt eine offene Aufgabe an ein offenes Projekt der Organisation (#597). In der Organisation entsteht eine neue Aufgabe mit demselben Titel und derselben Frist; ihre eine Person ist die erste der Ausschuss-Aufgabe (ein Mitglied, ein freier Name oder, bei einem Platz, wer ihn heute innehat). Die Ausschuss-Aufgabe wird `done` und trägt in `handover` den Verweis auf die neue Aufgabe. Danach gibt es keinen Abgleich: Änderungen an der neuen Aufgabe kommen nicht zurück.

- **Rolle:** Mitglied mit `ausschuss.schreiben` und `organisation.schreiben`. **Modul:** `ausschuss`; die Organisation muss eingeschaltet sein.
- **Body:** `CommitteeTaskHandoverInput` mit `project_id` (UUID, Pflicht): offenes Projekt der Organisation in der Gruppe.
- **Antwort `200`:** [`CommitteeTaskOut`](modelle.md#committeetaskout) mit gesetztem `handover`
- **Fehler:** `403` ohne `ausschuss.schreiben` oder ohne `organisation.schreiben`, `404` für eine unbekannte oder fremde Aufgabe, eine vertrauliche ohne `ausschuss.vertraulich`, bei ausgeschalteter Organisation oder für ein unbekanntes oder fremdes Projekt, `409` für eine Aufgabe, die nicht offen ist (`open` oder `in_progress`, `closed`) oder schon übergeben wurde (`already_done`), und für ein abgeschlossenes oder abgesagtes Projekt (`closed`) und für eine Aufgabe eines vertraulichen Punkts (`conflict`).

### GET /api/v1/g/{slug}/committee/mine/tasks

Listet die eigenen Aufgaben des Mitglieds aus Sitzungen (#597): die offenen und die in den letzten 14 Tagen erledigten, damit sich ein versehentliches Abhaken zurücknehmen lässt. Die Antwort enthält nur Titel, Frist, Sitzungstag, Status und Notiz, nie den Text des Tagesordnungspunkts. Eine Aufgabe eines vertraulichen Punkts bleibt für die zuständige Person sichtbar.

- **Rolle:** Mitglied mit `ausschuss.eigene`, `ausschuss.lesen` ist nicht nötig. **Modul:** `ausschuss`.
- **Antwort `200`:** [`CommitteeMyTasksOut`](modelle.md#committeemytasksout). Mit `ETag`: Ein Abruf mit `If-None-Match` antwortet `304` ohne Inhalt, solange sich nichts geändert hat (#1064).
- **Fehler:** `403` ohne `ausschuss.eigene`, `404` ohne Mitgliedschaft (App-Admin, Service-Benutzer) oder bei ausgeschaltetem Modul.

### PATCH /api/v1/g/{slug}/committee/mine/tasks/{committee_task_id}

Setzt Status und Notiz einer eigenen Aufgabe (#597); nur gesendete Felder ändern sich, mehr kann ein Mitglied hier nicht ändern.

- **Rolle:** Mitglied mit `ausschuss.eigene`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeMyTaskPatch`](modelle.md#committeemytaskpatch)
- **Antwort `200`:** [`CommitteeMyTaskOut`](modelle.md#committeemytaskout)
- **Fehler:** `403` ohne `ausschuss.eigene`, `404` für die Aufgabe eines anderen Mitglieds, einer anderen Gruppe oder eine unbekannte, ohne Mitgliedschaft und bei ausgeschaltetem Modul, `409` mit `closed` für eine verworfene Aufgabe und eine an die Organisation übergebene, die wieder geöffnet werden soll, `422` für `status` `dropped` (das setzt der Ausschuss), `null` als `status` und eine zu lange Notiz.

### GET /api/v1/g/{slug}/committee/mine/signatures

Listet die Unterschriften, die vom Mitglied verlangt werden, unter Protokollen im Status `signing` (#756, Übersicht „Wartet auf Unterschrift“): die eigenen Zeilen und, für die Protokollführung, die Zeilen von Personen ohne Konto, solange die Gruppe das Unterschreiben am Gerät erlaubt. Die Antwort enthält vom Protokoll nur Titel und Tag. Für einen Aufruf über den MCP-Server ist sie immer leer, ein KI-Assistent unterschreibt nie.

- **Rolle:** Mitglied mit `ausschuss.eigene`, `ausschuss.lesen` ist nicht nötig. **Modul:** `ausschuss`.
- **Antwort `200`:** Liste von [`CommitteeMySignatureOut`](modelle.md#committeemysignatureout), die neueste Sitzung zuerst. Mit `ETag`: Ein Abruf mit `If-None-Match` antwortet `304` ohne Inhalt, solange sich nichts geändert hat (#1064).
- **Fehler:** `403` ohne `ausschuss.eigene`, `404` ohne Mitgliedschaft (App-Admin, Service-Benutzer) oder bei ausgeschaltetem Modul.

### GET /api/v1/g/{slug}/committee/decisions

Durchsucht das Beschlussbuch, neueste zuerst (#597): zuerst die Beschlüsse offener Protokolle (ohne Nummer), dann nach Jahr und Nummer absteigend. Beschlüsse vertraulicher Punkte fehlen ohne `ausschuss.vertraulich`, auch in `replaces` und `replaced_by`.

**Brechende Änderung (#1275):** `rubric` und `meeting` heißen `rubric_id` und `meeting_id`.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Parameter:** `q` (Text, nein): Text im Beschluss oder seiner Bedingung, ohne Beachtung der Groß- und Kleinschreibung. `year` (Zahl, nein, 1900 bis 9999): Jahr der Sitzung. `rubric_id` (UUID, nein): Rubrik des Abschnitts, in dem der Punkt steht. `amount_min`, `amount_max` (Zahl, nein): kleinster und größter Betrag in Euro. `meeting_id` (UUID, nein): nur diese Sitzung. `numbered` (Bool, nein, Standard `false`): nur Beschlüsse abgeschlossener Protokolle, die eine Nummer haben.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`CommitteeDecisionPage`](modelle.md#committeedecisionpage)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` bei ausgeschaltetem Modul oder fremder Gruppe, `422` bei einem ungültigen Parameter.

### GET /api/v1/g/{slug}/committee/decisions.csv

Das Beschlussbuch als Datei (CSV, Semikolon als Trenner, UTF-8 mit BOM, Dateiname `Beschlussbuch_{slug}.csv`, `Cache-Control: private, no-store`). Es gelten dieselben Filter und Rechte wie bei der Liste; Beschlüsse vertraulicher Punkte fehlen ohne `ausschuss.vertraulich`.

**Brechende Änderung (#1275):** `rubric` und `meeting` heißen `rubric_id` und `meeting_id`.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Parameter:** wie `GET …/committee/decisions`: `q`, `year`, `rubric_id`, `amount_min`, `amount_max`, `meeting_id` und `numbered`. Anders als dort hat `numbered` den Standard `true`: Ohne Angabe enthält die Datei nur Beschlüsse mit Nummer.
- **Antwort `200`:** `text/csv; charset=utf-8` als Download.
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` bei ausgeschaltetem Modul oder fremder Gruppe, `422` bei einem ungültigen Parameter.

### POST /api/v1/g/{slug}/committee/items/{committee_item_id}/decisions

Hält einen Beschluss an einem Tagesordnungspunkt fest. Die Nummer (`JJJJ-NNN`, etwa `2026-007`) vergibt der Server erst beim Abschluss der Sitzung, fortlaufend und eindeutig je Gruppe und Jahr, auch wenn Sitzungen gleichzeitig abgeschlossen werden; bis dahin ist `number` `null`. `replaces_ids` nennt frühere Beschlüsse, die dieser ersetzt oder aufhebt; beide Seiten verweisen aufeinander (`replaces` und `replaced_by`). `majority` nimmt ohne Angabe die `default_majority` der Regeln der Sitzung; `casting_vote` hält den Stichentscheid der Leitung fest (`used` ohne `result` ist `422`, nicht `used` leert `result`). `casting_vote` mit `used` gilt nur bei Gleichstand der Stimmen unter einfacher Mehrheit, wenn die Regeln der Sitzung den Stichentscheid vorsehen, und `result` muss dem Stichentscheid entsprechen, sonst `422`. `quorate` hält fest, ob der Ausschuss beim Erfassen beschlussfähig war; es wird nur beim Anlegen und bei geänderten Stimmen oder geänderter Mehrheit neu gezählt. Das markiert nur, ein Beschluss ohne Beschlussfähigkeit wird nie abgelehnt. `kind` (#755) ist `general` (Standard), `discharge` (Entlastung, mit `discharge_body`) oder `bylaw_change` (Satzungsänderung mit `bylaw_version_id`, dem Entwurf einer Fassung der Ordnung); eine `bylaw_change` braucht zusätzlich `ausschuss.vorlagen`, für einen Entwurf ohne dieses Recht gilt `422` wie für einen unbekannten Entwurf. `announced` hält fest, ob die Einladung die Änderung nannte.

**Brechende Änderung (#1285):** `replaces` heißt in der Anfrage `replaces_ids`.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeDecisionInput`](modelle.md#committeedecisioninput). Pflicht ist `text`.
- **Antwort `201`:** [`CommitteeDecisionOut`](modelle.md#committeedecisionout) mit `number` `null`
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für einen unbekannten oder fremden Punkt oder frühere Beschlüsse einer anderen Gruppe oder eines vertraulichen Punkts ohne `ausschuss.vertraulich`, `409` bei abgeschlossenem Protokoll, `422` bei einer verletzten Regel mit deutscher Meldung (etwa ein Beschluss, der sich selbst ersetzt, oder ein Stichentscheid `used` ohne `result`).

### PATCH /api/v1/g/{slug}/committee/decisions/{decision_id}

Ändert einen Beschluss; nur gesendete Felder ändern sich, die Nummer bleibt. `replaces_ids` (ersetzt die ganze Liste; Verweise auf Beschlüsse vertraulicher Punkte, die der Aufrufer ohne `ausschuss.vertraulich` nicht sieht, bleiben stehen) allein gesendet geht auch nach Abschluss der Sitzung; jedes andere Feld braucht ein offenes Protokoll. `kind`, `discharge_body`, `bylaw_version_id` und `announced` (#755) gelten wie beim Anlegen. Ohne `ausschuss.vorlagen` darf `bylaw_version_id` unverändert bleiben oder mit dem schon gesetzten Wert wiederholt werden; nur eine andere oder neue Entwurfs-Id wird abgelehnt (`422` wie für einen nicht gefundenen Entwurf).

**Brechende Änderung (#1285):** `replaces` heißt in der Anfrage `replaces_ids`.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeDecisionPatch`](modelle.md#committeedecisionpatch)
- **Antwort `200`:** [`CommitteeDecisionOut`](modelle.md#committeedecisionout)
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für einen unbekannten oder fremden Beschluss, ebenso für einen früheren Beschluss einer anderen Gruppe oder eines vertraulichen Punkts ohne `ausschuss.vertraulich`, `409` bei abgeschlossenem Protokoll und anderen Feldern als `replaces_ids`, `422` bei einer verletzten Regel, bei `null` für `text`, `result`, `replaces_ids`, `majority` oder `casting_vote` (die Meldung nennt die Felder), bei `casting_vote` mit `used` ohne `result` oder mit einem Stichentscheid, der nicht zu Stimmen, Mehrheit, Regeln und `result` passt, oder wenn der Beschluss sich selbst ersetzen würde.

### DELETE /api/v1/g/{slug}/committee/decisions/{decision_id}

Löscht einen Beschluss. Abgeschlossene Protokolle behalten ihn in ihrem Schnappschuss.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für einen unbekannten oder fremden Beschluss oder den eines vertraulichen Punkts ohne `ausschuss.vertraulich`, `409` wenn das Protokoll der Sitzung abgeschlossen ist oder der Beschluss schon eine Nummer hat (er wird aufgehoben oder ersetzt, nicht gelöscht).

### POST /api/v1/g/{slug}/committee/decisions/{decision_id}/adopt-bylaw

Macht den Entwurf einer angenommenen Satzungsänderung zur beschlossenen Fassung (#755). Der Beschluss muss `kind` `bylaw_change` haben, einen Entwurf (`bylaw_version_id`), das Ergebnis `accepted` und mindestens eine Zweidrittelmehrheit erreichen; die Fassung gilt als beschlossen am Tag der Sitzung. In Kraft setzen ist ein eigener Schritt (`POST …/bylaws/{bylaw_id}/versions/{version_id}/status`). Ein KI-Assistent über den MCP-Server darf das nicht.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`BylawAdoptedOut`](modelle.md#bylawadoptedout)
- **Fehler:** `403` ohne `ausschuss.vorlagen` und für einen Aufruf über den MCP-Server, `404` für einen unbekannten oder fremden Beschluss und für einen Beschluss eines vertraulichen Punkts ohne `ausschuss.vertraulich`, `409`, wenn der Entwurf keiner mehr ist (`closed`), keine Paragraphen hat, die Versammlung noch nicht begonnen hat oder der Beschluss nicht angenommen wurde (`conflict`), `422`, wenn der Beschluss keine Satzungsänderung ist, der Entwurf fehlt oder die Mehrheit nicht reicht.

### GET /api/v1/g/{slug}/committee/topics

Listet den Themenspeicher der Gruppe (#598): Themen, die jemand für eine Sitzung vorschlägt oder die aus einer Sitzung zurückgestellt wurden. Sortiert nach gewünschtem Tag, Themen ohne Wunsch zuletzt. Vertrauliche Themen fehlen ohne `ausschuss.vertraulich`.

**Brechende Änderung (#1275):** `rubric` heißt `rubric_id`.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Parameter:** `status` ([`TopicStatus`](modelle.md#topicstatus), nein): nur dieser Stand; ohne Angabe alles außer `done`. `rubric_id` (UUID, nein): nur Themen dieser Rubrik. `wanted_month` (Text, nein, `YYYY-MM`): nur Themen, die für diesen Monat vorgemerkt sind.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`CommitteeTopicPage`](modelle.md#committeetopicpage)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` bei ausgeschaltetem Modul oder fremder Gruppe, `422` bei einem ungültigen Parameter (etwa `wanted_month` ohne das Format `YYYY-MM`).

### POST /api/v1/g/{slug}/committee/topics

Legt ein Thema im Themenspeicher an, Stand `requested`. Wer es anlegt, steht als Einreicher (`requested_by`); ein App-Admin ohne Mitgliedschaft wird nicht gespeichert. Einreichen können vorerst nur Mitglieder mit `ausschuss.schreiben`. Mit `is_motion` ist das Thema ein Antrag eines Mitglieds für eine Mitgliederversammlung (#755); `motion_by` nennt, wer ihn stellt, `received_on` den Tag des Eingangs (Standard heute). Ein Antrag nach der Antragsfrist wird in der Vorbereitung der Versammlung als verspätet (`late_motion`) gewarnt.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeTopicInput`](modelle.md#committeetopicinput). Pflicht ist `title`.
- **Antwort `201`:** [`CommitteeTopicOut`](modelle.md#committeetopicout)
- **Fehler:** `403` ohne `ausschuss.schreiben` und für `confidential: true` ohne `ausschuss.vertraulich`, `404` für eine Rubrik einer anderen Gruppe, `422` bei einer verletzten Regel.

### GET /api/v1/g/{slug}/committee/topics/{topic_id}

Liest ein Thema mit seinem Verlauf durch die Sitzungen: jeder Punkt, der das Thema behandelt hat, neueste Sitzung zuerst, mit Beschlüssen und Aufgaben. Vertrauliche Punkte fehlen im Verlauf ohne `ausschuss.vertraulich`.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`CommitteeTopicDetailOut`](modelle.md#committeetopicdetailout)
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` für ein unbekanntes oder fremdes Thema und für ein vertrauliches ohne `ausschuss.vertraulich`.

### PATCH /api/v1/g/{slug}/committee/topics/{topic_id}

Ändert ein Thema; nur gesendete Felder ändern sich. `status` darf nur `requested` (ein erledigtes Thema zurücknehmen) oder `done` (abschließen) sein; `scheduled` und `deferred` ergeben sich aus der Tagesordnung, ein eingeplantes Thema (`scheduled`) lässt sich nicht von Hand ändern (`409`). `is_motion`, `motion_by` und `received_on` (#755) gelten wie beim Anlegen. `responsible_ids` (#842) ersetzt die Zuständigen des Themas, die der Rubrik bleiben; `effective_responsibles` der Antwort nennt beide zusammen. `confidential: true` gilt auch für die Punkte des Themas in allen Sitzungen (#1087); `false` öffnet das Thema und seine Punkte in geschlossenen Protokollen, die dort nicht vertraulich waren, in offenen Protokollen bleiben sie vertraulich.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeTopicPatch`](modelle.md#committeetopicpatch)
- **Antwort `200`:** [`CommitteeTopicOut`](modelle.md#committeetopicout)
- **Fehler:** `403` ohne `ausschuss.schreiben` und für `confidential: true` ohne `ausschuss.vertraulich`, `404` für ein unbekanntes oder fremdes Thema, ein vertrauliches ohne `ausschuss.vertraulich` und eine Rubrik einer anderen Gruppe, `422` bei `null` für `title`, `confidential` oder `status`, bei `null` für `responsible_ids` oder einem Mitglied einer anderen Gruppe, bei einem `status` außer `requested` und `done` oder einer anderen verletzten Regel.

### DELETE /api/v1/g/{slug}/committee/topics/{topic_id}

Löscht ein Thema. Tagesordnungspunkte, die es behandelt haben, bleiben, nur ohne den Verweis.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für ein unbekanntes oder fremdes Thema oder ein vertrauliches ohne `ausschuss.vertraulich`.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/topic-suggestions

Schlägt Themen für die Tagesordnung einer Sitzung vor. Zuerst die Themen, die für den Tag oder den Monat der Sitzung gewünscht sind (`reason` `wanted`), dann die übrigen wartenden: `deferred` vor `open`, das am längsten wartende zuerst. Themen, die für einen späteren Monat gewünscht sind, werden noch nicht vorgeschlagen. Vertrauliche Themen erscheinen nur mit `ausschuss.vertraulich`.

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`.
- **Antwort `200`:** Liste von [`CommitteeTopicSuggestionOut`](modelle.md#committeetopicsuggestionout) in der Reihenfolge zum Anzeigen
- **Fehler:** `403` ohne `ausschuss.lesen`, `404` für eine unbekannte oder fremde Sitzung.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/topics

Nimmt Themen auf die Tagesordnung einer geplanten oder laufenden Sitzung auf, auch mehrere auf einmal. Jedes Thema wird ein Punkt am Ende des Abschnitts seiner Rubrik (ohne Rubrik `Sonstiges`; ein Abschnitt wird ergänzt, wenn die Sitzung keinen hat) und hat danach den Stand `scheduled`. Ganz oder gar nicht.

- **Rolle:** Mitglied mit `ausschuss.schreiben`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeTopicsInput`](modelle.md#committeetopicsinput)
- **Antwort `201`:** Liste von [`CommitteeItemOut`](modelle.md#committeeitemout) in der Reihenfolge der Ids
- **Fehler:** `403` ohne `ausschuss.schreiben`, `404` für eine unbekannte oder fremde Sitzung und für ein Thema einer anderen Gruppe oder ein vertrauliches ohne `ausschuss.vertraulich`, `409`, wenn das Protokoll geschlossen ist, `422`, wenn die Sitzung weder geplant noch laufend ist, eine Id doppelt vorkommt. `409` mit `already_done`, wenn ein Thema schon auf einer Tagesordnung steht oder erledigt ist.

### GET /api/v1/g/{slug}/committee/bylaws

Listet die Satzung und die Ordnungen des Vereins (Geschäftsordnung, Jugendordnung, Beitragsordnung …), die Satzung zuerst (#752). Wer nur lesen darf, sieht nur Ordnungen mit mindestens einer Fassung `in_force` oder `superseded`; Ordnungen, die noch nur Entwürfe oder beschlossene Fassungen haben, fehlen. `draft_version_id` nennt den Entwurf nur mit `ausschuss.vorlagen`, sonst ist es `null`.

- **Rolle:** Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen`. `ausschuss.satzung` haben alle Mitglieder (Standardrolle „Mitglied“), die übrigen Routen des Moduls bleiben ihnen verschlossen. **Modul:** `ausschuss`.
- **Antwort `200`:** Liste von [`CommitteeBylawOut`](modelle.md#committeebylawout)
- **Fehler:** `403` ohne eines der drei Rechte, `404` bei ausgeschaltetem Modul, für ein Nicht-Mitglied und für Objekte einer anderen Gruppe.

### POST /api/v1/g/{slug}/committee/bylaws

Legt eine Ordnung ohne Fassungen an.

**Brechende Änderung (#1275):** `sort` heißt `position`.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeBylawCreate`](modelle.md#committeebylawcreate). Pflicht sind `kind` und `title`.
- **Antwort `201`:** [`CommitteeBylawOut`](modelle.md#committeebylawout)
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` bei ausgeschaltetem Modul, für ein Nicht-Mitglied und für Objekte einer anderen Gruppe, `422` bei leerem Titel, `409` mit `already_exists`, wenn die Gruppe schon eine Satzung (`kind` = `statute`) hat.

### GET /api/v1/g/{slug}/committee/bylaws/{bylaw_id}

Liest eine Ordnung.

- **Rolle:** Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`CommitteeBylawOut`](modelle.md#committeebylawout)
- **Fehler:** `403` ohne eines der drei Rechte, `404` bei ausgeschaltetem Modul, für ein Nicht-Mitglied und für Objekte einer anderen Gruppe; ohne `ausschuss.vorlagen` auch für eine Ordnung ohne Fassung `in_force` oder `superseded`.

### PATCH /api/v1/g/{slug}/committee/bylaws/{bylaw_id}

Ändert Titel, Art oder Platz einer Ordnung. Nur gesendete Felder ändern sich.

**Brechende Änderung (#1275):** `sort` heißt `position`.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeBylawPatch`](modelle.md#committeebylawpatch)
- **Antwort `200`:** [`CommitteeBylawOut`](modelle.md#committeebylawout)
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` bei ausgeschaltetem Modul, für ein Nicht-Mitglied und für Objekte einer anderen Gruppe, `422` bei einem gesendeten `null` für `title` oder `kind`, leerem Titel oder einer zweiten Satzung.

### DELETE /api/v1/g/{slug}/committee/bylaws/{bylaw_id}

Löscht eine Ordnung samt ihren Entwürfen. Eine Ordnung mit beschlossenen, geltenden oder abgelösten Fassungen bleibt bestehen.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Antwort `204`:** leer
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` bei ausgeschaltetem Modul, für ein Nicht-Mitglied und für Objekte einer anderen Gruppe, `409` (`in_use`), solange eine Fassung `adopted`, `in_force` oder `superseded` ist.

### GET /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/at

Die Fassung, die an einem Tag galt, mit ihrer Gliederung: die neueste Fassung `in_force` oder `superseded`, deren `in_force_from` nicht nach dem Tag liegt. Entwürfe und beschlossene Fassungen zählen nie.

- **Rolle:** Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Query:** `day` (Datum `JJJJ-MM-TT`, nein): der Tag, Standard heute.
- **Antwort `200`:** [`CommitteeBylawVersionDetailOut`](modelle.md#committeebylawversiondetailout)
- **Fehler:** `403` ohne eines der drei Rechte, `404` bei ausgeschaltetem Modul, für ein Nicht-Mitglied und für Objekte einer anderen Gruppe; `404` auch, wenn an dem Tag noch keine Fassung galt. `422` bei einem ungültigen Datum.

### GET /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/versions

Listet die Fassungen einer Ordnung, die neueste zuerst, ohne Gliederung. Wer nur lesen darf, sieht nur `in_force` und `superseded`; Entwurf und beschlossene Fassungen (`draft`, `adopted`) nur mit `ausschuss.vorlagen`. `decision_id` nennt den Beschluss nur, wer `ausschuss.lesen` hat und diesen Beschluss sehen darf (vertrauliche Punkte nur mit `ausschuss.vertraulich`), sonst `null`.

- **Rolle:** Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Antwort `200`:** Liste von [`CommitteeBylawVersionOut`](modelle.md#committeebylawversionout)
- **Fehler:** `403` ohne eines der drei Rechte, `404` bei ausgeschaltetem Modul, für ein Nicht-Mitglied und für Objekte einer anderen Gruppe; ohne `ausschuss.vorlagen` auch für eine Ordnung ohne öffentliche Fassung.

### POST /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/versions

Beginnt einen Entwurf als Kopie der Fassung `in_force` (leer, wenn es keine gibt). Je Ordnung gibt es höchstens einen Entwurf.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeBylawVersionCreate`](modelle.md#committeebylawversioncreate), `label` ist optional.
- **Antwort `201`:** [`CommitteeBylawVersionDetailOut`](modelle.md#committeebylawversiondetailout)
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` bei ausgeschaltetem Modul, für ein Nicht-Mitglied und für Objekte einer anderen Gruppe, `409` (`already_exists`), wenn die Ordnung schon einen Entwurf hat.

### GET /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}

Liest eine Fassung mit Paragraphen und Absätzen in ihrer Reihenfolge.

- **Rolle:** Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`CommitteeBylawVersionDetailOut`](modelle.md#committeebylawversiondetailout)
- **Fehler:** `403` ohne eines der drei Rechte, `404` bei ausgeschaltetem Modul, für ein Nicht-Mitglied und für Objekte einer anderen Gruppe; `404` auch für eine Fassung einer anderen Ordnung und ohne `ausschuss.vorlagen` für einen Entwurf oder eine beschlossene Fassung.

### PATCH /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}

Ändert Name und Gliederung eines Entwurfs. `sections` ersetzt die ganze Gliederung: Wer sie sendet, schickt jeden Paragraphen, was fehlt, entfällt. Mit `sections` ist `version` Pflicht, der Stand, den die App zuletzt gelesen hat. Ohne `sections` bleibt sie unverändert.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeBylawVersionPatch`](modelle.md#committeebylawversionpatch)
- **Antwort `200`:** [`CommitteeBylawVersionDetailOut`](modelle.md#committeebylawversiondetailout)
- **Fehler:** `409` `version_conflict`, wenn jemand die Gliederung seit dieser `version` geändert hat, nichts wird gespeichert; `403` ohne `ausschuss.vorlagen`, `404` bei ausgeschaltetem Modul, für ein Nicht-Mitglied und für Objekte einer anderen Gruppe, `409` mit `closed`, wenn die Fassung kein Entwurf ist, `422`, wenn `sections` = `null` gesendet wird oder die Gliederung eine Regel verletzt (Paragraphennummer doppelt, Absatznummer doppelt innerhalb eines Paragraphen, leerer oder zu langer Absatz, zu viele Paragraphen oder Absätze). `errors` nennt die Stelle in der Gliederung (`sections.1.paragraphs.0.text`).

### DELETE /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}

Löscht einen Entwurf.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Antwort `204`:** leer
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` bei ausgeschaltetem Modul, für ein Nicht-Mitglied und für Objekte einer anderen Gruppe, `409` mit `closed`, wenn die Fassung kein Entwurf ist.

### POST /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}/parse

Macht aus eingefügtem Text (aus einem PDF oder Word-Dokument kopiert) den Vorschlag einer Gliederung. Erkannt werden Paragraphen (`§ 1 Name`, auch `§ 8a`), Absätze (`(1) …`, `1. …`) und Aufzählungen (`a) …`, `- …`, als Markdown-Liste im Absatz); Zeilenumbrüche mitten im Satz und Silbentrennung werden geglättet. Seitenzahlen und Kopfzeilen werden nicht erraten, sie bleiben im Text. **Speichert nichts**: Den Vorschlag, bei Bedarf korrigiert, speichert `PATCH …/versions/{version_id}` mit `sections`.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeBylawParseIn`](modelle.md#committeebylawparsein)
- **Antwort `200`:** [`CommitteeBylawParseOut`](modelle.md#committeebylawparseout)
- **Fehler:** `403` ohne `ausschuss.vorlagen`, `404` bei ausgeschaltetem Modul, für ein Nicht-Mitglied und für Objekte einer anderen Gruppe, `409` mit `closed`, wenn die Fassung kein Entwurf ist, `422`, wenn `text` länger als 500000 Zeichen ist.

### POST /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}/status

Der nächste Schritt einer Fassung: ein Entwurf wird `adopted` (beschlossen), eine beschlossene Fassung `in_force` (in Kraft). Wer eine Fassung in Kraft setzt, löst die bisherige Fassung `in_force` ab (sie wird `superseded`). Mit einem künftigen `in_force_from` gilt die bisherige bis dahin weiter (#1088): `in_force_version_id`, `GET …/current.pdf`, die Suche und die Seiten für Mitglieder richten sich nach dem heutigen Tag, nicht nach dem Status. Der Weg ist `draft` → `adopted` → `in_force` → `superseded`; zurück geht es nicht.

- **Rolle:** Mitglied mit `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Body:** [`CommitteeBylawStatusIn`](modelle.md#committeebylawstatusin). Für `adopted` ist `adopted_on` Pflicht, für `in_force` `in_force_from`.
- **Antwort `200`:** [`CommitteeBylawVersionDetailOut`](modelle.md#committeebylawversiondetailout)
- **Fehler:** `403` ohne `ausschuss.vorlagen` und für einen KI-Assistenten am MCP-Server (Beschließen und Inkraftsetzen bleiben beim Mitglied, #602), `404` bei ausgeschaltetem Modul, für ein Nicht-Mitglied und für Objekte einer anderen Gruppe, `422` bei einem Ziel außer `adopted` und `in_force`, einem Schritt, der nicht der nächste ist, fehlendem Tag, einer Fassung ohne Paragraphen (kann nicht beschlossen werden), einem Inkrafttreten, das nicht nach dem der bisherigen Fassung liegt, oder einer `decision_id`, die unbekannt ist, zu einer anderen Gruppe gehört oder die der Aufrufer nicht sehen darf. `decision_id` verknüpfen darf, wer `ausschuss.vorlagen` und `ausschuss.lesen` hat und den Beschluss sehen darf (vertrauliche Punkte nur mit `ausschuss.vertraulich`); ohne `ausschuss.lesen` antwortet die API wie bei einem unbekannten Beschluss mit `422`. Die Antwort zeigt ihn nur mit `ausschuss.lesen`.

### GET /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}/diff

Vergleicht zwei Fassungen derselben Ordnung je Paragraph und Absatz. Der Pfad nennt die frühere, `to_version_id` die spätere Fassung.

**Brechende Änderung (#1275):** `to` heißt `to_version_id`.

- **Rolle:** Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Query:** `to_version_id` (UUID, ja): die zweite Fassung derselben Ordnung.
- **Antwort `200`:** [`CommitteeBylawDiffOut`](modelle.md#committeebylawdiffout). Die Paragraphen stehen in der Reihenfolge der Fassung `to_version_id`, entfallene hinter dem, der ihnen voranging. `change` ist `added`, `changed`, `removed`, `moved` (gleicher Text an anderer Stelle) oder `unchanged`.
- **Fehler:** `403` ohne eines der drei Rechte, `404` bei ausgeschaltetem Modul, für ein Nicht-Mitglied und für Objekte einer anderen Gruppe; `404` auch, wenn `to_version_id` keine Fassung dieser Ordnung ist oder der Aufrufer sie nicht sehen darf (Entwurf, beschlossene Fassung ohne `ausschuss.vorlagen`). `422` bei fehlendem oder ungültigem `to_version_id`.

### GET /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/current.pdf

Druckt die geltende Fassung der Ordnung als PDF (#859, „Aktuelle Fassung“), ein stabiler Pfad ohne Fassungs-ID. Inhalt, Antwort, Design und Sprache wie bei [`GET …/versions/{version_id}.pdf`](#get-apiv1gslugcommitteebylawsbylaw_idversionsversion_idpdf) für die Fassung, die heute gilt (`in_force_version_id`).

- **Rolle:** Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Antwort `200`:** `application/pdf`
- **Fehler:** `403` ohne eines der drei Rechte, `404` bei ausgeschaltetem Modul, für ein Nicht-Mitglied, für Objekte einer anderen Gruppe und solange keine Fassung in Kraft ist. `429` beim Rate-Limit `committee_pdf`.

### GET /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}.pdf

Druckt eine Fassung der Ordnung als PDF (#752, #859), in jedem Status und für jede Art der Ordnung. Die Antwort ist die Datei (`application/pdf`), `Content-Disposition: inline` mit einem Dateinamen aus Titel der Ordnung und Name der Fassung (etwa `Satzung_Fassung_2027.pdf`), `Cache-Control: private, no-store`. Das PDF trägt das Design der Gruppe (Briefkopf, Logo, Farbe, Schmuckschrift) und auf jeder Seite die Fußzeile mit „Seite x von y“. Es nennt Status, Beschlussdatum, beschließendes Organ (`adopted_by`) und Datum des Inkrafttretens, soweit gespeichert. Eine Fassung, die nicht in Kraft ist, trägt unter dem Titel einen Hinweis und auf jeder Seite ein Wasserzeichen. Der Hinweis lautet „Entwurf – nicht beschlossen“ für einen Entwurf, „Beschlossen, aber noch nicht in Kraft“ für eine beschlossene Fassung und „Abgelöste Fassung“ für eine abgelöste, das Wasserzeichen „Entwurf“, „Noch nicht in Kraft“ bzw. „Abgelöst“. Absätze, Aufzählungen (a), b), c)) und Überschriften brechen über Seiten so um, dass eine Überschrift nie allein am Seitenende steht. Die Sprache des PDFs folgt der Anfrage (`Accept-Language`).

- **Rolle:** Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Antwort `200`:** `application/pdf`
- **Fehler:** `403` ohne eines der drei Rechte, `404` bei ausgeschaltetem Modul, für ein Nicht-Mitglied und für Objekte einer anderen Gruppe; `404` auch für eine Fassung einer anderen Ordnung und ohne `ausschuss.vorlagen` für einen Entwurf oder eine beschlossene Fassung. `429` beim Rate-Limit `committee_pdf` (30 je 60 Sekunden und Benutzer, gemeinsam mit den Sitzungs-PDFs und der Weboberfläche).

### GET /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}/diff.pdf

Druckt den Vergleich zweier Fassungen als PDF (#752), gedacht als Anhang der Einladung zur Mitgliederversammlung. Inhalt wie [`GET …/diff`](#get-apiv1gslugcommitteebylawsbylaw_idversionsversion_iddiff), Antwort, Design der Gruppe, Wasserzeichen und Sprache wie bei `….pdf`. Der Dateiname enthält den Titel der Ordnung, „Vergleich“ und die Namen beider Fassungen. Der Pfad nennt die frühere, `to_version_id` die spätere Fassung.

**Brechende Änderung (#1275):** `to` heißt `to_version_id`.

- **Rolle:** Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Query:** `to_version_id` (UUID, ja): die zweite Fassung derselben Ordnung.
- **Antwort `200`:** `application/pdf`
- **Fehler:** wie bei `….pdf`; `404` auch, wenn `to_version_id` keine Fassung dieser Ordnung ist oder der Aufrufer sie nicht sehen darf. `422` bei fehlendem oder ungültigem `to_version_id`.

### GET /api/v1/g/{slug}/committee/assemblies

Listet die Mitgliederversammlungen für Mitglieder, die die Ordnungen lesen (#755), die jüngste zuerst. Ohne `ausschuss.lesen` erscheinen nur Versammlungen, deren Einladung veröffentlicht ist (`published_on` erreicht) oder deren Protokoll abgeschlossen ist; mit `ausschuss.lesen` jede, die nicht abgesagt ist. Ausschusssitzungen kommen hier nie vor.

**Brechende Änderung (#1275):** Die Liste kommt seitenweise.

- **Rolle:** Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`AssemblyPage`](modelle.md#assemblypage)
- **Fehler:** `403` ohne eines dieser Rechte, `404` für ein Nicht-Mitglied und bei ausgeschaltetem Modul.

### GET /api/v1/g/{slug}/committee/assemblies/{meeting_id}

Liest eine Mitgliederversammlung: die Tagesordnung, sobald die Einladung veröffentlicht ist (mit `ausschuss.lesen` schon vorher), und das Protokoll, sobald es abgeschlossen ist. Vertrauliche Punkte fehlen immer, auch mit `ausschuss.vertraulich`. Wer nur die Ordnungen liest (ohne `ausschuss.lesen`), bekommt vom Protokoll nur den Verlauf der Versammlung: `tasks`, `appointments`, `birthdays`, `links`, `deferred_topics` und `wanted_topics` sind leer.

- **Rolle:** Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`AssemblyDetailOut`](modelle.md#assemblydetailout)
- **Fehler:** `403` ohne eines dieser Rechte, `404` für eine unbekannte oder fremde Sitzung, eine Ausschusssitzung, eine abgesagte Versammlung und für eine nicht veröffentlichte Versammlung ohne `ausschuss.lesen` (Ausnahme: abgeschlossene Protokolle), bei ausgeschaltetem Modul und für ein Nicht-Mitglied.

### GET /api/v1/g/{slug}/committee/assemblies/{meeting_id}/invitation

Liest die Einladung zu einer Mitgliederversammlung für Mitglieder, die die Ordnungen lesen (#971). Antwort wie [`GET …/meetings/{meeting_id}/invitation`](#get-apiv1gslugcommitteemeetingsmeeting_idinvitation). Ohne `ausschuss.lesen` steht sie erst zur Verfügung, wenn die Einladung veröffentlicht ist (`published_on` erreicht).

- **Rolle:** Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Antwort `200`:** [`AssemblyInvitationOut`](modelle.md#assemblyinvitationout)
- **Fehler:** `403` ohne eines dieser Rechte, `404` für eine unbekannte oder fremde Sitzung, eine Ausschusssitzung, eine abgesagte Versammlung, für eine noch nicht veröffentlichte Einladung ohne `ausschuss.lesen`, bei ausgeschaltetem Modul und für ein Nicht-Mitglied.

### GET /api/v1/g/{slug}/committee/assemblies/{meeting_id}/invitation.pdf

Druckt die Einladung als PDF für Mitglieder, die die Ordnungen lesen (#971). Antwort wie bei [`GET …/meetings/{meeting_id}/invitation.pdf`](#get-apiv1gslugcommitteemeetingsmeeting_idinvitationpdf).

- **Rolle:** Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Antwort `200`:** `application/pdf`
- **Fehler:** wie bei `…/invitation`; dazu `429` beim Rate-Limit `committee_pdf`.

### GET /api/v1/g/{slug}/committee/assemblies/{meeting_id}/minutes.pdf

Druckt das abgeschlossene Protokoll einer Mitgliederversammlung als PDF (#971): ohne vertrauliche Punkte und ohne die Arbeit des Ausschusses (Aufgaben, Termine), mit Unterschriftszeilen für Versammlungsleitung und Protokollführung.

- **Rolle:** Mitglied mit `ausschuss.satzung`, `ausschuss.lesen` oder `ausschuss.vorlagen`. **Modul:** `ausschuss`.
- **Antwort `200`:** `application/pdf`
- **Fehler:** `403` ohne eines dieser Rechte, `404` für eine unbekannte oder fremde Sitzung, eine Ausschusssitzung, solange das Protokoll nicht abgeschlossen ist (`final`), bei ausgeschaltetem Modul und für ein Nicht-Mitglied, `429` beim Rate-Limit `committee_pdf`.

### GET /api/v1/g/{slug}/committee/sync

Was sich im Ausschuss der Gruppe seit dem letzten Abgleich geändert hat (#601): Sitzungen mit Rubriken und Teilnahme, Themen, Punkte, Beschlüsse, Aufgaben, Dokumente (nur die Angaben, die Datei lädt die App einzeln über `file_path`), Termine, die lesbaren Fassungen der Ordnungen und die abgeschlossenen Protokolle, dazu Einträge, die gelöscht wurden oder die die App nicht mehr halten darf. Die Grundlage der Offline-Ansicht des Ausschusses in der App. Gleich gebaut wie [`GET …/organisation/sync`](#get-apiv1gslugorganisationsync): Cursor, Vollabgleich ohne `since`, Deltas mit `since`. Punkte und Beschlüsse tragen `links`, ihre Verknüpfungen mit Projekten der Organisation (#772, [`CommitteeProjectLinkOut`](modelle.md#committeeprojectlinkout)); ohne `organisation.lesen` sind sie geschwärzt (`Verknüpftes Projekt`, ohne `project_id`, Stand und Übernahme), auch in `minutes` (`links`, `decision_links`). Wird eine Verknüpfung angelegt, geändert oder gelöscht, kommt der Punkt bzw. Beschluss neu im Abgleich. Sitzungen tragen zusätzlich `assembly`, `published_on`, `voters_present` und `guests`, Beschlüsse `kind`, `discharge_body` und `announced` (#755).

- **Rolle:** Mitglied mit `ausschuss.lesen`. **Modul:** `ausschuss`. Ist das Modul in der Gruppe ausgeschaltet, antwortet der Server mit `404`.
- **Query:** `since` = Cursor aus der vorigen Antwort (weggelassen oder leer: vollständiger Abgleich), `limit` = Einträge je Seite, 1 bis 1000, Standard 200 (Objekte aller Arten und Löschungen zusammen; die Protokolle der Sitzungen auf der Seite kommen zusätzlich).
- **Antwort `200`:** [`CommitteeSyncOut`](modelle.md#committeesyncout). Sitzungen kommen mit `rules`, Beschlüsse mit `majority`, `casting_vote` und `quorate` (#754); die Beschlussfähigkeit einer offenen Sitzung zählt die App aus Teilnahme und Regeln, bei geschlossenen steht sie in `minutes`. Die Arten sind `meeting` (mit `sections` und `attendance`), `topic`, `item`, `decision`, `task`, `document`, `appointment` und `bylaw_version`; Eltern stehen vor ihren Kindern (Sitzungen und Themen vor Punkten, Punkte vor Beschlüssen, Aufgaben und Dokumenten). Die Objekte kommen als einfache Zeilen: Zahlen, die die Seiten berechnen (Nummer eines Punktes, überfällig, der Tag, den eine Aufgabe vorschlägt, Hinweise zu Terminen), rechnet die App aus den Zeilen, die sie hält. Die Nummer eines Punktes ergibt sich aus `position` der Rubrik und `position` des Punktes (Platz unter den Punkten, die die App hält, ab 1). `minutes` enthält die abgeschlossenen Protokolle (Sitzung im Stand `signing` oder `final`) als Ganzes im Modell von `GET …/meetings/{meeting_id}/minutes`, gelesen aus dem Schnappschuss beim Abschluss und ohne vertrauliche Einträge; die App zeigt sie ohne weiteren Aufruf. Eine Sitzung, die nicht mehr geschlossen ist (Protokoll wieder geöffnet), kommt ohne Protokoll, die App verwirft dann das gehaltene. Namen (`display_name`, `label`) stehen so, wie sie bei der letzten Änderung des Objekts waren: Verlässt ein Mitglied die Gruppe, kommen die betroffenen Objekte neu, eine Umbenennung eines Mitglieds oder die neue Besetzung eines Sitzes erneuert sie erst beim nächsten Vollabgleich. Ein Verweis auf ein Objekt, das die App nicht hat (etwa `topic_id` eines vertraulichen Themas), wird ignoriert. Ein Objekt steht höchstens einmal je Seite mit seinem aktuellen Stand; stehen ein Löschvermerk und eine Änderung desselben Objekts auf einer Seite, gilt die Änderung. `has_more` wahr heißt: sofort mit `cursor` weiter abfragen.
  - **Vertrauliches kommt nie in den Abgleich**, auch nicht für Aufrufer mit `ausschuss.vertraulich`; es bleibt online abrufbar. Das betrifft vertrauliche Punkte und Themen, die Beschlüsse, Aufgaben und Dokumente eines vertraulichen Punktes und die vertraulichen Einträge der Protokolle. Wird ein Punkt (samt seinen Beschlüssen, Aufgaben und Dokumenten) oder ein Thema vertraulich, steht er für alle in `deleted`, die App löscht ihn. Wird er wieder öffentlich, kommt er als Änderung. Das gilt auch für einen Beschluss, eine Aufgabe oder ein Dokument, das auf einen vertraulichen Punkt verschoben wird, und für ein Objekt, das zwischen Auflisten und Laden vertraulich wurde (`deleted`). Online bleiben außerdem Geburtstage und der Verlauf: In `minutes` ist `birthdays` leer, `deferred_topics` und `wanted_topics` nennen nur Themen, die heute nicht vertraulich und noch vorhanden sind (der Abschluss-Stand der Online-Ansicht bleibt unverändert). Wird ein Punkt vertraulich oder wieder öffentlich, kommen die Beschlüsse, die einer seiner Beschlüsse ersetzt hat, neu, weil sich ihr `replaced_by_id` ändert.
  - **Vollabgleich** (ohne `since`): Art für Art in der Reihenfolge der Eltern vor den Kindern, jede nach `id`, `full` ist auf allen Seiten wahr. Nach der letzten Seite (`has_more` falsch) löscht die App alle Objekte des Ausschusses, die der Vollabgleich nicht genannt hat.
  - **Delta** (mit `since`): Einträge in der Reihenfolge ihrer Änderung. `deleted` nennt gelöschte Objekte mit ihrer Art. Eine gelöschte Sitzung nimmt ihre Rubriken, Teilnahme, Punkte, Beschlüsse, Aufgaben, Dokumente und Protokolle mit; ein Punkt, der vertraulich wurde, kommt mit seinen Beschlüssen, Aufgaben und Dokumenten einzeln.
  - **Rechte:** Eine Änderung der eigenen Rechte (Rolle, Rollenrechte, App-Admin aus der Anmeldung, #1120) macht den Cursor ungültig, ebenso ein neues oder ausgetretenes Mitglied der Gruppe, der Rollenwechsel anderer nicht (#1064), die App macht dann einen Vollabgleich.
- **Fehler:** `410` mit dem Code `cursor_expired`, wenn der Cursor unlesbar ist, aus der Zukunft stammt, älter ist als der Stand, ab dem die Gruppe Löschungen noch kennt (90 Tage), oder sich die Mitglieder der Gruppe oder die eigenen Rechte geändert haben. Die App macht dann einen vollständigen Abgleich ohne `since`. `422` für ein `limit` außerhalb des Bereichs. `401` ohne gültiges Token. `403` ohne `ausschuss.lesen`, etwa wenn dem Mitglied das Recht entzogen wurde: Die App löscht dann ihre Daten dieses Moduls für die Gruppe. `404` für ein Nicht-Mitglied und bei ausgeschaltetem Modul.

## Mitgliederverwaltung

### GET /api/v1/g/{slug}/register

Meldet, dass die Gruppe die Mitgliederverwaltung nutzt, und dient Clients als Prüfung, ob das Modul eingeschaltet ist und das Token es lesen darf. Die Kartei gehört dem Verein (dem Konto), alle Gruppen des Kontos mit eingeschaltetem Modul zeigen dieselbe (`scope` = `account`). Mehr gibt es bisher nicht, Mitglieder und alles Weitere folgen mit dem Meilenstein „Modul: Mitgliederverwaltung“ (#708 bis #727).

- **Rolle:** Mitglied mit `mitglieder.lesen` (Standardrollen Mitgliederwart, Ausschuss und Vorstand, nicht „Mitglied“). **Modul:** `mitglieder`.
- **Antwort `200`:** [`RegisterInfoOut`](modelle.md#registerinfoout).
- **Fehler:** `403` ohne `mitglieder.lesen`, `404`, wenn die Gruppe das Modul ausgeschaltet hat oder das Token kein Mitglied der Gruppe ist.

### GET /api/v1/g/{slug}/register/values

Liest die Wertelisten der Kartei: Status, Bereiche, Funktionen, Qualifikationen und Beziehungen (#710). Die Listen gehören dem Verein, alle Gruppen des Kontos mit dem Modul zeigen dieselben. Archivierte Einträge stehen mit `archived` = `true` dabei, `usage` zählt die Zeiträume (Status, Bereich, Funktion) und die Beziehungen, die den Eintrag benutzen. Eine Beziehungsart hat zusätzlich `reverse_name` (ihr Name von der anderen Seite) und `guardian` (Person A ist erziehungsberechtigt für Person B, #716). Ein Status hat `meaning`: Danach und nicht nach dem Namen richten sich Austritt, Löschfrist, Kennzahlen und Ehrungen (#1066).

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Query:** `kind` = nur diese Liste (`status`, `area`, `function`, `qualification`, `relation`), sonst alle.
- **Antwort `200`:** Liste von [`RegisterValueOut`](modelle.md#registervalueout), nach Art, Platz und Name. Der erste laufende Status eines Mitglieds in dieser Reihenfolge ist sein Hauptstatus.
- **Fehler:** `403` ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul oder für ein Nicht-Mitglied, `422` für ein unbekanntes `kind`.

### POST /api/v1/g/{slug}/register/values

Legt einen Eintrag am Ende seiner Liste an. Ein Bereich darf auf eine Gruppe des Kontos zeigen (`group_id`), eine Funktion auf eine Rolle einer Gruppe des Kontos (`role_id`). Das Setzen oder Ändern von `role_id` braucht zusätzlich `gruppe.rollen` in der Gruppe dieser Rolle (App-Admin zählt mit), das Entfernen nicht.

- **Rolle:** Mitglied mit `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Body:** [`RegisterValueIn`](modelle.md#registervaluein).
- **Antwort `201`:** [`RegisterValueOut`](modelle.md#registervalueout).
- **Fehler:** `403` (auch für eine Rolle, für die dir `gruppe.rollen` in ihrer Gruppe fehlt, und für jede Rolle von einem KI-Assistenten), `404` bei ausgeschaltetem Modul oder einer Gruppe oder Rolle eines anderen Kontos, `409` wenn der Name in der Liste schon steht (ohne Beachtung der Schreibweise), `422` für einen leeren oder zu langen Namen, eine Gruppe an einem Eintrag, der kein Bereich ist, eine Rolle an einem, der keine Funktion ist, `reverse_name` und `guardian` an einem Eintrag, der keine Beziehungsart ist, `meaning` oder `other_club` an einem, der kein Status ist, oder `association_name` an einem, der keine Funktion ist (oder über 120 Zeichen). `errors` nennt das Feld, auch bei einem vergebenen Namen (`name`).

### PUT /api/v1/g/{slug}/register/values/order

Setzt die Reihenfolge einer Liste. Die genannten Einträge stehen vorn in dieser Reihenfolge, nicht genannte folgen in ihrer bisherigen.

- **Rolle:** Mitglied mit `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Body:** [`RegisterValueOrder`](modelle.md#registervalueorder).
- **Antwort `200`:** die ganze Liste als [`RegisterValueOut`](modelle.md#registervalueout) in der neuen Reihenfolge.
- **Fehler:** `403`, `404` bei ausgeschaltetem Modul oder einer Id, die kein Eintrag dieser Liste des Vereins ist, `422` für eine doppelt genannte Id. `errors` nennt die Stelle in der Liste (`ids.1`).

### PATCH /api/v1/g/{slug}/register/values/{value_id}

Benennt einen Eintrag um, archiviert ihn (`archived` = `true`), stellt ihn wieder her (`false`) oder ändert Gruppe und Rolle. Ausgelassene Felder bleiben, `null` entfernt eine Gruppe oder Rolle. Das Setzen oder Ändern von `role_id` braucht zusätzlich `gruppe.rollen` in der Gruppe dieser Rolle (App-Admin zählt mit), das Entfernen nicht. Die Zeiträume zeigen auf den Eintrag, der neue Name gilt überall sofort; ein archivierter Eintrag bleibt an alten Zeiträumen und wird nur nicht mehr zur Auswahl angeboten. Zeigt ein Bereich auf eine andere Gruppe oder eine Funktion auf eine andere Rolle, folgen Mitgliedschaften und Rollen der verknüpften Personen sofort (#714, #1071). Eine neue `meaning` gilt ab sofort für Kennzahlen, Ehrungen und Löschfristen, beendet aber nichts, was neben dem Status läuft: Das tut nur das Eintragen eines Austritts (#1066).

- **Rolle:** Mitglied mit `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Body:** [`RegisterValuePatch`](modelle.md#registervaluepatch).
- **Antwort `200`:** [`RegisterValueOut`](modelle.md#registervalueout).
- **Fehler:** `403` (auch für eine neue Rolle ohne `gruppe.rollen` in ihrer Gruppe und wenn ein KI-Assistent die Rolle ändert oder entfernt), `404` für einen Eintrag, eine Gruppe oder Rolle eines anderen Kontos, `409` für einen Namen, den die Liste schon hat, `422` für einen leeren oder zu langen Namen oder einen Verweis, der nicht zur Art passt (auch `reverse_name` oder `guardian` an einem Eintrag, der keine Beziehungsart ist, `meaning` oder `other_club` an einem, der kein Status ist, oder `association_name` an einem, der keine Funktion ist).

### DELETE /api/v1/g/{slug}/register/values/{value_id}

Löscht einen Eintrag, den kein Zeitraum benutzt. Sonst archivieren.

- **Rolle:** Mitglied mit `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403`, `404` für einen Eintrag eines anderen Kontos, `409` mit der Zahl der Verwendungen im `message`, solange Status-, Bereichs- oder Funktionszeiträume oder Beziehungen den Eintrag benutzen.

### GET /api/v1/g/{slug}/register/fields

Listet die eigenen Felder der Kartei (#716), etwa „Konfektionsgröße“ oder „Führerschein“, in ihrer Reihenfolge. Die Felder gehören dem Verein, alle Gruppen des Kontos mit dem Modul zeigen dieselben. `usage` zählt die Personen mit einem Wert in diesem Feld. Ein Feld mit der Sichtbarkeit `bearbeiten` steht nur für Mitglieder mit `mitglieder.bearbeiten` in der Liste. Für alle anderen fehlt es beim Lesen, auch als Filter über seine Id (`404`).

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Antwort `200`:** Liste von [`FieldOut`](modelle.md#fieldout).
- **Fehler:** `403` ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul oder für ein Nicht-Mitglied.

### POST /api/v1/g/{slug}/register/fields

Legt ein Feld am Ende der Liste an. Bei der Art `choice` sind die Auswahlmöglichkeiten (`choices`) Pflicht, bei jeder anderen Art werden sie ignoriert.

- **Rolle:** Mitglied mit `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Body:** [`FieldIn`](modelle.md#fieldin).
- **Antwort `201`:** [`FieldOut`](modelle.md#fieldout).
- **Fehler:** `403` ohne `mitglieder.einrichten`, `404` bei ausgeschaltetem Modul, `409`, wenn der Name im Verein schon vergeben ist (ohne Beachtung der Schreibweise), `422` für einen leeren oder zu langen Namen, ein `choice`-Feld ohne Auswahlmöglichkeiten oder zu viele oder zu lange Auswahlmöglichkeiten, `409` mit `limit_reached`, wenn der Verein schon zu viele Felder hat. `errors` nennt bei einer zu langen oder doppelten Auswahlmöglichkeit ihre Stelle (`choices.1`).

### PUT /api/v1/g/{slug}/register/fields/order

Setzt die Reihenfolge der Felder. Die genannten Felder stehen zuerst in dieser Reihenfolge, nicht genannte folgen in ihrer alten.

- **Rolle:** Mitglied mit `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Body:** [`FieldOrder`](modelle.md#fieldorder).
- **Antwort `200`:** die ganze Liste als [`FieldOut`](modelle.md#fieldout) in der neuen Reihenfolge.
- **Fehler:** `403`, `404` bei ausgeschaltetem Modul oder für eine Id, die kein Feld des Vereins ist, `422` für eine doppelt genannte Id. `errors` nennt die Stelle in der Liste (`ids.1`).

### PATCH /api/v1/g/{slug}/register/fields/{field_id}

Benennt ein Feld um oder ändert seine Auswahlmöglichkeiten und seine Sichtbarkeit. Ausgelassene Felder bleiben. Die Art lässt sich nicht ändern.

- **Rolle:** Mitglied mit `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Body:** [`FieldPatch`](modelle.md#fieldpatch).
- **Antwort `200`:** [`FieldOut`](modelle.md#fieldout).
- **Fehler:** `403`, `404` bei ausgeschaltetem Modul oder für ein Feld eines anderen Vereins, `409` für einen vergebenen Namen oder eine Auswahlmöglichkeit, die noch Werte benutzen, `422` für ungültige Eingaben oder eine andere `kind` als die gespeicherte.

### DELETE /api/v1/g/{slug}/register/fields/{field_id}

Löscht ein Feld samt allen seinen Werten.

- **Rolle:** Mitglied mit `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403`, `404` bei ausgeschaltetem Modul oder für ein Feld eines anderen Vereins.

### POST /api/v1/g/{slug}/register/import/analyze

Prüft Mitgliederlisten eines anderen Programms, etwa Commusic, mit der Kartei und meldet, was `apply` tun würde (#722). Es wird nichts geändert, die Dateien werden nicht gespeichert.

- **Rolle:** Mitglied mit `mitglieder.einrichten` und `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Body:** `multipart/form-data`

| Feld | Pflicht | Bedeutung |
|---|---|---|
| `files` | ja | alle Listen auf einmal, mehrfach gesendet: CSV (UTF-8 oder Windows-1252, Trennzeichen wird erkannt) oder Excel (`.xlsx`, alle Blätter). Die erste Zeile enthält die Überschriften. Höchstens 20 Dateien mit zusammen 100 Blättern, 2.000 Zeilen je Datei und 5.000 zusammen |
| `options` | nein | JSON-Objekt mit den Entscheidungen, siehe unten. Ohne gilt, was eindeutig ist oder im letzten Import gewählt wurde, alles andere bleibt offen |

Felder von `options` (alle optional, unbekannte ergeben `422`):

| Feld | Typ | Bedeutung |
|---|---|---|
| `columns` | Objekt | Name der Liste auf `{Spaltenindex als Text: Rolle}`. Eine genannte Liste wird genau mit diesen Spalten gelesen |
| `values` | Objekt[] | `{"kind": …, "source": …, "target": …}`: wofür ein Name der Listen steht. `target` ist `new`, `skip` oder die Id aus `values[].options`. `kind` = `status` mit leerer `source` gibt allen neuen Personen den Status, bei denen keine Liste etwas zu Status, Bereich oder Funktion sagt |
| `salutations` | Objekt | Anrede der Listen auf `keep`, `empty`, `Frau` oder `Herr` |
| `people` | Objekt | Schlüssel einer Frage (`questions[].key`) auf `new`, `skip` oder den Schlüssel eines Kandidaten |
| `left_out` | Text[] | Schlüssel von Personen (`people[].key`), die nicht übernommen werden |
| `overwrite` | Ja/Nein | abweichende Daten der Listen ersetzen die in Tutti, Standard `false` |
| `checked` | Text | `digest` des Berichts, den der Nutzer gesehen hat. `apply` antwortet mit `409`, wenn es etwas anderes schreiben würde |

Rollen einer Spalte: `number` (Mitgliedsnummer), `last_name`, `first_name`, `salutation`, `birth_name`, `birth_date`, `birth_place`, `street`, `postal_code`, `city`, `district`, `country`, `occupation`, `remark`, `phone`, `mobile`, `fax`, `email`, `status`, `area`, `function`, `association_name` (Verbandsbezeichnung der Funktion davor, oder danach, wenn die Liste mit ihr beginnt), `instrument`, `qualification`, `since` und `until` (erster und letzter Tag des Werts in der Spalte davor), `status_since`, `area_since` und `function_since` (die Überschrift nennt den Status, Bereich oder die Funktion, die Zelle den ersten Tag oder nur „ja“, „x“ oder „WAHR“). Mehrere `remark` werden zusammengefügt. `sheets[].unused` nennt gefüllte Spalten, die nicht übernommen werden: ohne Rolle, `since` oder `until` ohne Wert in der Spalte davor und eine zweite Spalte derselben Angabe mit anderem Inhalt.

- **Verhalten:**
  - Zeilen aller Listen werden zu einer Person zusammengeführt: über die Mitgliedsnummer, sonst über gleichen Namen und passendes Geburtsdatum. In `questions` steht eine Zeile und bleibt ohne Entscheidung draußen, wenn es mehrere Personen mit dem Namen gibt, nur eine ähnliche Schreibweise, den Namen schon mit einer anderen Mitgliedsnummer, die Nummer schon bei jemand anderem oder wenn die Daten einer Person mit diesem Namen gelöscht wurden. Wer mit `new` kommt und eine vergebene Nummer hat, bekommt die nächste freie (`warnings`).
  - Vorhandene Daten gewinnen: Leere Felder werden gefüllt, abweichende nur gemeldet (`warnings`) oder mit `overwrite` ersetzt. Kontakte, Status, Bereiche, Funktionen, Instrumente und Qualifikationen kommen nur dazu. Ein Zeitraum, der in Tutti schon beendet ist, kommt nicht wieder. Ein Austritt oder Tod beendet alles Laufende. Läuft in Tutti noch etwas oder endet es erst nach diesem Tag, wird er nur mit `overwrite` übernommen, auch wenn der Austritt schon in Tutti steht und nur sein Tag fehlt. Dieselben Listen ein zweites Mal ändern deshalb nichts.
  - Ohne `columns` entscheidet zuerst die Wahl aus dem letzten Import, dann eine Überschrift aus einer festen Liste, dann der genaue Name eines vorhandenen Status, Bereichs oder einer Funktion, auch mit „seit“, „ab“, „von“ oder „bis“ dahinter (Groß- und Kleinschreibung, Leerraum und Satzzeichen zählen nicht). „Fördernd seit“ gilt nur in der Liste von Commusic, erkannt an genau ihren sieben Überschriften. Alles andere bleibt draußen und steht in `sheets[].unused`, auch ein Name, den es als Status und als Bereich gibt, „Nummer“ direkt nach „Straße“ (vielleicht die Hausnummer) und Zellen rechts der Überschriften (`(Spalte 6)`).
  - Ein Name in den Zellen wird nur zugeordnet, wenn er genau so in der Werteliste steht. Sonst ist `values[].target` leer, der Name bleibt draußen, bis er mit `values` zugeordnet ist. Angelegt wird ein Wert nur mit `new`.
  - Unter dem Namen eines Werts zählen nur ein Tag und ein Ja. „nein“, „FALSCH“, „0“ und „-“ geben nichts. Jeder andere Text, auch eine Jahreszahl allein, gibt nichts und steht in `warnings`. Lässt sich „Seit“ oder „Bis“ nicht lesen, bleibt der Wert weg. Dasselbe gilt für einen Wert, der laut „Bis“ schon beendet ist. Endet er erst später, kommt er ohne das Ende herein, mit Hinweis („heute“ gilt als laufend).
  - „Austritt“, „Austrittsdatum“, „Ausgetreten am“, „Verstorben am“ und „Sterbedatum“ stehen für den Status, der den Austritt oder Tod bedeutet. Sie zählen auch, wenn der Name offen ist oder mit `skip` draußen bleibt.
  - **Was beendet ist, kommt nicht als laufend herein.** Je Person zählt, was alle Listen und die Kartei sagen: ein Austritt, ein letzter Tag, ein „nein“ oder eine unklare Zelle unter dem Namen eines Werts, ein Status, den noch niemand zugeordnet hat, und ein Austritt, den Tutti schon kennt. Auch Zeilen mit offener Frage zählen bei allen, die gemeint sein können. Ein Status, ein Bereich oder eine Funktion kommt nur herein, wenn nichts davon dagegen spricht, wenn der erste Tag nachweislich danach liegt oder wenn der Austritt mit übernommen wird und den Zeitraum beendet. Sonst steht in `warnings`, was draußen bleibt und warum. Hat nach einem Austritt wieder etwas begonnen, bleibt der Austritt weg, mit Hinweis. Ein Austritt nach dem Tod oder ein Tod ohne Tag neben einem Austritt mit Tag kommt herein, `warnings` bittet darum, beides zu prüfen.
  - Nennen die Listen für denselben Wert mehrere erste Tage, kommt der früheste herein, gegen den nichts spricht, `warnings` nennt auch die anderen. Steht der Wert mit einem anderen Tag in Tutti, bleibt er dort, wie er ist, mit Hinweis.
  - Eine leere Zelle gibt nie einen Status, einen Bereich oder einen Austritt. Eine neue Person ohne Status kommt ohne in die Kartei, mit Hinweis in `warnings`. Sagt keine Liste etwas zu Status, Bereich oder Funktion, zählt sie zu dem Eintrag in `values` mit leerer `source`, sein `target` ist ohne Wahl `skip`.
  - Ein fehlender erster Tag bleibt `null`. Eine Zelle, die sich nicht lesen lässt, steht in `warnings`, der Rest der Zeile wird übernommen. Dasselbe gilt für einen Tag, den die Kartei nicht annimmt, etwa mit dem Jahr 0026: Möglich sind Tage ab dem Jahr 1000, bei Qualifikationen ab 1900, jeweils bis 100 Jahre nach heute. Dort stehen auch ein fehlender Vor- oder Nachname und eine Qualifikation mit einem Tag in der Zukunft, die draußen bleibt.
  - Bei sehr vielen Namen vergleicht Tutti nicht mehr alle auf ähnliche Schreibweisen, das steht dann in `notices`.
  - Instrumente werden über den Instrumentenkatalog samt Synonymen gefunden, unbekannte bleiben draußen, bis sie zugeordnet sind. Eine Funktion mit einer Rolle, die der Aufrufende nicht vergeben darf, bleibt mit Hinweis (`note`) draußen.
  - Personen, deren Daten nach Ablauf der Frist gelöscht wurden, kommen nicht wieder (`dropped`, ohne Mitgliedsnummer als Frage).
- **Antwort `200`:** [`RegisterImportResult`](modelle.md#registerimportresult) mit `outcome` = `null`.
- **Fehler:** `422` für eine nicht lesbare Datei (die Meldung nennt sie), zu viele Dateien oder Zeilen und fehlerhafte `options`, `403` ohne eines der beiden Rechte, `404` bei ausgeschaltetem Modul oder für ein Nicht-Mitglied, `429` beim Limit „upload“ (300 je Stunde und Nutzer, gemeinsam mit den anderen Uploads). `errors` nennt die Stelle der Datei (`files.1`) oder den Weg in `options` (`options.columns.<Blatt>.<Spalte>`).

### POST /api/v1/g/{slug}/register/import/apply

Prüft die Listen wie `analyze` und schreibt das Ergebnis in **einer Transaktion**: neue Werte in den Wertelisten, Personen, Kontakte, Zeiträume und Instrumente. Der Verlauf jeder Person bekommt den Eintrag `imported`. Tutti merkt sich Spalten, Zuordnungen und Entscheidungen, die vom Vorschlag abweichen, für den nächsten Import. Offenes und die Antwort zu den Personen ohne Angabe merkt es sich nicht. Es schreibt immer nur ein Import je Verein.

- **Rolle, Body, Verhalten:** wie bei `analyze`. Offene Fragen verhindern den Import nicht, ihre Zeilen bleiben draußen.
- **Antwort `200`:** [`RegisterImportResult`](modelle.md#registerimportresult), `outcome` nennt, was geschrieben wurde, und unter `problems`, was eine Regel abgelehnt hat.
- **Fehler:** wie bei `analyze`, dazu `409` mit `version_conflict`, wenn sich die Kartei seit dem Bericht `checked` geändert hat. Es wurde nichts geschrieben, die App prüft neu.

### POST /api/v1/g/{slug}/register/import/photos

Übernimmt Fotos aus einer ZIP-Datei. Jedes Bild heißt wie die Mitgliedsnummer (`12.jpg`), Ordner in der Datei spielen keine Rolle. Gespeichert wird wie bei einem einzelnen Foto eine verkleinerte Fassung ohne Metadaten.

- **Rolle:** wie bei `analyze`. **Modul:** `mitglieder`.
- **Body:** `multipart/form-data` mit `file` (ZIP, höchstens 1.000 Bilder zu je 15 MB) und `replace` (`true` ersetzt vorhandene Fotos, Standard `false`).
- **Antwort `200`:** [`RegisterPhotoImportResult`](modelle.md#registerphotoimportresult). Bilder ohne passende Nummer, unlesbare Dateien und ein voller Speicher stehen in `problems`, der Rest ist gespeichert.
- **Fehler:** `422` für eine Datei, die kein ZIP ist oder zu viele Bilder enthält, sonst wie bei `analyze`. `errors` nennt `file`.

### POST /api/v1/g/{slug}/register/import/history/analyze

Prüft eine Arbeitsmappe mit der Geschichte der Mitglieder und meldet, was `apply` tun würde (#1376): Zeiträume samt Ende, Ehrungen, Qualifikationen, Beziehungen, weitere Stammdaten, Beiträge und Bankdaten. Es wird nichts geändert, die Dateien werden nicht gespeichert. Blätter und Spalten beschreibt [Mitglieder aus einem anderen Programm übernehmen](../mitglieder-import.md).

- **Rolle:** Mitglied mit `mitglieder.einrichten` und `mitglieder.bearbeiten`. Beiträge und Bankdaten brauchen zusätzlich `mitglieder.beitraege`, ohne dieses Recht bleiben ihre Blätter weg und `notices` sagt es. **Modul:** `mitglieder`.
- **Body:** `multipart/form-data`

| Feld | Pflicht | Bedeutung |
|---|---|---|
| `files` | ja | die Arbeitsmappe (`.xlsx`) oder je Blatt eine CSV-Datei mit dem Namen des Blatts. Höchstens 20 Dateien, 100 Blätter, 2.000 Zeilen je Blatt und 5.000 zusammen |
| `options` | nein | JSON-Objekt mit den Entscheidungen, siehe unten |

Felder von `options` (alle optional, unbekannte ergeben `422`):

| Feld | Typ | Bedeutung |
|---|---|---|
| `names` | Objekt[] | `{"kind": …, "source": …, "target": …}`: wofür ein Name der Mappe steht. `target` ist `new`, `skip` oder die Id aus `names[].options`. `kind` wie in [`HistoryNameOut`](modelle.md#historynameout); `instrument` und `relation` lassen sich nicht mit `new` anlegen |
| `fees_from` | Datum | erster Tag der Beiträge, deren Zeile keinen nennt. Ohne ihn bleiben sie weg |
| `checked` | Text | `digest` des Berichts, den der Nutzer gesehen hat. `apply` antwortet mit `409`, wenn es etwas anderes schreiben würde |

- **Verhalten:**
  - Personen werden nur über die Mitgliedsnummer gefunden. Zeilen ohne passende Person, mit einem anderen Namen als in Tutti oder mit unlesbaren Zellen stehen in `dropped`.
  - Was in Tutti steht, bleibt. `change` füllt nur Leeres: Beginn und Bemerkung eines Zeitraums, Tage und Bemerkung einer Qualifikation, leere Stammdaten. `same` ist schon da. Weicht etwas ab, nennt `reason` die Felder (`skip`, oder `change`, wenn daneben etwas gefüllt wird). Dieselbe Mappe ein zweites Mal ändert deshalb nichts.
  - Ein Status, der einen Austritt oder Tod bedeutet, bleibt weg, wenn daneben etwas anderes läuft, und umgekehrt (`skip` mit `reason`), ebenso ein Austritt, mit dem Beiträge enden würden. Der Import beendet nichts stillschweigend.
  - Unbekannte Namen stehen auf `new`, unbekannte Instrumente und Beziehungen sind offen (`target` leer) und bleiben bis zur Zuordnung weg.
  - Die Notiz einer Person und ihre IBAN stehen nicht im Bericht, die IBAN nur als Hinweis mit den letzten vier Stellen.
- **Antwort `200`:** [`RegisterHistoryResult`](modelle.md#registerhistoryresult) mit `outcome` = `null`.
- **Fehler:** `422` für eine nicht lesbare Datei, eine Mappe ohne bekanntes Blatt, ein Blatt ohne nötige Spalte, zu viele Zeilen und fehlerhafte `options`, `403` ohne eines der beiden Rechte, `404` bei ausgeschaltetem Modul oder für ein Nicht-Mitglied, `429` beim Limit „upload“.

### POST /api/v1/g/{slug}/register/import/history/apply

Prüft die Mappe wie `analyze` und schreibt das Ergebnis in **einer Transaktion**, dazu neue Werte, Ehrungen und Beitragsarten. Der Verlauf jeder Person bekommt den Eintrag `imported`. Es schreibt immer nur ein Import je Verein.

- **Rolle, Body, Verhalten:** wie bei `history/analyze`. Offene Namen verhindern den Import nicht, ihre Zeilen bleiben weg.
- **Antwort `200`:** [`RegisterHistoryResult`](modelle.md#registerhistoryresult), `outcome` nennt, was geschrieben wurde, und unter `problems`, was eine Regel abgelehnt hat.
- **Fehler:** wie bei `history/analyze`, dazu `409` mit `version_conflict`, wenn sich die Kartei seit dem Bericht `checked` geändert hat. Es wurde nichts geschrieben.

### GET /api/v1/g/{slug}/register/people

Listet die Personen der Kartei (#711). Die Kartei gehört dem Verein, alle Gruppen des Kontos mit dem Modul zeigen dieselben Personen. Hauptstatus, Bereiche und Alter gelten für den Tag `on`. `has_photo` sagt, ob für den Aufruf ein Foto der Person vorliegt (#716). `minor` und `guardian_missing` markieren Minderjährige ohne Erziehungsberechtigte (#716).

**Brechende Änderung (#1275):** `status`, `area`, `function`, `instrument` und `field` enden auf `_id`.

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Query:** `q` = Suchwörter, jedes muss in Vorname, Nachname, Geburtsname, Mitgliedsnummer, Ort oder einem Kontakt vorkommen (ohne Beachtung der Schreibweise, höchstens 200 Zeichen); `status_id`, `area_id`, `function_id` = nur Personen, die diesen Wert (Id aus `/register/values`) am Tag `on` laufen haben; `instrument_id` = nur Personen, die dieses Instrument (Id des Katalogs) spielen; `field_id` und `field_value` = nur Personen, deren eigenes Feld (Id aus `/register/fields`) den Wert `field_value` hat (Text, Zahl, `JJJJ-MM-TT`, `1`/`0` oder der Name einer Auswahl; `0` gilt auch für Personen ohne Wert, höchstens 500 Zeichen); `on` = Stichtag der Filter, Standard heute; `sort` = `number` (Standard), `name`, `city`, `age` oder `status`, ein vorangestelltes `-` kehrt um; `page` ab 1 (Standard 1, eine zu große Seite liefert die letzte); `per_page` = 10, 25 (Standard), 50 oder 100; `unguarded` = `true` zeigt nur Minderjährige ohne Beziehung einer Art mit `guardian` (Standard `false`); `incomplete` = nur Personen, denen etwas fehlt (#722): `contacts` ohne jede Kontaktangabe, `mandate` mit Zahlungsart Lastschrift ohne Mandat (braucht `mitglieder.beitraege`, sonst `403`), `any` eins von beiden (ohne dieses Recht nur die Kontakte); `former` = `true` zeigt auch Personen, deren laufender Status am Tag `on` `left` oder `deceased` bedeutet, sonst fehlen sie (Standard `false`, #724); ist `status` gesetzt, gilt `former` nicht und die Liste zeigt genau diesen Status. Personen mit dem Status „Extern“ (außerhalb des Vereins, kein Mitglied) stehen in der Liste wie alle anderen und lassen sich über `status` filtern.

- **Query:** `q` = Suchwörter, jedes muss in Vorname, Nachname, Geburtsname, Mitgliedsnummer, Ort oder einem Kontakt vorkommen (ohne Beachtung der Schreibweise, höchstens 200 Zeichen); `status`, `area`, `function` = nur Personen, die diesen Wert (Id aus `/register/values`) am Tag `on` laufen haben; `instrument` = nur Personen, die dieses Instrument (Id des Katalogs) spielen; `field` und `field_value` = nur Personen, deren eigenes Feld (Id aus `/register/fields`) den Wert `field_value` hat (Text, Zahl, `JJJJ-MM-TT`, `1`/`0` oder der Name einer Auswahl; `0` gilt auch für Personen ohne Wert, höchstens 500 Zeichen); `on` = Stichtag der Filter, Standard heute; `sort` = `number` (Standard), `name`, `city`, `age` oder `status`, ein vorangestelltes `-` kehrt um; `page` ab 1 (Standard 1, hinter der letzten Seite ist `items` leer); `per_page` = 1 bis 200 (Standard 50); `unguarded` = `true` zeigt nur Minderjährige ohne Beziehung einer Art mit `guardian` (Standard `false`); `former` = `true` zeigt auch Personen, deren laufender Status am Tag `on` `left` oder `deceased` bedeutet, sonst fehlen sie (Standard `false`, #724); ist `status_id` gesetzt, gilt `former` nicht und die Liste zeigt genau diesen Status. Personen mit dem Status „Extern“ (außerhalb des Vereins, kein Mitglied) stehen in der Liste wie alle anderen und lassen sich über `status_id` filtern.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`PersonPageOut`](modelle.md#personpageout).
- **Fehler:** `403` ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul oder für ein Nicht-Mitglied, `404` für ein Feld in `field_id`, das es im Verein nicht gibt oder das der Aufruf nicht sehen darf (Sichtbarkeit `bearbeiten` ohne `mitglieder.bearbeiten` oder `mitglieder.einrichten`), `422` für eine unbekannte Sortierung, eine Seitengröße außerhalb von 1 bis 200 oder eine ungültige Id oder ein ungültiges Datum.

### POST /api/v1/g/{slug}/register/people

Legt eine Person an, auf Wunsch mit Kontakten und einem ersten Status. Ohne `member_number` vergibt die Kartei die nächste freie Nummer. Gibt es schon eine Person mit gleichem Vor- und Nachnamen (ohne Beachtung der Schreibweise) und gleichem Geburtsdatum, antwortet die Anfrage mit `409`, außer `confirm_duplicate` ist `true`. Ohne Geburtsdatum gilt nie jemand als Duplikat.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Body:** [`PersonIn`](modelle.md#personin).
- **Antwort `201`:** [`RegisterPersonOut`](modelle.md#registerpersonout) der neuen Person.
- **Fehler:** `403` ohne `mitglieder.bearbeiten`, `404` bei ausgeschaltetem Modul oder einem `initial_status_id`, der kein Status dieses Vereins ist, `409` für eine vergebene Mitgliedsnummer oder ein nicht bestätigtes Duplikat (`already_exists` bzw. `possible_duplicate` mit `detail.duplicates` = `[{id, member_number, name}]`), `422` ohne Vor- und Nachnamen, für zu lange Texte, ein Geburtsdatum in der Zukunft, einen ungültigen Kontakt (leer, zu lang, unbekannte Art, E-Mail ohne gültige Adresse) oder mehr als 50 Kontakte. `errors` nennt das Feld, bei einem Kontakt mit seiner Stelle in der Liste (`contacts.0.value`), bei fehlendem Vor- und Nachnamen `first_name`. Ein archivierter Status ist `409` mit `archived`.

### GET /api/v1/g/{slug}/register/people/{person_id}

Liest das Stammblatt einer Person mit Kontakten, Status, Bereichen, Funktionen und Instrumenten sowie der Zeit, die für Ehrungen zählt (`active_years`, #712). `current`, `age` und `main_status` gelten für den Tag `on`.

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Query:** `on` = Stichtag, Standard heute.
- **Antwort `200`:** [`RegisterPersonOut`](modelle.md#registerpersonout). `memo` ist `null` für jeden ohne `mitglieder.bearbeiten`. `photo` nennt das Foto, das der Aufruf bekommt (`null` ohne), `fields` die eigenen Felder der Kartei mit den Werten der Person (#716); Felder mit Sichtbarkeit `bearbeiten` stehen nur für `mitglieder.bearbeiten`. `minor` und `guardian_missing` (Minderjähriger ohne Erziehungsberechtigte) kommen aus dem Geburtsdatum und den Beziehungen, die Beziehungen selbst liefert `GET …/people/{person_id}/relations`.
- **Fehler:** `403` ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul, für eine unbekannte Person oder eine Person eines anderen Vereins (gleiche Antwort).

### PATCH /api/v1/g/{slug}/register/people/{person_id}

Ändert Stammdaten, Mitgliedsnummer oder Kontakte. Ausgelassene Felder bleiben, `null` leert einen Text oder ein Datum. `contacts` ersetzt die ganze Liste der Kontakte (die Reihenfolge der Liste bleibt erhalten), eine ausgelassene Liste lässt sie unverändert, `[]` leert sie.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Body:** [`PersonPatch`](modelle.md#personpatch).
- **Antwort `200`:** [`RegisterPersonOut`](modelle.md#registerpersonout).
- **Fehler:** `403` ohne `mitglieder.bearbeiten`, `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person, `409` für eine vergebene Mitgliedsnummer, `422` für eine leere Mitgliedsnummer (`null` oder länger als 32 Zeichen), fehlende Vor- und Nachnamen, zu lange Texte, ein Geburtsdatum in der Zukunft oder einen ungültigen Kontakt. `errors` nennt das Feld wie beim Anlegen.

### DELETE /api/v1/g/{slug}/register/people/{person_id}

Löscht eine Person mit Kontakten, Zeiträumen und Instrumenten. Im Verlauf bleibt nur die Mitgliedsnummer, kein Name und keine Geburtsdaten. Seit #1152 wird dabei aufgeräumt, was andere Module über die Person gespeichert haben, siehe [`GET …/people/{person_id}/erasure`](#get-apiv1gslugregisterpeopleperson_iderasure).

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Query:** `remove` (Text, mehrfach, höchstens 20, neu #1152): Funde, die ganz gelöscht statt geleert werden, als `key`. Möglich ist `helpers` (die Helferkarte).
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `mitglieder.bearbeiten` und immer für einen Aufruf über den MCP-Server (KI-Assistent, #1078), `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person, `409` (`in_use`) solange die Person noch etwas ausgeliehen hat; der Text im `message` nennt Anzahl und Modul und rät, stattdessen einen Austritt einzutragen (Status „Ausgetreten“), `422` für einen unbekannten Wert in `remove`. `errors` nennt dessen Stelle (`remove.1`).

### GET /api/v1/g/{slug}/register/people/{person_id}/erasure

Nennt, was andere Module über eine Person gespeichert haben und was damit beim Löschen (`DELETE …/people/{person_id}`) oder beim Entfernen der Daten (`POST …/privacy/{person_id}/erase`) geschieht (#1152). Ändert nichts. Gezählt wird in allen Gruppen des Vereins, auch bei ausgeschaltetem Modul.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten` oder `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Antwort `200`:** [`ErasureCheckOut`](modelle.md#erasurecheckout). Bei `blocked` = `true` lehnt das Löschen mit `409` ab, bis die offenen Ausleihen zurück oder ausgebucht sind. Ausleihen ohne Verbindung zur Kartei mit genau gleichem Namen stehen als Hinweis dabei (`stays` = `true`), sie werden nicht geändert.
- **Fehler:** `401` ohne gültiges Token, `403` ohne eines der beiden Rechte, `404` bei ausgeschaltetem Modul, für ein Nicht-Mitglied oder für eine fremde oder unbekannte Person.

### GET /api/v1/g/{slug}/register/sync

Was sich in der Kartei seit dem letzten Abgleich geändert hat (#726): neue und geänderte Personen als ganzes Stammblatt, dazu die gelöschten Personen. Die Grundlage der Offline-Ansicht der Kartei in der App. Gleich gebaut wie [`GET …/committee/sync`](#get-apiv1gslugcommitteesync): Cursor, Vollabgleich ohne `since`, Deltas mit `since`. Die Kartei gehört dem Verein, die Nummern zählen am Konto: Jede Gruppe des Vereins mit eingeschaltetem Modul liefert dieselben Personen.

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`. Ist das Modul in der Gruppe ausgeschaltet, antwortet der Server mit `404`.
- **Query:** `since` = Cursor aus der vorigen Antwort (weggelassen oder leer: vollständiger Abgleich), `limit` = Personen und Löschungen je Seite, 1 bis 500, Standard 100.
- **Antwort `200`:** [`RegisterSyncOut`](modelle.md#registersyncout).
  - **Stammblatt:** Jede Person kommt als ganzes [`RegisterPersonOut`](modelle.md#registerpersonout) und ersetzt den gespeicherten Stand ganz, auch wenn nur ein Teil (etwa ein Kontakt oder ein Status) geändert wurde. `memo` und `access_link` sind immer `null`, auch mit `mitglieder.bearbeiten`: Die App hält weder Notiz noch Zugangslink. Eigene Felder mit Sichtbarkeit `bearbeiten` und das Foto einer Person, die es nicht freigegeben hat, kommen nur mit `mitglieder.bearbeiten`.
  - **Nicht im Abgleich:** Bankdaten, Beiträge, Ehrungen, Qualifikationen und Beziehungen; sie bleiben online abrufbar.
  - **Stichtag:** `age`, `minor`, `main_status`, `current` und `active_years` gelten für den Tag der Antwort (`on`). Die App rechnet sie bei Bedarf aus Geburtsdatum und Zeiträumen neu.
  - **Vollabgleich** (ohne `since`): alle Personen, nach `id` geordnet, `full` ist auf allen Seiten wahr. Nach der letzten Seite (`has_more` falsch) löscht die App alle Personen, die der Vollabgleich nicht genannt hat. Der Cursor der letzten Seite geht in Deltas über und enthält, was sich während des Vollabgleichs geändert hat.
  - **Delta** (mit `since`): Personen und Löschungen in der Reihenfolge ihrer Änderung. `deleted` nennt gelöschte Personen mit `kind` = `person` und `id`.
  - **Rechte:** Eine Änderung der eigenen Rechte (Rolle, Rollenrechte, App-Admin aus der Anmeldung, #1120) macht den Cursor ungültig, ebenso ein neues oder ausgetretenes Mitglied der Gruppe, der Rollenwechsel anderer nicht (#1064), weil Memo, eigene Felder und Fotos vom Recht des Aufrufers abhängen. Der Cursor gehört der Gruppe, in der er ausgegeben wurde.
- **Fehler:** `410` mit dem Code `cursor_expired`, wenn der Cursor unlesbar ist, aus der Zukunft stammt, älter ist als der Stand, ab dem der Verein Löschungen noch kennt (90 Tage), oder sich die Mitglieder der Gruppe oder die eigenen Rechte geändert haben. Die App macht dann einen vollständigen Abgleich ohne `since`. `422` für ein `limit` außerhalb des Bereichs. `401` ohne gültiges Token. `403` ohne `mitglieder.lesen`: Die App löscht dann ihre Kartei dieses Vereins. `404` für ein Nicht-Mitglied, ein fremdes Konto und bei ausgeschaltetem Modul.

### GET /api/v1/g/{slug}/register/upcoming

Was in der Kartei ansteht, dasselbe wie „Demnächst“ auf der Startseite (#727): Geburtstage und Jubiläen der nächsten 14 Tage, Ehrungen, die dieses Jahr fällig sind, Nachweise, die bald ablaufen, und je nach Recht Mandate, offene Hinweise und Löschfristen. Die Jahre eines Jubiläums zählen wie bei den Ehrungen: nur Zeiträume mit `counts_for_honours`, frühere Mitgliedschaften mit, Unterbrechungen und die Zeit nach einem Austritt nicht (#1069). Geburtstage stehen nur bei Personen mit der Einwilligung „Geburtstag in Listen“. Es wird nichts gespeichert.

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Teile nach Recht:** `mandates` (Lastschriftmandate, die in den nächsten 60 Tagen ablaufen) nur mit `mitglieder.beitraege`, `open_changes` (offene Hinweise „Geänderte Daten“) nur mit `mitglieder.bearbeiten`, `erasures_due` (Personen, deren Aufbewahrungsfrist vorbei ist) nur mit `mitglieder.einrichten`. Ohne das Recht ist der Teil leer bzw. `0`, ohne dass ein Fehler kommt. `qualifications` hat höchstens 8 Einträge.
- **Antwort `200`:** [`UpcomingOut`](modelle.md#upcomingout).
- **Fehler:** `401` ohne gültiges Token, `403` ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul oder für ein Nicht-Mitglied.

### GET /api/v1/g/{slug}/register/lists/{list_kind}

Baut eine der Listen des Vorstands als Tabelle aus Text (#727), so wie Seite, CSV und PDF sie zeigen. Die Personen kommen aus denselben Filtern wie die Mitgliederliste. Einwilligungen und Freigaben entscheiden, was erscheint: Geburtstage, runde Geburtstage und Jubiläen (auch Hochzeitstage) nur von Personen mit der Einwilligung „Geburtstag in Listen“, die Telefonliste nur Nummern, die an den Verein oder den Verband weitergegeben werden dürfen (nie „Nur Vorstand“). Die Mitgliedsjahre der Jubiläen zählen wie bei [`upcoming`](#get-apiv1gslugregisterupcoming) (#1069). Bankdaten und Notiz (`memo`) enthält keine Liste. Es wird nichts gespeichert.

**Brechende Änderung (#1275):** `status`, `area`, `function` und `instrument` enden auf `_id`, `first` und `last` heißen `starts_on` und `ends_on`.

**Brechende Änderung (#1285):** Auch in der Antwort heißen `first` und `last` jetzt `starts_on` und `ends_on`.

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Pfad:** `list_kind` = `address` (Adressliste), `phone` (Telefonliste), `birthdays` (Geburtstage), `round_birthdays` (runde Geburtstage eines Kalenderjahrs, #1438: 50, 60, 70, danach jedes fünfte Jahr), `anniversaries` (Jubiläen), `areas` (Mitglieder je Bereich) oder `report` (Verbandsmeldung).
- **Query, alle optional:** `q` (Suchworte, höchstens 200 Zeichen), `status_id`, `area_id`, `function_id`, `instrument_id` (je die Id eines Eintrags der Werteliste), `on` (Stichtag der Filter, Standard heute), `starts_on` und `ends_on` (Zeitraum, nur für `birthdays` und `anniversaries`), `year` (Kalenderjahr 1900 bis 2200, nur für `round_birthdays`, Standard ist das Jahr von `on`). Ohne `starts_on`/`ends_on` gilt bei `birthdays` heute bis 90 Tage später, bei `anniversaries` das laufende Jahr; der Zeitraum endet spätestens zwei Jahre nach `starts_on`, `ends_on` vor `starts_on` wird auf `starts_on` angehoben. Die Liste hat höchstens 1000 Personen (bei `report` alle), `note` nennt eine Kürzung.
- **Antwort `200`:** [`RegisterListOut`](modelle.md#registerlistout), `starts_on` und `ends_on` nennen den Zeitraum, der gilt, bei `round_birthdays` den 1. Januar und den 31. Dezember.
- **Fehler:** `401` ohne gültiges Token, `403` ohne `mitglieder.lesen`, `404` für eine unbekannte Art, bei ausgeschaltetem Modul oder für ein Nicht-Mitglied, `422` für ein ungültiges Datum, eine ungültige Id oder einen Zeitraum von `birthdays` oder `anniversaries`, der nicht in den Jahren 1900 bis 2200 beginnt, oder für ein `year` außerhalb davon. `errors` nennt den Parameter, aus dem der Zeitraum entstanden ist: `starts_on` oder `year`, ohne sie `on`.

### GET /api/v1/g/{slug}/register/own-lists

Listet die Listen, die der Verein selbst zusammengestellt hat (#1439), nach Name. Sie gehören dem Verein, alle Gruppen des Kontos mit dem Modul zeigen dieselben. Eine Liste merkt sich nur Spalten, Filter, Reihenfolge und Papier, nie Personen.

Wird ein Wert gelöscht, nach dem eine Liste filtert, bleibt sein Name in der Liste stehen: `missing` nennt ihn und `shows_nobody` ist `true`, bis jemand den Filter ändert. Ohne den Filter zeigte die Liste sonst Personen, für die sie nie gedacht war. Dasselbe gilt für ein eigenes Feld, das das Mitglied nicht sehen darf, und für den Filter nach fehlenden Mandaten ohne `mitglieder.beitraege`. Eine Spalte, deren Feld fehlt, fällt nur weg.

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Antwort `200`:** Liste von [`OwnListOut`](modelle.md#ownlistout).
- **Fehler:** `401` ohne gültiges Token, `403` ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul oder für ein Nicht-Mitglied.

### POST /api/v1/g/{slug}/register/own-lists

Legt eine Liste an. Nötig sind nur Name und Spalten. Bankdaten und Notiz (`memo`) gibt es nicht als Spalte.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Body:** [`OwnListIn`](modelle.md#ownlistin).
- **Antwort `201`:** [`OwnListOut`](modelle.md#ownlistout).
- **Fehler:** `401` ohne gültiges Token, `403` ohne `mitglieder.bearbeiten` und für `incomplete` = `any` oder `mandate` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul oder für ein Nicht-Mitglied, `409` für einen vergebenen Namen (`already_exists`, ohne Beachtung der Schreibweise) oder bei 100 Listen (`limit_reached`), `422` für eine Eingabe, die nicht passt. `errors` nennt das Feld, bei einer Spalte ihre Stelle (`columns.1.label`).

### GET /api/v1/g/{slug}/register/own-lists/{own_list_id}

Liest eine Liste ohne ihre Personen.

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Antwort `200`:** [`OwnListOut`](modelle.md#ownlistout).
- **Fehler:** `401` ohne gültiges Token, `403` ohne `mitglieder.lesen`, `404` für eine Liste eines anderen Vereins, bei ausgeschaltetem Modul oder für ein Nicht-Mitglied.

### GET /api/v1/g/{slug}/register/own-lists/{own_list_id}/table

Füllt eine Liste mit den Personen von heute, als Tabelle aus Text wie auf der Seite, im CSV und im PDF. Kontakte erscheinen nur, wenn sie an den Verein oder den Verband weitergegeben werden dürfen, Geburtsdatum und Alter nur mit der Einwilligung „Geburtstag in Listen“. Wer nach `age` oder `birthday` sortiert und nicht eingewilligt hat, steht am Ende. `age_from` und `age_to` wählen aus allen Personen aus, `birth_month` nur aus denen mit Einwilligung. Die Liste hat höchstens 1000 Personen, `note` nennt eine Kürzung.

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Antwort `200`:** [`OwnListTableOut`](modelle.md#ownlisttableout).
- **Fehler:** `401` ohne gültiges Token, `403` ohne `mitglieder.lesen`, `404` für eine Liste eines anderen Vereins, bei ausgeschaltetem Modul oder für ein Nicht-Mitglied.

### PATCH /api/v1/g/{slug}/register/own-lists/{own_list_id}

Ändert eine Liste. Ausgelassene Felder bleiben, auch ein Filter, dessen Wert es nicht mehr gibt. `null` nimmt einen Filter weg, `columns` ersetzt alle Spalten.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Body:** [`OwnListPatch`](modelle.md#ownlistpatch).
- **Antwort `200`:** [`OwnListOut`](modelle.md#ownlistout).
- **Fehler:** wie beim Anlegen, dazu `404` für eine Liste eines anderen Vereins.

### POST /api/v1/g/{slug}/register/own-lists/{own_list_id}/copy

Kopiert eine Liste als `Kopie von <Name>` (auf Englisch `Copy of <Name>`), um sie zu einer anderen zu ändern. Ist der Name vergeben, folgt eine Nummer. Spalten, deren Feld es nicht mehr gibt, fallen weg.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Antwort `201`:** [`OwnListOut`](modelle.md#ownlistout) der Kopie.
- **Fehler:** `401` ohne gültiges Token, `403` ohne `mitglieder.bearbeiten`, `404` für eine Liste eines anderen Vereins, bei ausgeschaltetem Modul oder für ein Nicht-Mitglied, `409` bei 100 Listen (`limit_reached`), `422`, wenn keine Spalte übrig ist.

### DELETE /api/v1/g/{slug}/register/own-lists/{own_list_id}

Löscht eine Liste. Die Personen bleiben.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Antwort `204`** ohne Inhalt.
- **Fehler:** `401` ohne gültiges Token, `403` ohne `mitglieder.bearbeiten`, `404` für eine Liste eines anderen Vereins, bei ausgeschaltetem Modul oder für ein Nicht-Mitglied.

### GET /api/v1/g/{slug}/register/privacy

Liefert, was die Seite „Datenschutz“ zeigt (#724): die Aufbewahrungsfristen des Vereins und die Personen, deren Frist vorbei ist. `left_on_unknown` nennt zusätzlich die Personen, deren Austrittstag unbekannt ist (#1256): Für sie läuft keine Frist, sie stehen nie in `due`, bis der Tag eingetragen ist, notfalls ein geschätzter ([`PATCH …/people/{person_id}/{period_kind}/{period_id}`](#patch-apiv1gslugregisterpeopleperson_idperiod_kindperiod_id)). Verstorbene ohne bekannten Tag stehen dort nur, wenn `deceased_months` gesetzt ist. Wer wieder Mitglied ist oder schon gelöscht wurde, fehlt. Es wird nichts gelöscht.

- **Rolle:** Mitglied mit `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Antwort `200`:** [`PrivacyOut`](modelle.md#privacyout).
- **Fehler:** `401` ohne gültiges Token, `403` ohne `mitglieder.einrichten`, `404` bei ausgeschaltetem Modul oder für ein Nicht-Mitglied.

### PUT /api/v1/g/{slug}/register/privacy

Speichert die Aufbewahrungsfristen des Vereins (#960), dieselben Werte wie das Formular „Datenschutz“. Alle drei Werte werden ersetzt, ein weggelassenes `deceased_months` heißt „nie“, ein weggelassenes `keep_chronicle` heißt `true` (#1071).

- **Rolle:** Mitglied mit `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Body:** [`RetentionIn`](modelle.md#retentionin).
- **Antwort `200`:** [`RetentionOut`](modelle.md#retentionout) mit den gespeicherten Werten.
- **Fehler:** `401` ohne gültiges Token, `403` ohne `mitglieder.einrichten`, `404` bei ausgeschaltetem Modul oder für ein Nicht-Mitglied, `422` für eine Zahl außerhalb ihres Bereichs (`left_months` 1 bis 240, `deceased_months` 1 bis 600).

### POST /api/v1/g/{slug}/register/privacy/{person_id}/erase

Löscht die persönlichen Daten einer Person, deren Aufbewahrungsfrist vorbei ist (#960), wie „Daten löschen“ auf der Seite „Datenschutz“. Das lässt sich nicht rückgängig machen: Kontakte, Bankdaten, Einwilligungen, Qualifikationen samt Nachweisen, das Foto und die Verknüpfung mit dem Konto werden entfernt, steht `keep_chronicle` auf `false`, die ganze Person. Welche Personen fällig sind, steht in `due` von `GET …/register/privacy`. Wer danach neue Daten bekommt, wird dort wieder fällig: gleich, wenn die Frist seit dem Austritt schon vorbei ist, sonst nach dem nächsten Austritt (#1067). Was andere Module über die Person gespeichert haben, wird mit aufgeräumt, siehe [`GET …/people/{person_id}/erasure`](#get-apiv1gslugregisterpeopleperson_iderasure) (#1152).

- **Rolle:** Mitglied mit `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Query:** `remove` (Text, mehrfach, höchstens 20, neu #1152) wie bei `DELETE …/register/people/{person_id}`.
- **Antwort `204`** ohne Inhalt.
- **Fehler:** `401` ohne gültiges Token, `403` ohne `mitglieder.einrichten` und immer für einen Aufruf über den MCP-Server (KI-Assistent, #1078), `404` für eine fremde oder unbekannte Person, bei ausgeschaltetem Modul oder für ein Nicht-Mitglied, `409` wenn die Frist der Person nicht abgelaufen ist oder sie noch etwas ausgeliehen hat (`in_use`), `422` für einen unbekannten Wert in `remove`. `errors` nennt dessen Stelle (`remove.1`).

### GET /api/v1/g/{slug}/register/bank-log

Liefert eine Seite des Protokolls „Zugriffe auf Bankdaten“ (#928): wer Bankdaten angesehen, geändert, gelöscht oder per Auskunft ausgegeben hat, neueste Einträge zuerst. Das Protokoll enthält keinen Bankwert.

- **Rolle:** Mitglied mit `mitglieder.protokoll`. **Modul:** `mitglieder`.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`BankLogOut`](modelle.md#banklogout).
- **Fehler:** `401` ohne gültiges Token, `403` ohne `mitglieder.protokoll`, `404` bei ausgeschaltetem Modul oder für ein Nicht-Mitglied, `422` für ein `page` außerhalb von 1 bis 100000.

### GET /api/v1/g/{slug}/register/lineup

Zählt, wie viele Personen an einem Tag welches Instrument spielen (Besetzung des Vereins). Es zählen Personen mit einem laufenden Eintrag für das Instrument.

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Query:** `on` (Datum ISO, optional, Standard heute).
- **Antwort `200`:** [`LineupOut`](modelle.md#lineupout), eine Zeile je Instrument mit laufendem Eintrag.
- **Fehler:** `401` ohne gültiges Token, `403` ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul oder für ein Nicht-Mitglied, `422` für ein ungültiges Datum.

### GET /api/v1/g/{slug}/register/people/{person_id}/events

Liefert den Verlauf einer Person, neueste Einträge zuerst, mit den Ereignissen aller Gruppen des Vereins. Bei `updated` steht in `data` je geändertem Feld `[alt, neu]`. Geschützte Felder (etwa Geburtsdatum, Kontakte, Notizen und Bankdaten) nennen nur `["", "geändert"]`, ohne `mitglieder.beitraege` auch die Beiträge (`fees`). Die Seite „Verlauf“ verdeckt dasselbe.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Query:** `event` (Text, höchstens 32 Zeichen, nur dieses Ereignis).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`EventPageOut`](modelle.md#eventpageout).
- **Fehler:** `401` ohne gültiges Token, `403` ohne `mitglieder.bearbeiten`, `404` für eine fremde oder unbekannte Person, bei ausgeschaltetem Modul oder für ein Nicht-Mitglied, `422` für ein ungültiges `page`.

### POST /api/v1/g/{slug}/register/people/{person_id}/events

Trägt eine Korrektur in den Verlauf einer Person ein (#960), wie das Formular „Korrektur“ im Stammblatt. Frühere Einträge bleiben unverändert.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput).
- **Antwort `201`:** [`EventOut`](modelle.md#eventout), der neue Eintrag.
- **Fehler:** `401` ohne gültiges Token, `403` ohne `mitglieder.bearbeiten`, `404` für eine fremde oder unbekannte Person, bei ausgeschaltetem Modul oder für ein Nicht-Mitglied, `422` für eine leere Notiz.

### POST /api/v1/g/{slug}/register/people/{person_id}/access-link

Legt einen persönlichen Zugangslink für eine Person an (#713) und widerruft ihren bisher offenen Link. Die Person öffnet `/register/link/<token>`, meldet sich an und bestätigt, wer sie ist; dann wird ihr Konto mit der Person verknüpft und tritt den Gruppen ihrer Bereiche bei. Der Link gilt 14 Tage und einmal. Das Token steht nur in dieser Antwort, Tutti speichert nur seinen Hash.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Antwort `201`:** [`AccessLinkOut`](modelle.md#accesslinkout) mit der absoluten Adresse (`BASE_URL` plus Pfad) und dem Ablauf.
- **Fehler:** `403` ohne `mitglieder.bearbeiten`, immer für einen Aufruf über den MCP-Server (KI-Assistent, #1078) und wenn eine laufende oder künftige Funktion der Person eine Rolle vergibt und man in deren Gruppe kein `gruppe.rollen` hat (ein App-Admin, den Tutti nur aus dem Token kennt und nicht aus einer Anmeldung im Browser, braucht das Recht dafür aus einer Rolle, weil der Link sonst beim Einlösen abgelehnt würde, #1263), `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person, `409` wenn die Person schon mit einem Konto verknüpft ist.

### DELETE /api/v1/g/{slug}/register/people/{person_id}/access-link

Widerruft den offenen Zugangslink einer Person. Ist keiner offen, ändert sich nichts und die Antwort bleibt dieselbe.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `mitglieder.bearbeiten`, `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person.

### GET /api/v1/g/{slug}/register/users

Listet die Konten, mit denen sich eine Person des Vereins verknüpfen lässt (#713), höchstens 50 nach Name sortiert: Benutzer ohne Person in diesem Verein, keine Dienstkonten, nur solche ohne Gruppe oder aus einer Gruppe dieses Vereins. Nur Vorschläge, nie automatisch.

**Brechende Änderung (23.12.2026, #1125):** Gibt es in der Installation mehrere Konten (mehrere Vereine), sieht Benutzer ohne Gruppe nur ein App-Admin, `PUT …/user` beantwortet sie sonst mit `404`. Für sie ist der Zugangslink da (`POST …/access-link`).

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Query:** `q` = Teil des Namens (höchstens 100 Zeichen; die E-Mail-Adresse wird nie durchsucht), leer für alle.
- **Antwort `200`:** Liste von [`UserCandidateOut`](modelle.md#usercandidateout), ohne E-Mail-Adresse.
- **Fehler:** `403` ohne `mitglieder.bearbeiten`, `404` bei ausgeschaltetem Modul.

### PUT /api/v1/g/{slug}/register/people/{person_id}/user

Verknüpft ein Konto aus der Kandidatenliste mit der Person. Das Konto wird Mitglied der Gruppen, deren Bereich bei der Person läuft (mit der Standardrolle); die Verknüpfung steht im Verlauf der Person und im Protokoll der Gruppe.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Body:** [`UserLinkIn`](modelle.md#userlinkin).
- **Antwort `200`:** [`RegisterPersonOut`](modelle.md#registerpersonout) mit `linked_user`.
- **Fehler:** `403` ohne `mitglieder.bearbeiten` und wenn eine laufende oder künftige Funktion der Person eine Rolle vergibt und man in deren Gruppe kein `gruppe.rollen` hat (ein KI-Assistent bekommt sie dann immer), außerdem für das eigene Konto, wenn zu der Person Bankdaten gespeichert sind und man in keiner Gruppe des Vereins `mitglieder.beitraege` hat (#1240), `404` bei ausgeschaltetem Modul, für eine fremde oder unbekannte Person oder ein Konto, das nicht zur Auswahl gehört (auch eines anderen Vereins), `409` wenn die Person oder das Konto schon verknüpft ist (der Text nennt niemanden), `422` für ein Dienstkonto. `errors` nennt `user_id`, wenn es am Konto liegt.

### DELETE /api/v1/g/{slug}/register/people/{person_id}/user

Löst die Verknüpfung. Die Mitgliedschaften, die die Mitgliederverwaltung angelegt hat, enden; von Hand angelegte bleiben. Ausleihen und Helferkarten des Kontos zählen in der Auskunft und beim Löschen weiter zur Person, außer mit `wrong_link` (#1152).

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Query:** `wrong_link` (optional, Vorgabe `false`): Das Konto gehörte nie zu dieser Person.
- **Antwort `200`:** [`RegisterPersonOut`](modelle.md#registerpersonout) ohne Konto.
- **Fehler:** `403` ohne `mitglieder.bearbeiten` und für einen KI-Assistenten, wenn eine laufende oder künftige Funktion der Person eine Rolle vergibt, `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person, `409` wenn die Person kein Konto hat.

### GET /api/v1/g/{slug}/register/admissions

Listet, wer sich angemeldet hat und noch nicht in der Gruppe ist (#1375), nach Name. Es sind dieselben Benutzer wie bei `GET …/members/candidates`, hier zusätzlich mit der Person der Kartei, mit der die Anmeldung schon verknüpft ist. Gibt es in der Installation mehrere Konten (mehrere Vereine), erscheint ein Wartender ohne Gruppe nur für App-Admins oder mit seiner genauen Adresse in `email` (#1125).

- **Rolle:** Mitglied mit `gruppe.verwalten` und `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Query:** `email` = nur der Benutzer mit genau dieser Adresse (höchstens 254 Zeichen).
- **Antwort `200`:** Liste von [`AdmissionCandidateOut`](modelle.md#admissioncandidateout).
- **Fehler:** `403` ohne eines der Rechte und immer für einen Aufruf über den MCP-Server (KI-Assistent), `404` bei ausgeschaltetem Modul.

### POST /api/v1/g/{slug}/register/admissions

Nimmt eine angemeldete Person in einem Schritt in die Gruppe auf (#1375): Person der Kartei wählen (`person_id`) oder anlegen (`person`), Bereich ab heute, Konto verknüpfen, auf Wunsch eine Funktion ab heute und weitere Rollen. Scheitert ein Teil, wird nichts gespeichert. Die Mitgliedschaft folgt wie immer aus dem Bereich (#713). Eine Funktion mit Rolle gibt die Rolle, solange sie läuft, die Rollen in `role_ids` bleiben, bis sie jemand wegnimmt. Es wird nie nach Name oder Adresse verknüpft: Ist die Anmeldung noch mit niemandem verknüpft, muss der Aufruf die Person nennen. Läuft der Bereich oder die Funktion schon, bleibt der Zeitraum, wie er ist.

- **Rolle:** Mitglied mit `gruppe.verwalten` und `mitglieder.bearbeiten`; `role_ids` und eine Funktion mit Rolle brauchen `gruppe.rollen` in der Gruppe der Rolle. **Modul:** `mitglieder`.
- **Body:** [`AdmissionIn`](modelle.md#admissionin).
- **Antwort `201`:** [`AdmissionOut`](modelle.md#admissionout).
- **Fehler:** `403` ohne eines der Rechte, immer für einen Aufruf über den MCP-Server, für eine Rolle oder eine Funktion mit Rolle, die man nicht vergeben darf, und für die eigene Anmeldung, wenn zu der Person Bankdaten gespeichert sind und man in keiner Gruppe des Vereins `mitglieder.beitraege` hat, `404` bei ausgeschaltetem Modul und für einen Benutzer, eine Person, einen Bereich, eine Funktion oder eine Rolle, die es nicht gibt oder die einem anderen Verein gehört, `409` mit `already_exists` für ein Mitglied der Gruppe und eine Anmeldung, die mit einer anderen Person verknüpft ist, `409` für eine Person mit einer anderen Anmeldung oder eine vergebene Mitgliedsnummer, `409` mit `possible_duplicate`, wenn es den Namen in der Kartei schon gibt und kein anderes Geburtsdatum dagegen spricht (`person.confirm_duplicate: true` legt trotzdem an), `409` mit `archived` für einen archivierten Wert, `409` mit `limit_reached` am Mitgliederlimit, `422` ohne Person, mit `person_id` und `person` zugleich, für falsche Eingaben, einen Bereich, der nicht in diese Gruppe führt, und eine Gruppe ohne Bereich. `errors` nennt das Feld, bei einer neuen Person mit `person.` davor.

### POST /api/v1/g/{slug}/register/people/bulk-periods

Gibt vielen Personen einen Status oder Bereich (`assign`) oder beendet ihn für sie (`end`) (#712). Das Ergebnis nennt je Person `ok` oder den Grund, warum sie übersprungen wurde: Personen anderer Vereine und unbekannte Ids erscheinen mit demselben Grund („Person nicht gefunden“), wer den Wert am Tag schon hat (`assign`) oder wem er an dem Tag nicht läuft oder schon endet (`end`), ebenfalls. Bei einem Austritt wird auch übersprungen, wer danach wieder eingetragen ist (#1049). Mit `dry_run` ändert die Anfrage nichts und zeigt nur, was geschähe. Ein Status mit der Bedeutung `left` oder `deceased` beendet am Vortag, frühestens gestern, auch die laufenden Beitragszuordnungen der Person und die, die sie für andere zahlt; was erst nach heute und nach dem Austritt begonnen hätte, wird gelöscht. `ended_fees` nennt sie je Person, auch im Probelauf (#1224). Ohne `mitglieder.beitraege` bleibt die Liste leer, `ended_fee_count` nennt die Zahl.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Body:** [`BulkPeriodsIn`](modelle.md#bulkperiodsin).
- **Antwort `200`:** [`BulkPeriodsOut`](modelle.md#bulkperiodsout).
- **Fehler:** `403` ohne `mitglieder.bearbeiten`, `404` bei ausgeschaltetem Modul oder einem Wert eines anderen Vereins, `409` mit `archived` für einen archivierten Wert (`assign`), `422` für mehr als 500 Personen oder einen anderen Verlauf als `status` und `areas`.

### POST /api/v1/g/{slug}/register/people/{person_id}/{period_kind}

Fügt einer Person einen Zeitraum hinzu (#712). `period_kind` ist `status`, `areas`, `functions` oder `instruments`. Für die ersten drei nennt der Body `value_id` (Eintrag der Werteliste der passenden Art, nicht archiviert), für `instruments` `instrument_id` oder `instrument_name` (Name im Katalog, ohne Beachtung der Schreibweise). `valid_from: null` bedeutet, dass niemand den Beginn kennt (#722): Der Zeitraum gilt von Anfang an, zählt aber nicht für die Ehrungen (`active_years.incomplete` in der Antwort). Fehlt das Feld, gilt heute, bei einem Instrument unbekannt. Überschneidet sich der Zeitraum mit einem anderen desselben Werts, wird er trotzdem gespeichert und die Antwort nennt die Überschneidung in `warnings`. Die Änderung steht im Verlauf der Person mit dem Namen des Werts und den Tagen, eine Bemerkung nur als „geändert“. Ein Status mit der Bedeutung `left` oder `deceased` beendet am Vortag, frühestens gestern, auch die laufenden Beitragszuordnungen der Person und die, die sie für andere zahlt; was erst nach heute und nach dem Austritt begonnen hätte, wird gelöscht. `ended_fees` nennt sie (#1224). Ohne `mitglieder.beitraege` bleibt die Liste leer, `ended_fee_count` nennt die Zahl.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Query:** `dry_run` (Boolean, Standard `false`): `true` beantwortet, was geschähe, und speichert nichts.
- **Body:** [`PeriodIn`](modelle.md#periodin).
- **Antwort `201`:** [`PeriodResultOut`](modelle.md#periodresultout).
- **Fehler:** `403` ohne `mitglieder.bearbeiten` und bei einer Funktion, die eine Rolle vergibt und nicht vor heute endet, ohne `gruppe.rollen` in deren Gruppe (ein KI-Assistent bekommt sie dann immer), `404` bei ausgeschaltetem Modul, für eine fremde oder unbekannte Person, einen Wert eines anderen Vereins oder einer anderen Art oder ein unbekanntes Instrument, `409` für einen Austritt (Status mit der Bedeutung `left` oder `deceased`), ab dessen Tag schon ein anderer Status, ein Bereich oder eine Funktion begonnen hat, oder der vorbei ist, während so ein Eintrag weiterläuft (#1049, der Text nennt den Eintrag und die passenden Tage), `409` für einen Austritt ohne Tag, solange noch ein Status, ein Bereich oder eine Funktion läuft oder geplant ist, `409` mit `archived` für einen archivierten Wert, `422` ohne Wert, für ein Ende vor dem Beginn, einen Rang außerhalb 1 bis 99 oder eine zu lange Bemerkung.

### POST /api/v1/g/{slug}/register/people/{person_id}/{period_kind}/switch

Wechselt zu einem neuen Wert (#712): Der laufende Zeitraum endet am Tag vor `on`, der neue beginnt an `on` (Standard heute), so entstehen weder eine Lücke noch eine Überschneidung. Läuft am Stichtag kein Zeitraum, legt der Wechsel nur den neuen an (`ended` ist `null`). Laufen mehrere, nennt `period_id` den, der endet. Ein Instrument behält den Rang des beendeten, wenn `rank` fehlt.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Query:** `dry_run` (Boolean, Standard `false`): `true` beantwortet, was geschähe, und speichert nichts.
- **Body:** [`SwitchIn`](modelle.md#switchin).
- **Antwort `201`:** [`PeriodResultOut`](modelle.md#periodresultout) mit dem neuen Zeitraum in `period`, dem beendeten in `ended` und bei einem Austritt den beendeten Beiträgen in `ended_fees`.
- **Fehler:** wie `POST …/{period_kind}`, dazu `404` für einen unbekannten `period_id` und `422`, wenn mehrere Zeiträume laufen und keiner genannt ist, der genannte am Stichtag nicht läuft oder der laufende erst am Stichtag beginnt (dann `PATCH` oder ein späterer Stichtag). `409` mit `already_done`, wenn er schon den neuen Wert hat. Bei einer Ablehnung bleibt alles unverändert.

### PATCH /api/v1/g/{slug}/register/people/{person_id}/{period_kind}/{period_id}

Ändert einen Zeitraum. Ausgelassene Felder bleiben, `valid_to: null` öffnet den Zeitraum wieder, `valid_from: null` macht den Beginn unbekannt. Ein geänderter Wert darf nicht archiviert sein. Auch hier steht eine Überschneidung als Warnung in der Antwort. Wird aus dem Status ein Austritt oder ändern sich dessen Tage, enden die Beiträge wie beim Hinzufügen (`ended_fees`). Was nach dem bisherigen Austrittstag zugeordnet wurde, bleibt unberührt, außer es beginnt erst nach dem bisherigen `valid_to`. Wird aus `left` ein `deceased` oder umgekehrt, zählt das als neuer Austritt, und auch später zugeordnete Beiträge enden. Beiträge, die mit dem Austritt schon geendet haben, bleiben beendet, `kept_ended_fee_count` nennt ihre Zahl.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Query:** `dry_run` (Boolean, Standard `false`): `true` beantwortet, was geschähe, und speichert nichts.
- **Body:** [`PeriodPatch`](modelle.md#periodpatch).
- **Antwort `200`:** [`PeriodResultOut`](modelle.md#periodresultout).
- **Fehler:** `403` ohne `mitglieder.bearbeiten` und bei einer Funktion, die eine Rolle vergibt und nicht vor heute endet, ohne `gruppe.rollen` in deren Gruppe, wenn sie danach länger gilt oder neu dazukommt; beenden und verkürzen geht mit `mitglieder.bearbeiten` (ein KI-Assistent bekommt sie bei einer solchen Funktion immer), `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person oder einen Zeitraum, der nicht zu dieser Person und diesem Verlauf gehört, `409` für einen Austritt (Status mit der Bedeutung `left` oder `deceased`), ab dessen Tag schon ein anderer Status, ein Bereich oder eine Funktion begonnen hat, oder der vorbei ist, während so ein Eintrag weiterläuft (#1049, der Text nennt den Eintrag und die passenden Tage), `422` für ein Ende vor dem Beginn, einen fehlenden Beginn (nicht bei Instrumenten) oder einen Rang außerhalb 1 bis 99. Ein archivierter neuer Wert ist `409` mit `archived`.

### DELETE /api/v1/g/{slug}/register/people/{person_id}/{period_kind}/{period_id}

Löscht einen Zeitraum. Um einen Status oder Bereich zu beenden, setzt man besser sein Ende (`PATCH`) oder wechselt. Beiträge, die mit einem Austritt geendet haben, bleiben beendet, wenn er gelöscht wird; ihre Zahl steht vorher in `ended_fee_count` des Status im Stammblatt (#1224).

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `mitglieder.bearbeiten` und für einen KI-Assistenten bei einer Funktion, die eine Rolle vergibt und nicht vor heute endet, `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person oder einen unbekannten Zeitraum.

### GET /api/v1/g/{slug}/register/people/{person_id}/relations

Listet die Beziehungen einer Person (#716), etwa „Kind: Lena Muster“ im Blatt des Elternteils und „Elternteil: Anna Muster“ im Blatt des Kindes. Jede Beziehung ist einmal gespeichert („A ist `<Name>` von B“) und steht in beiden Blättern, mit der Bezeichnung, die zur jeweiligen Seite passt (`label`: der Name der Art oder ihr `reverse_name`). Die Arten sind die Werteliste `relation` (`/register/values?kind=relation`).

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Antwort `200`:** Liste von [`RelationOut`](modelle.md#relationout) in der Reihenfolge des Blatts.
- **Fehler:** `403` ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul und für eine unbekannte oder fremde Person.

### POST /api/v1/g/{slug}/register/people/{person_id}/relations

Fügt dem Blatt der Person eine Beziehung hinzu, zu einer Person des Vereins (`other_id`) oder zu einer neuen Person, die im selben Schritt entsteht (`new_person`). Eine neue Person bekommt den Status „Extern“: sie steht außerhalb des Vereins (etwa ein Elternteil eines Kindes, das mitspielt, oder ein Kontoinhaber), zählt nicht als Mitglied und kann mit einer Telefonnummer oder Adresse als Kontakt angelegt werden. `label` sagt, wie die andere Person auf diesem Blatt heißt: `name` (Standard) nennt sie beim Namen der Art, die andere ist dann Person A der Art; `reverse` nennt sie beim `reverse_name`, diese Person ist dann Person A. Eine Art ohne `reverse_name` liest sich auf beiden Seiten gleich („Geschwister“). Ist die Art `guardian`, ist Person A für Person B erziehungsberechtigt: Solange B minderjährig ist und keine eigene Anmeldung hat, pflegt A die Daten von B unter `…/register/me/people/{id}`. Der Verlauf beider Personen vermerkt die Beziehung (nur die Tatsache).

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Body:** [`RelationIn`](modelle.md#relationin).
- **Antwort `201`:** [`RelationOut`](modelle.md#relationout) so, wie das Blatt dieser Person sie zeigt.
- **Fehler:** `403` ohne `mitglieder.bearbeiten`, `404` bei ausgeschaltetem Modul und für eine Person oder Beziehungsart eines anderen Vereins oder eine unbekannte, `409` wenn es die Beziehung schon gibt (bei einer Art ohne eigenen Gegennamen auch in umgekehrter Richtung), `422` für dieselbe Person auf beiden Seiten, einen fehlenden Namen oder einen ungültigen Kontakt der neuen Person (`errors` nennt das Feld in `new_person`) und wenn weder `other_id` noch `new_person` oder beide gegeben sind. Eine archivierte Art ist `409` mit `archived`, mehr als 100 Beziehungen je Person `409` mit `limit_reached`. `errors` nennt dabei `other_id`, wenn es die Beziehung schon gibt, und `kind_id` bei einer archivierten Art.

### DELETE /api/v1/g/{slug}/register/people/{person_id}/relations/{relation_id}

Entfernt eine Beziehung aus beiden Blättern. Die andere Person bleibt in der Kartei, auch eine mit dem Status „Extern“.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `mitglieder.bearbeiten`, `404` bei ausgeschaltetem Modul, für eine unbekannte oder fremde Person und für eine Beziehung, die keine dieser Person ist.

### GET /api/v1/g/{slug}/register/me

Liest das eigene Stammblatt, „Meine Daten“ (#715): den Eintrag der Kartei, der mit dem Konto des Tokens verknüpft ist (#713), ohne die Notiz (`memo`). Dazu die Kontakte mit ihrer Id (für die Routen darunter), die vier Einwilligungen mit Datum und die eigenen Bankdaten (`bank`, #1240): Zahlungsart, Kontoinhaber, SEPA-Mandat und die IBAN nur verkürzt (`DE•• •••• 3000`). Ohne gespeicherte Bankdaten ist `bank` `null`, ebenso immer bei einer minderjährigen Person (ohne Geburtsdatum gilt sie als erwachsen). Der Abruf steht nicht im Zugriffsprotokoll, es hält nur fest, wer Bankdaten anderer ansieht. Fehlt `DATA_ENCRYPTION_KEY`, ändert sich an der Antwort nichts. Ein Mitglied sieht nie den Eintrag eines anderen.

- **Rolle:** Mitglied mit `mitglieder.selbst` (Standardrolle „Mitglied“, ohne `mitglieder.lesen`). **Modul:** `mitglieder`.
- **Antwort `200`:** [`OwnRegisterOut`](modelle.md#ownregisterout).
- **Fehler:** `403` ohne `mitglieder.selbst`, `404` bei ausgeschaltetem Modul und wenn das Konto mit keinem Eintrag des Vereins verknüpft ist (auch für einen App-Admin ohne Eintrag und für Dienstkonten).

### PATCH /api/v1/g/{slug}/register/me

Ändert die eigene Anschrift und die eigenen Einwilligungen. Ausgelassene Felder bleiben, `null` leert einen Text. Die Änderung gilt sofort, im Verlauf der Person steht nur der Name des Feldes („Anschrift“, „Einwilligung Foto auf der Website“ …), und der Mitgliederwart bekommt einen Hinweis unter „Geänderte Daten“, ebenfalls ohne Werte. Name, Geburtsdaten, Zeiträume, Status, Funktionen, Notiz und Bankdaten kann ein Mitglied nicht ändern: Der Body lehnt jedes andere Feld mit `422` ab.

- **Rolle:** Mitglied mit `mitglieder.selbst`. **Modul:** `mitglieder`.
- **Body:** [`OwnPatch`](modelle.md#ownpatch).
- **Antwort `200`:** [`OwnRegisterOut`](modelle.md#ownregisterout).
- **Fehler:** `403` ohne `mitglieder.selbst`, `404` bei ausgeschaltetem Modul oder ohne verknüpften Eintrag, `422` für ein Feld, das ein Mitglied nicht ändern darf, oder einen zu langen Text.

### POST /api/v1/g/{slug}/register/me/contacts

Fügt dem eigenen Eintrag einen Kontakt hinzu, mit seiner Weitergabe-Stufe (`sharing`). Der Mitgliederwart bekommt einen Hinweis „Kontakt“ (bei einer Stufe über `intern` zusätzlich „Weitergabe“).

- **Rolle:** Mitglied mit `mitglieder.selbst`. **Modul:** `mitglieder`.
- **Body:** [`ContactIn`](modelle.md#contactin).
- **Antwort `201`:** [`OwnContactOut`](modelle.md#owncontactout).
- **Fehler:** `403` ohne `mitglieder.selbst`, `404` bei ausgeschaltetem Modul oder ohne verknüpften Eintrag, `422` für einen ungültigen Kontakt (leer, zu lang, unbekannte Art, E-Mail ohne gültige Adresse) oder mehr als 50 Kontakte.

### PATCH /api/v1/g/{slug}/register/me/contacts/{own_contact_id}

Ändert einen eigenen Kontakt, etwa seine Weitergabe-Stufe. Ausgelassene Felder bleiben. Ändert sich der Wert, die Art, die Zuordnung oder die Bemerkung, entsteht ein Hinweis „Kontakt“, ändert sich die Stufe, ein Hinweis „Weitergabe“.

- **Rolle:** Mitglied mit `mitglieder.selbst`. **Modul:** `mitglieder`.
- **Body:** [`OwnContactPatch`](modelle.md#owncontactpatch).
- **Antwort `200`:** [`OwnContactOut`](modelle.md#owncontactout).
- **Fehler:** `403` ohne `mitglieder.selbst`, `404` bei ausgeschaltetem Modul, ohne verknüpften Eintrag und für einen Kontakt, der nicht zum eigenen Eintrag gehört (gleiche Antwort wie für einen unbekannten), `422` für einen ungültigen Kontakt oder ein unbekanntes Feld.

### DELETE /api/v1/g/{slug}/register/me/contacts/{own_contact_id}

Löscht einen eigenen Kontakt. Der Mitgliederwart bekommt einen Hinweis „Kontakt“.

- **Rolle:** Mitglied mit `mitglieder.selbst`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `mitglieder.selbst`, `404` bei ausgeschaltetem Modul, ohne verknüpften Eintrag und für einen fremden oder unbekannten Kontakt.

### GET /api/v1/g/{slug}/register/me/photo

Lädt das eigene Bild (#716): das Foto der Kartei, sonst das Profilbild des verknüpften Kontos. Die Antwort ist das Bild selbst, kein JSON. Das eigene Foto sieht das Mitglied immer, auch ohne Einwilligung „Foto in Tutti“.

- **Rolle:** Mitglied mit `mitglieder.selbst`. **Modul:** `mitglieder`.
- **Header der Anfrage:** `If-None-Match` mit dem `ETag` einer früheren Antwort (optional).
- **Antwort `200`:** das Bild als `image/png`, `image/jpeg` oder `image/webp` mit `ETag`. Hat der Aufruf das Bild schon (`If-None-Match`), antwortet der Server `304` ohne Inhalt. `photo.version` in [`OwnRegisterOut`](modelle.md#ownregisterout) ändert sich mit jedem neuen Bild.
- **Fehler:** `403` ohne `mitglieder.selbst`, `404` bei ausgeschaltetem Modul, ohne verknüpften Eintrag und ohne Bild.

### POST /api/v1/g/{slug}/register/me/photo

Lädt das eigene Foto hoch und ersetzt das bisherige. Der Mitgliederwart bekommt einen Hinweis „Foto“ unter „Geänderte Daten“ (#715).

- **Rolle:** Mitglied mit `mitglieder.selbst`. **Modul:** `mitglieder`.
- **Body:** `multipart/form-data` mit dem Feld `file` (Datei): PNG, JPEG oder WebP, höchstens 1 MB. Der Server prüft den Inhalt, nicht den Namen, und verkleinert das Bild auf höchstens 256 Pixel.
- **Antwort `201`:** [`PhotoOut`](modelle.md#photoout).
- **Fehler:**
  - `403` ohne `mitglieder.selbst`.
  - `404` bei ausgeschaltetem Modul oder ohne verknüpften Eintrag.
  - `409` mit Fehlercode `quota_exceeded`, wenn der Speicher des Kontos voll ist.
  - `422` bei einer leeren, beschädigten oder nicht erlaubten Datei (anderes Format, zu groß).
  - `429` über der Begrenzung „upload“ (`Retry-After`).

### DELETE /api/v1/g/{slug}/register/me/photo

Entfernt das eigene Foto der Kartei. Danach gilt wieder das Profilbild des Kontos. Der Mitgliederwart bekommt einen Hinweis „Foto“.

- **Rolle:** Mitglied mit `mitglieder.selbst`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `mitglieder.selbst`, `404` bei ausgeschaltetem Modul, ohne verknüpften Eintrag und ohne eigenes Foto in der Kartei.

### GET /api/v1/g/{slug}/register/me/people

Listet die Einträge, die der Aufruf selbst pflegt (#716): den eigenen und die minderjährigen Kinder ohne eigene Anmeldung, für die er erziehungsberechtigt ist (eine Beziehung einer Art mit `guardian`, Person A ist der Aufruf). Das Blatt eines Kindes ist `GET …/register/me/people/{person_id}`.

- **Rolle:** Mitglied mit `mitglieder.selbst`. **Modul:** `mitglieder`.
- **Antwort `200`:** Liste von [`MaintainedOut`](modelle.md#maintainedout), der eigene Eintrag zuerst, dann die Kinder nach Namen.
- **Fehler:** `403` ohne `mitglieder.selbst`, `404` bei ausgeschaltetem Modul oder ohne verknüpften Eintrag.

### GET /api/v1/g/{slug}/register/me/people/{person_id}

Liest das Stammblatt des Kindes. Wie `GET …/register/me` (gleiche Rolle, Body, Antwort, Fehler und Hinweise „Geänderte Daten“ für den Mitgliederwart), nur für ein minderjähriges Kind ohne eigene Anmeldung, für das der Aufruf erziehungsberechtigt ist (Beziehung einer Art mit `guardian`, siehe `GET …/register/me/people`). Für jede andere Person (Erwachsene, ein Kind ohne Beziehung zum Aufruf, eine unbekannte oder fremde Id) antwortet die Route `404`, schon vor der Prüfung des Bodys. Der Zugriff endet von selbst, wenn das Kind 18 wird oder sich selbst anmeldet. `bank` ist hier immer `null`, auch wenn für das Kind Bankdaten gespeichert sind: Das Konto gehört meist einem Elternteil, das Blatt können aber zwei öffnen (#1240).

- **Rolle:** Mitglied mit `mitglieder.selbst`. **Modul:** `mitglieder`.
- **Antwort `200`:** [`OwnRegisterOut`](modelle.md#ownregisterout).
- **Fehler:** Zusätzlich zu den Fehlern der Route unter `/me`: `404` für jede Person, die der Aufruf nicht pflegt.

### PATCH /api/v1/g/{slug}/register/me/people/{person_id}

Ändert Anschrift und Einwilligungen des Kindes. Wie `PATCH …/register/me` (gleiche Rolle, Body, Antwort, Fehler und Hinweise „Geänderte Daten“ für den Mitgliederwart), nur für ein minderjähriges Kind ohne eigene Anmeldung, für das der Aufruf erziehungsberechtigt ist (Beziehung einer Art mit `guardian`, siehe `GET …/register/me/people`). Für jede andere Person (Erwachsene, ein Kind ohne Beziehung zum Aufruf, eine unbekannte oder fremde Id) antwortet die Route `404`, schon vor der Prüfung des Bodys. Der Zugriff endet von selbst, wenn das Kind 18 wird oder sich selbst anmeldet.

- **Rolle:** Mitglied mit `mitglieder.selbst`. **Modul:** `mitglieder`.
- **Body:** [`OwnPatch`](modelle.md#ownpatch).
- **Antwort `200`:** [`OwnRegisterOut`](modelle.md#ownregisterout).
- **Fehler:** Zusätzlich zu den Fehlern der Route unter `/me`: `404` für jede Person, die der Aufruf nicht pflegt.

### POST /api/v1/g/{slug}/register/me/people/{person_id}/contacts

Fügt dem Kind einen Kontakt hinzu. Wie `POST …/register/me/contacts` (gleiche Rolle, Body, Antwort, Fehler und Hinweise „Geänderte Daten“ für den Mitgliederwart), nur für ein minderjähriges Kind ohne eigene Anmeldung, für das der Aufruf erziehungsberechtigt ist (Beziehung einer Art mit `guardian`, siehe `GET …/register/me/people`). Für jede andere Person (Erwachsene, ein Kind ohne Beziehung zum Aufruf, eine unbekannte oder fremde Id) antwortet die Route `404`, schon vor der Prüfung des Bodys. Der Zugriff endet von selbst, wenn das Kind 18 wird oder sich selbst anmeldet.

- **Rolle:** Mitglied mit `mitglieder.selbst`. **Modul:** `mitglieder`.
- **Body:** [`ContactIn`](modelle.md#contactin).
- **Antwort `201`:** [`OwnContactOut`](modelle.md#owncontactout).
- **Fehler:** Zusätzlich zu den Fehlern der Route unter `/me`: `404` für jede Person, die der Aufruf nicht pflegt.

### PATCH /api/v1/g/{slug}/register/me/people/{person_id}/contacts/{own_contact_id}

Ändert einen Kontakt des Kindes. Wie `PATCH …/register/me/contacts/{own_contact_id}` (gleiche Rolle, Body, Antwort, Fehler und Hinweise „Geänderte Daten“ für den Mitgliederwart), nur für ein minderjähriges Kind ohne eigene Anmeldung, für das der Aufruf erziehungsberechtigt ist (Beziehung einer Art mit `guardian`, siehe `GET …/register/me/people`). Für jede andere Person (Erwachsene, ein Kind ohne Beziehung zum Aufruf, eine unbekannte oder fremde Id) antwortet die Route `404`, schon vor der Prüfung des Bodys. Der Zugriff endet von selbst, wenn das Kind 18 wird oder sich selbst anmeldet.

- **Rolle:** Mitglied mit `mitglieder.selbst`. **Modul:** `mitglieder`.
- **Body:** [`OwnContactPatch`](modelle.md#owncontactpatch).
- **Antwort `200`:** [`OwnContactOut`](modelle.md#owncontactout).
- **Fehler:** Zusätzlich zu den Fehlern der Route unter `/me`: `404` für jede Person, die der Aufruf nicht pflegt.

### DELETE /api/v1/g/{slug}/register/me/people/{person_id}/contacts/{own_contact_id}

Löscht einen Kontakt des Kindes. Wie `DELETE …/register/me/contacts/{own_contact_id}` (gleiche Rolle, Body, Antwort, Fehler und Hinweise „Geänderte Daten“ für den Mitgliederwart), nur für ein minderjähriges Kind ohne eigene Anmeldung, für das der Aufruf erziehungsberechtigt ist (Beziehung einer Art mit `guardian`, siehe `GET …/register/me/people`). Für jede andere Person (Erwachsene, ein Kind ohne Beziehung zum Aufruf, eine unbekannte oder fremde Id) antwortet die Route `404`, schon vor der Prüfung des Bodys. Der Zugriff endet von selbst, wenn das Kind 18 wird oder sich selbst anmeldet.

- **Rolle:** Mitglied mit `mitglieder.selbst`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** Zusätzlich zu den Fehlern der Route unter `/me`: `404` für jede Person, die der Aufruf nicht pflegt.

### GET /api/v1/g/{slug}/register/me/people/{person_id}/photo

Lädt das Bild des Kindes (Bild, kein JSON; `ETag` und `If-None-Match` wie unter `/me/photo`). Wie `GET …/register/me/photo` (gleiche Rolle, Body, Antwort, Fehler und Hinweise „Geänderte Daten“ für den Mitgliederwart), nur für ein minderjähriges Kind ohne eigene Anmeldung, für das der Aufruf erziehungsberechtigt ist (Beziehung einer Art mit `guardian`, siehe `GET …/register/me/people`). Für jede andere Person (Erwachsene, ein Kind ohne Beziehung zum Aufruf, eine unbekannte oder fremde Id) antwortet die Route `404`, schon vor der Prüfung des Bodys. Der Zugriff endet von selbst, wenn das Kind 18 wird oder sich selbst anmeldet.

- **Rolle:** Mitglied mit `mitglieder.selbst`. **Modul:** `mitglieder`.
- **Antwort `200`:** das Bild.
- **Fehler:** Zusätzlich zu den Fehlern der Route unter `/me`: `404` für jede Person, die der Aufruf nicht pflegt.

### POST /api/v1/g/{slug}/register/me/people/{person_id}/photo

Lädt das Foto des Kindes hoch (`multipart/form-data`, Feld `file`, PNG, JPEG oder WebP, höchstens 1 MB; `409` mit `quota_exceeded`, `422`, `429` wie unter `/me/photo`). Wie `POST …/register/me/photo` (gleiche Rolle, Body, Antwort, Fehler und Hinweise „Geänderte Daten“ für den Mitgliederwart), nur für ein minderjähriges Kind ohne eigene Anmeldung, für das der Aufruf erziehungsberechtigt ist (Beziehung einer Art mit `guardian`, siehe `GET …/register/me/people`). Für jede andere Person (Erwachsene, ein Kind ohne Beziehung zum Aufruf, eine unbekannte oder fremde Id) antwortet die Route `404`, schon vor der Prüfung des Bodys. Der Zugriff endet von selbst, wenn das Kind 18 wird oder sich selbst anmeldet.

- **Rolle:** Mitglied mit `mitglieder.selbst`. **Modul:** `mitglieder`.
- **Antwort `201`:** [`PhotoOut`](modelle.md#photoout).
- **Fehler:** Zusätzlich zu den Fehlern der Route unter `/me`: `404` für jede Person, die der Aufruf nicht pflegt.

### DELETE /api/v1/g/{slug}/register/me/people/{person_id}/photo

Entfernt das Foto des Kindes. Wie `DELETE …/register/me/photo` (gleiche Rolle, Body, Antwort, Fehler und Hinweise „Geänderte Daten“ für den Mitgliederwart), nur für ein minderjähriges Kind ohne eigene Anmeldung, für das der Aufruf erziehungsberechtigt ist (Beziehung einer Art mit `guardian`, siehe `GET …/register/me/people`). Für jede andere Person (Erwachsene, ein Kind ohne Beziehung zum Aufruf, eine unbekannte oder fremde Id) antwortet die Route `404`, schon vor der Prüfung des Bodys. Der Zugriff endet von selbst, wenn das Kind 18 wird oder sich selbst anmeldet.

- **Rolle:** Mitglied mit `mitglieder.selbst`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** Zusätzlich zu den Fehlern der Route unter `/me`: `404` für jede Person, die der Aufruf nicht pflegt.

### PUT /api/v1/g/{slug}/register/people/{person_id}/consents

Setzt Einwilligungen einer Person, etwa nach einer Einwilligung auf Papier (#715). Die Änderung steht mit Datum und dem Namen des Mitgliederwarts im Verlauf der Person; einen Hinweis „Geänderte Daten“ gibt es dafür nicht. Ausgelassene Einwilligungen bleiben, ein Wert, der schon gilt, ändert nichts. Gelesen werden die Einwilligungen mit dem Stammblatt.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Body:** [`ConsentChanges`](modelle.md#consentchanges).
- **Antwort `200`:** Liste von [`ConsentOut`](modelle.md#consentout), alle vier Einwilligungen nach der Änderung.
- **Fehler:** `403` ohne `mitglieder.bearbeiten`, `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person, `422` für ein unbekanntes Feld.

### PUT /api/v1/g/{slug}/register/people/{person_id}/fields

Setzt die Werte der eigenen Felder einer Person (#716). Alle Werte werden geprüft, bevor einer gespeichert wird. Ausgelassene Felder bleiben, `null` oder ein leerer Text entfernt einen Wert. Eine Zahl darf als Zahl oder Text kommen, ein Ja/Nein als Wahrheitswert, `1`/`0` oder `ja`/`nein`.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Body:** [`FieldValuesIn`](modelle.md#fieldvaluesin).
- **Antwort `200`:** Liste von [`FieldValueOut`](modelle.md#fieldvalueout), alle Felder des Vereins mit den Werten der Person nach der Änderung.
- **Fehler:** `403` ohne `mitglieder.bearbeiten`, `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person oder ein Feld eines anderen Vereins, `422` für einen Wert, der nicht zur Art des Feldes passt (keine Zahl, kein Datum, ein Jahr, das nicht gemeint sein kann, keine Auswahlmöglichkeit, zu lang). `detail.errors` nennt das Feld als `values.<field_id>`.

### GET /api/v1/g/{slug}/register/people/{person_id}/photo

Lädt das Bild einer Person (#716). Die Antwort ist das Bild selbst, kein JSON. Das Foto der Kartei bekommen andere nur mit der Einwilligung „Foto in Tutti“ (`photo_tutti`); Mitglieder mit `mitglieder.bearbeiten` bekommen es immer. Hat die Person kein eigenes Foto, gilt das Profilbild des verknüpften Kontos. `PersonRowOut.has_photo` und `RegisterPersonOut.photo` zeigen, ob für den Aufruf ein Bild vorliegt.

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Header der Anfrage:** `If-None-Match` mit dem `ETag` einer früheren Antwort (optional).
- **Antwort `200`:** das Bild als `image/png`, `image/jpeg` oder `image/webp` mit `ETag`. Hat der Aufruf das Bild schon (`If-None-Match`), antwortet der Server `304` ohne Inhalt.
- **Fehler:** `403` ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul, für eine fremde oder unbekannte Person, ohne Bild und für ein Foto, das der Aufruf nicht sehen darf (gleiche Antwort wie ohne Bild).

### POST /api/v1/g/{slug}/register/people/{person_id}/photo

Lädt das Foto einer Person hoch und ersetzt das bisherige.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Body:** `multipart/form-data` mit dem Feld `file` (Datei): PNG, JPEG oder WebP, höchstens 1 MB. Der Server prüft den Inhalt, nicht den Namen, und verkleinert das Bild auf höchstens 256 Pixel.
- **Antwort `201`:** [`PhotoOut`](modelle.md#photoout).
- **Fehler:**
  - `403` ohne `mitglieder.bearbeiten`.
  - `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person.
  - `409` mit Fehlercode `quota_exceeded`, wenn der Speicher des Kontos voll ist.
  - `422` bei einer leeren, beschädigten oder nicht erlaubten Datei (anderes Format, zu groß).
  - `429` über der Begrenzung „upload“ (`Retry-After`).

### DELETE /api/v1/g/{slug}/register/people/{person_id}/photo

Entfernt das Foto einer Person aus der Kartei. Das Profilbild des Kontos bleibt.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `mitglieder.bearbeiten`, `404` bei ausgeschaltetem Modul, für eine fremde oder unbekannte Person und ohne eigenes Foto in der Kartei.

### GET /api/v1/g/{slug}/register/honour-catalog

Listet den Ehrungskatalog des Vereins (#717) in seiner Reihenfolge, auch archivierte Ehrungen. Der Katalog gehört dem Verein, alle Gruppen des Kontos mit dem Modul zeigen denselben. `usage` zählt die Personen, die die Ehrung haben (vorgesehen oder verliehen).

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Antwort `200`:** Liste von [`HonourOut`](modelle.md#honourout).
- **Fehler:** `403` ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul oder für ein Nicht-Mitglied.

### POST /api/v1/g/{slug}/register/honour-catalog

Legt eine Ehrung am Ende des Katalogs an. Die Regel besteht aus der Grundlage (`basis`) und den Jahren (`years`): `active_years` zählt die Statuszeiträume, die für Ehrungen zählen, `member_years` alle Statuszeiträume eines Mitglieds, `function_years` die Zeiträume der Funktionen aus `office_value_ids` zusammen (#1454; `function_value_id` nennt eine einzelne, ohne Angabe zählt jede Funktion), `supporting_years` die Jahre als förderndes Mitglied oder Ehrenmitglied, `total_years` aktive und fördernde Jahre zusammen (mit mindestens `min_active_years` aktiven), `conditions` verlangt eine von bis zu fünf Voraussetzungen (`conditions`, #1441), `none` ist eine Ehrung ohne Regel, die nie fällig wird. Eine Voraussetzung nennt Mitgliedsjahre und auf Wunsch Amtsjahre, gezählt in den Funktionen aus `office_value_ids`; `years` und `max_years_after_end` bleiben dabei leer. `grants_honorary` kennzeichnet die Ehrenmitgliedschaft. `max_years_after_end` setzt eine Frist nach dem Ende der gezählten Zeit. Mit `own_club_only` zählen Status nicht, die für die Zeit in einem anderen Verein stehen (`other_club` der Wertelisten, #1440). Wann eine Ehrung fällig ist, steht bei [`GET …/honours/due`](#get-apiv1gslugregisterhonoursdue).

- **Rolle:** Mitglied mit `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Body:** [`HonourIn`](modelle.md#honourin).
- **Antwort `201`:** [`HonourOut`](modelle.md#honourout).
- **Fehler:** `403` ohne `mitglieder.einrichten`, `404` bei ausgeschaltetem Modul, `409`, wenn der Name im Verein schon vergeben ist (ohne Beachtung der Schreibweise), `422` für einen leeren oder zu langen Namen, Jahre ohne Regel, eine Regel ohne Jahre, eine Funktion oder eine Mindestzahl aktiver Jahre bei einer anderen Grundlage, eine Frist ohne Regel, `own_club_only` bei `none` oder `function_years`, Voraussetzungen bei einer anderen Grundlage als `conditions`, `office_value_ids` bei einer anderen als `function_years` und `conditions`, eine `function_value_id`, die nicht zu `office_value_ids` passt, keine oder mehr als fünf Voraussetzungen, Amtsjahre ohne ausgewählte Funktion, eine doppelt genannte Funktion oder einen Wert, der keine Funktion des Vereins ist (`errors` nennt die Stelle, etwa `conditions.1.office_years`), `409` mit `limit_reached`, wenn der Katalog voll ist.

### POST /api/v1/g/{slug}/register/honour-catalog/defaults

Legt die üblichen Stufen an: Verbandsehrennadel in Bronze (10 aktive Jahre), Silber (20), Gold (30), Gold mit Diamant (40) und Platin (50) sowie die Vereinsehrennadel für 25 und 40 Mitgliedsjahre, unter neutralen Namen. Namen, die es schon gibt (ohne Beachtung der Schreibweise), werden übersprungen, ein zweiter Aufruf legt nichts an.

- **Rolle:** Mitglied mit `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Antwort `201`:** Liste von [`HonourOut`](modelle.md#honourout), nur die neu angelegten, leer wenn alle da waren.
- **Fehler:** `403`, `404` bei ausgeschaltetem Modul, `409` mit `limit_reached`, wenn der Katalog voll würde.

### PUT /api/v1/g/{slug}/register/honour-catalog/order

Setzt die Reihenfolge des Katalogs. Die genannten Ehrungen stehen zuerst in dieser Reihenfolge, nicht genannte folgen in ihrer alten.

- **Rolle:** Mitglied mit `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Body:** [`HonourOrder`](modelle.md#honourorder).
- **Antwort `200`:** der ganze Katalog als [`HonourOut`](modelle.md#honourout) in der neuen Reihenfolge.
- **Fehler:** `403`, `404` bei ausgeschaltetem Modul oder für eine Id, die keine Ehrung des Vereins ist, `422` für eine doppelt genannte Id. `errors` nennt die Stelle in der Liste (`ids.1`).

### PATCH /api/v1/g/{slug}/register/honour-catalog/{honour_id}

Ändert eine Ehrung des Katalogs, auch Archivieren mit `archived`. Ausgelassene Felder bleiben. Wer die Ehrung schon hat, behält sie. Mit einer neuen Grundlage entfällt, was nicht zu ihr gehört: bei `none` und `conditions` Jahre und Frist, bei einer anderen als `conditions` die Voraussetzungen, bei jedem Wechsel die Funktionen, bei einer anderen als `total_years` die Mindestzahl aktiver Jahre. Bei `function_years` ersetzt `office_value_ids` oder eine `function_value_id` die ganze Auswahl; `function_value_id: null` allein lässt eine Auswahl aus mehreren Funktionen stehen (#1454).

- **Rolle:** Mitglied mit `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Body:** [`HonourPatch`](modelle.md#honourpatch).
- **Antwort `200`:** [`HonourOut`](modelle.md#honourout).
- **Fehler:** `403`, `404` bei ausgeschaltetem Modul oder für eine Ehrung eines anderen Vereins, `409` für einen vergebenen Namen, `422` für ungültige Eingaben (siehe `POST`).

### DELETE /api/v1/g/{slug}/register/honour-catalog/{honour_id}

Löscht eine Ehrung, die niemand hat. Sonst archivieren.

- **Rolle:** Mitglied mit `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403`, `404` bei ausgeschaltetem Modul oder für eine Ehrung eines anderen Vereins, `409` mit der Zahl der Verwendungen im `message`, solange Personen die Ehrung haben.

### GET /api/v1/g/{slug}/register/honour-settings

Liest die Regeln des Vereins, die über der einzelnen Ehrung stehen (#1440, #1442). Beide sind aus, bis der Verein sie einschaltet.

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Antwort `200`:** [`HonourSettingsOut`](modelle.md#honoursettingsout).
- **Fehler:** `403` ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul oder für ein Nicht-Mitglied.

### PATCH /api/v1/g/{slug}/register/honour-settings

Ändert die Regeln des Vereins. Verliehene und vorgesehene Ehrungen bleiben, nur die fälligen werden neu berechnet.

- **Rolle:** Mitglied mit `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Body:** [`HonourSettingsPatch`](modelle.md#honoursettingspatch).
- **Antwort `200`:** [`HonourSettingsOut`](modelle.md#honoursettingsout), der gespeicherte Stand.
- **Fehler:** `403` ohne `mitglieder.einrichten`, `404` bei ausgeschaltetem Modul oder für ein Nicht-Mitglied, `422` für ein unbekanntes Feld oder `null`.

### GET /api/v1/g/{slug}/register/people/{person_id}/honours

Listet die Ehrungen einer Person (#717): zuerst die verliehenen, die jüngste voran, dann die vorgesehenen.

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Antwort `200`:** Liste von [`PersonHonourOut`](modelle.md#personhonourout).
- **Fehler:** `403` ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person.

### POST /api/v1/g/{slug}/register/people/{person_id}/honours

Trägt einer Person eine Ehrung aus dem Katalog ein, vorgesehen für ein Jahr (`planned`, `year` Pflicht) oder verliehen an einem Tag (`awarded`, `awarded_on` Pflicht, nicht in der Zukunft). Die Änderung steht im Verlauf der Person (Ehrung und Zeitpunkt, mehr nicht).

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Body:** [`PersonHonourIn`](modelle.md#personhonourin).
- **Antwort `201`:** [`PersonHonourOut`](modelle.md#personhonourout).
- **Fehler:** `403` ohne `mitglieder.bearbeiten`, `404` bei ausgeschaltetem Modul oder für eine fremde Person oder Ehrung, `409`, wenn die Person die Ehrung schon hat oder sie archiviert ist, `422` bei fehlendem Jahr oder Datum, einem Datum in der Zukunft oder zu langen Texten.

### PATCH /api/v1/g/{slug}/register/people/{person_id}/honours/{honour_entry_id}

Ändert eine Ehrung einer Person, auch von vorgesehen auf verliehen (mit Datum) und zurück. Wird sie wieder vorgesehen, entfällt das Datum und das Jahr bleibt. Die Ehrung selbst lässt sich nicht tauschen, dafür löschen und neu eintragen.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Body:** [`PersonHonourPatch`](modelle.md#personhonourpatch).
- **Antwort `200`:** [`PersonHonourOut`](modelle.md#personhonourout).
- **Fehler:** `403`, `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person oder Eintrag, `422` bei fehlendem Jahr oder Datum.

### DELETE /api/v1/g/{slug}/register/people/{person_id}/honours/{honour_entry_id}

Entfernt eine Ehrung einer Person samt Urkunde. Der Speicher des Kontos bekommt die Bytes zurück.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403`, `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person oder Eintrag.

### GET /api/v1/g/{slug}/register/people/{person_id}/honours/{honour_entry_id}/certificate

Lädt die Urkunde einer Ehrung (#717). Die Antwort ist die Datei selbst, kein JSON, als Download mit ihrem Namen.

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Antwort `200`:** die Datei als `application/pdf` oder `image/jpeg`, `image/png`, `image/webp`.
- **Fehler:** `403` ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul, für eine fremde oder unbekannte Person oder einen Eintrag und ohne gespeicherte Urkunde.

### POST /api/v1/g/{slug}/register/people/{person_id}/honours/{honour_entry_id}/certificate

Lädt die Urkunde einer Ehrung hoch und ersetzt die bisherige. Die Datei liegt im Dateispeicher unter dem Ordner der Person und zählt zum Speicher des Kontos.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Body:** `multipart/form-data` mit dem Feld `file` (Datei): PDF oder Bild (JPEG, PNG, WebP, HEIC), höchstens 10 MB. Der Server prüft den Inhalt, nicht den Namen; Bilder werden aufgerichtet und ohne Metadaten neu geschrieben.
- **Antwort `201`:** [`PersonHonourOut`](modelle.md#personhonourout).
- **Fehler:**
  - `403` ohne `mitglieder.bearbeiten`.
  - `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person oder Eintrag.
  - `409` mit Fehlercode `quota_exceeded`, wenn der Speicher des Kontos voll ist.
  - `422` bei einer leeren, beschädigten, zu großen oder nicht erlaubten Datei.
  - `429` über der Begrenzung „upload“ (`Retry-After`).

### DELETE /api/v1/g/{slug}/register/people/{person_id}/honours/{honour_entry_id}/certificate

Entfernt die Urkunde einer Ehrung, die Ehrung bleibt.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403`, `404` bei ausgeschaltetem Modul, für eine fremde oder unbekannte Person oder Eintrag und ohne gespeicherte Urkunde.

### GET /api/v1/g/{slug}/register/honours/honorary

Listet, wem der Status „Ehrenmitglied“ noch fehlt (#1441): Mitglieder, die eine Ehrung mit `grants_honorary` haben, vorgesehen oder verliehen, und noch nie einen Status mit der Bedeutung `honorary` im eigenen Verein hatten. Tutti trägt den Status nie von selbst ein, das macht `POST …/honorary-status` nach dem Beschluss.

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Antwort `200`:** [`HonoraryListOut`](modelle.md#honorarylistout).
- **Fehler:** `403` ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul oder für ein Nicht-Mitglied.

### POST /api/v1/g/{slug}/register/people/{person_id}/honours/{honour_entry_id}/honorary-status

Macht eine Person zum Ehrenmitglied (#1441): Der Status beginnt am Tag `on`, die Status aus `end_period_ids` enden am Tag davor. Ohne `end_period_ids` endet ein fördernder Status, ein aktiver läuft weiter. Der neue Status zählt für Ehrungen, wenn ein weiterlaufender Status zählt oder der fördernde, den er ablöst. Ist ein späterer Austritt oder der Tod eingetragen, endet er am Tag davor (`period.valid_to`). Die Änderungen stehen im Verlauf der Person.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Query:** `dry_run` = `true` zeigt das Ergebnis und speichert nichts (Standard `false`).
- **Body:** [`HonoraryStatusIn`](modelle.md#honorarystatusin).
- **Antwort `201`:** [`HonoraryStatusOut`](modelle.md#honorarystatusout).
- **Fehler:** `403` ohne `mitglieder.bearbeiten`, `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person oder Ehrung, `409`, wenn die Ehrung keine Ehrenmitgliedschaft ist, der Verein keinen Status dafür hat oder die Person schon Ehrenmitglied ist (`already_done`), `422` für einen Tag, an dem die Person kein Mitglied ist oder an dem ein zu beendender Zeitraum erst beginnt (`on`), einen Status mit anderer Bedeutung (`value_id`) oder einen Zeitraum, der an dem Tag nicht läuft (`end_period_ids.0`).

### GET /api/v1/g/{slug}/register/honours/due

Listet die fälligen Ehrungen eines Jahres (#717). Stichtag ist der 31. Dezember des Jahres. Eine Person erreicht eine Ehrung mit Regel, wenn die Tage, die ihre Grundlage zählt, volle Kalenderjahre ergeben (Eintritt am 1. Januar 2017 ergibt Ende 2026 also 10 Jahre; jeder Zeitraum ohne Lücke zählt seine eigenen Kalenderjahre, die übrigen Tage mehrerer Zeiträume werden zusammengezählt) und mindestens die `years` der Ehrung erreichen. Aktive Jahre zählen die Statuszeiträume mit `counts_for_honours`, Mitgliedsjahre alle Statuszeiträume eines Mitglieds (ohne die Bedeutungen `left`, `deceased`, `external`, `helper`, `guest`), Funktionsjahre die Zeiträume der ausgewählten Funktionen der Ehrung zusammen (ohne Auswahl jeder Funktion, #1454), `function_names` nennt, aus welchen sie stammen; Überschneidungen zählen einmal, Lücken nicht. Genannt werden nur Personen, die am Stichtag noch einen Status haben, der nicht `left` oder `deceased` bedeutet, oder in diesem Jahr ausgetreten sind, nie Personen, die bis zum Stichtag den Status „Verstorben“ haben. Eine Ehrung, die die Person schon hat (verliehen oder vorgesehen, für ein beliebiges Jahr), steht nicht unter `due`, ebenso keine niedrigere Stufe, wenn eine höhere derselben Reihe (gleicher Herausgeber, gleiche Grundlage und gleiche Auswahl von Funktionen) schon verliehen ist. Die für das Jahr vorgesehenen Ehrungen stehen unter `planned`.

Fördernde Jahre (`supporting_years`) und die Gesamtmitgliedschaft (`total_years`, #1404) sind für Personen, die am Stichtag (beim Austritt im Jahr: an ihrem letzten Tag) förderndes Mitglied oder Ehrenmitglied und nicht aktiv sind. Fördernde Jahre zählen die Zeiträume mit der Bedeutung `supporting`, unabhängig von `counts_for_honours`, und die mit `honorary`, soweit die Person nicht zugleich aktiv war. Die Gesamtmitgliedschaft zählt dazu die aktiven Jahre und verlangt davon mindestens `min_active_years`. Von beiden steht nur die höchste erreichte Stufe in der Liste und je Herausgeber nur die Gesamtmitgliedschaft, wenn beide erreicht sind; eine verliehene Stufe der Gesamtmitgliedschaft deckt auch die fördernden Stufen bis zur gleichen Zahl von Jahren ab. Mit `max_years_after_end` entfällt eine Ehrung, deren gezählte Zeit am Stichtag länger als so viele Jahre vorbei ist. Das betrifft aktive Jahre und Funktionsjahre: Bei den übrigen Grundlagen läuft die Zeit der genannten Personen am Stichtag noch oder endete in diesem Jahr. Wer keine weiteren Ehrungen möchte (`no_honours` in [RegisterPersonOut](modelle.md#registerpersonout), #1410), steht nie unter den fälligen, für die Person vorgesehene Ehrungen bleiben in der Antwort.

Jahre in einem anderen Verein (Status mit `other_club`, #1440) zählen wie die eigenen, außer bei Ehrungen mit `own_club_only`. Genannt werden nur Personen, die im eigenen Verein sind, und `joined` ist der Eintritt dort. Zwei Regeln des Vereins ([`GET …/honour-settings`](#get-apiv1gslugregisterhonour-settings)) nehmen weitere Ehrungen aus `due`: Mit `active_covers_supporting` ersetzt eine verliehene Ehrung für aktive Jahre beim selben Herausgeber die Stufen `supporting_years` und `total_years` bis zur gleichen Zahl von Jahren. Mit `honorary_ends_club_honours` bekommt keine Ehrung des Herausgebers `verein` mehr, wer am Stichtag Ehrenmitglied ist oder den Status erst für später eingetragen hat (#1442); eine schon vorgesehene steht weiter unter `planned`, mit `honorary_member` = `true`.

Eine Ehrung mit der Grundlage `conditions` (#1441) erreicht, wer am Stichtag eine ihrer Voraussetzungen erfüllt; `condition` nennt die erste erfüllte. Mitgliedsjahre zählen wie bei `member_years`, Amtsjahre sind die Zeiträume der Kartei in den Funktionen aus `offices`, zwei Ämter zur selben Zeit zählen einmal. Ämter des Moduls Ausschuss zählen nicht. Ob ein Amt in einem früheren Verein war, weiß die Kartei nicht: Steht es in ihr, zählt es mit, auch bei `own_club_only`. Eine Ehrung mit `grants_honorary` wird nicht fällig für Personen, die am Stichtag Ehrenmitglied sind oder den Status für später eingetragen haben.

**Brechende Änderung (#1275):** `years_exact` ist Text statt einer Zahl.

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Query:** `year` = das Jahr, 1900 bis 2200 (Standard: das laufende Jahr).
- **Antwort `200`:** [`HonourDueListOut`](modelle.md#honourduelistout), `due` nach Reihenfolge des Katalogs und Name.
- **Fehler:** `403` ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul, `422` für ein Jahr außerhalb des Bereichs.

### GET /api/v1/g/{slug}/register/honours/due.csv

Lädt die Bestellliste eines Jahres als CSV (Semikolon, UTF-8 mit Byte-Order-Mark): die fälligen und die für das Jahr vorgesehenen Ehrungen, damit sie nach dem Markieren als „vorgesehen“ vollständig bleibt. Die Antwort ist die Datei, kein JSON. Spalten: Mitgliedsnummer, Name, Geburtsdatum, Ehrung, Herausgeber, Jahre, Eintritt, Hinweis. Der Hinweis steht, wenn ein Beginn nicht bekannt ist und die Jahre deshalb zu niedrig sind, und nennt bei einer Ehrung mit mehreren Voraussetzungen die erfüllte. Das Geburtsdatum steht nur bei Personen, die in „Geburtstag in Listen“ (`birthday`) eingewilligt haben, sonst bleibt die Zelle leer.

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Query:** `year` wie bei `GET …/honours/due`.
- **Antwort `200`:** die Datei als `text/csv`, Dateiname `honours-<Jahr>.csv`.
- **Fehler:** `403` ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul, `422` für ein Jahr außerhalb des Bereichs.

### POST /api/v1/g/{slug}/register/honours/plan

Markiert die ausgewählten Personen als „vorgesehen“ für ein Jahr. Jedes Paar muss in diesem Jahr fällig sein. Alle Paare werden zuerst geprüft, bei einer Ablehnung ändert sich nichts.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Body:** [`HonourPlanIn`](modelle.md#honourplanin).
- **Antwort `201`:** Liste von [`PersonHonourOut`](modelle.md#personhonourout), die neuen Einträge.
- **Fehler:** `403`, `404` bei ausgeschaltetem Modul oder für eine fremde Person oder Ehrung, `409` für ein Paar, das im Jahr nicht fällig ist (der Text nennt Person und Ehrung), `422` für eine leere, doppelte oder zu große Auswahl. `errors` nennt die Stelle in der Auswahl (`items.1`), bei einer leeren oder zu großen `items`.

### POST /api/v1/g/{slug}/register/honours/award

Trägt die ausgewählten Ehrungen in einem Schritt als verliehen ein. Ein Paar, das vorgesehen war, wird zum verliehenen Eintrag (Jahr bleibt), ein Paar, das im Jahr fällig ist, wird als verliehener Eintrag angelegt. Alle Paare werden zuerst geprüft, bei einer Ablehnung ändert sich nichts.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Body:** [`HonourAwardIn`](modelle.md#honourawardin).
- **Antwort `200`:** Liste von [`PersonHonourOut`](modelle.md#personhonourout), die verliehenen Einträge.
- **Fehler:** `403`, `404` bei ausgeschaltetem Modul oder für eine fremde Person oder Ehrung, `409` für ein Paar, das weder vorgesehen noch im Jahr fällig ist, `422` für eine leere, doppelte oder zu große Auswahl oder ein Datum in der Zukunft. `errors` nennt die Stelle in der Auswahl (`items.1`), bei einer leeren oder zu großen `items`.

### POST /api/v1/g/{slug}/register/honours/unplan

Entfernt vorgesehene Ehrungen wieder.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Body:** [`HonourUnplanIn`](modelle.md#honourunplanin).
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403`, `404` bei ausgeschaltetem Modul oder für einen Eintrag eines anderen Vereins, `409` für einen Eintrag, der schon verliehen ist (über `DELETE` am Stammblatt entfernen), `422` für eine leere, doppelte oder zu große Liste. `errors` nennt die Stelle in der Liste (`entry_ids.1`), bei einer leeren oder zu großen `entry_ids`.

### POST /api/v1/g/{slug}/register/honours/topic

Merkt die fälligen und vorgesehenen Ehrungen eines Jahres als Thema „Ehrungen <Jahr>“ für den Ausschuss vor (#960). Wer das Recht für vertrauliche Punkte des Ausschusses hat (`ausschuss.vertraulich`), legt ein vertrauliches Thema mit dem Eintrittsdatum an, alle anderen ein offenes mit Name, Ehrung und Jahren. Über den MCP-Server ist das Thema immer offen, weil ein Assistent dieses Recht nie hat. Jeder Aufruf legt ein neues Thema an.

- **Rolle:** Mitglied mit `mitglieder.lesen` und `ausschuss.schreiben`. **Modul:** `mitglieder` und `ausschuss`.
- **Body:** [`HonourTopicIn`](modelle.md#honourtopicin).
- **Antwort `201`:** [`HonourTopicOut`](modelle.md#honourtopicout).
- **Fehler:** `403` ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul, ohne Modul Ausschuss oder ohne `ausschuss.schreiben`, `422` für ein Jahr außerhalb des Bereichs oder einen Wert, den der Ausschuss ablehnt.

### GET /api/v1/g/{slug}/register/qualifications

Listet die Qualifikationen des ganzen Vereins (#718), die am frühesten endenden zuerst, Einträge ohne Ende zuletzt. `state` eines Eintrags ist `valid`, `expiring` (das Ende liegt in den nächsten 60 Tagen), `expired` oder `superseded` (ein späterer Eintrag derselben Qualifikation derselben Person ersetzt ihn, er mahnt nie). Maßgeblich für `expiring` und `expired` ist der führende Eintrag je Person und Qualifikation: der ohne Ende, sonst der mit dem spätesten Ende. Mit `state=expiring` oder `state=expired` fehlen Personen, deren laufender Status `left` oder `deceased` bedeutet. `state=expiring` ist die Liste der Nachweise, die die Startseite zeigt.

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Query:** `kind_value_id` (nur diese Qualifikation), `state` (`valid`, `expiring`, `expired` oder `superseded`), `q` (Teil des Namens oder der Mitgliedsnummer, ohne Beachtung der Groß- und Kleinschreibung).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`QualificationPage`](modelle.md#qualificationpage).
- **Fehler:** `403` ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul oder für eine Qualifikation eines anderen Vereins, `422` bei einem unbekannten `state`.

### GET /api/v1/g/{slug}/register/people/{person_id}/qualifications

Listet die Qualifikationen einer Person in der Reihenfolge der Werteliste, innerhalb einer Qualifikation die neuesten zuerst.

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Antwort `200`:** Liste von [`QualificationOut`](modelle.md#qualificationout).
- **Fehler:** `403` ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person.

### POST /api/v1/g/{slug}/register/people/{person_id}/qualifications

Trägt eine Qualifikation für eine Person ein (#718): ein Abzeichen, einen Kurs oder eine Karte aus der Werteliste `qualification` mit dem Tag des Erwerbs und optional dem letzten Tag der Gültigkeit. Dieselbe Qualifikation darf eine Person mehrfach haben (ein erneuerter Kurs). Das erweiterte Führungszeugnis wird mit dem Tag der Einsicht eingetragen, ohne Datei; sein Inhalt wird nie gespeichert.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Body:** [`QualificationIn`](modelle.md#qualificationin).
- **Antwort `201`:** [`QualificationOut`](modelle.md#qualificationout).
- **Fehler:** `403` ohne `mitglieder.bearbeiten`, `404` bei ausgeschaltetem Modul oder für eine fremde Person oder Qualifikation, `409` für eine archivierte Qualifikation, `422` bei einem Datum in der Zukunft, einem Ende vor dem Erwerbstag oder zu langen Texten.

### PATCH /api/v1/g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}

Ändert die Tage oder die Bemerkung einer Qualifikation einer Person. Ausgelassene Felder bleiben, `valid_to: null` entfernt das Ende. Die Qualifikation selbst lässt sich nicht tauschen, dafür löschen und neu eintragen.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Body:** [`QualificationPatch`](modelle.md#qualificationpatch).
- **Antwort `200`:** [`QualificationOut`](modelle.md#qualificationout).
- **Fehler:** `403`, `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person oder Eintrag, `422` bei einem Datum in der Zukunft oder einem Ende vor dem Erwerbstag.

### DELETE /api/v1/g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}

Entfernt eine Qualifikation einer Person samt Nachweis. Der Speicher des Kontos bekommt die Bytes zurück.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403`, `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person oder Eintrag.

### GET /api/v1/g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}/proof

Lädt den Nachweis einer Qualifikation (#718). Die Antwort ist die Datei selbst, kein JSON, als Download mit ihrem Namen.

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Antwort `200`:** die Datei als `application/pdf` oder `image/jpeg`, `image/png`, `image/webp`.
- **Fehler:** `403` ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul, für eine fremde oder unbekannte Person oder einen Eintrag und ohne gespeicherten Nachweis.

### POST /api/v1/g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}/proof

Lädt den Nachweis einer Qualifikation hoch und ersetzt den bisherigen. Die Datei liegt im Dateispeicher unter dem Ordner der Person und zählt zum Speicher des Kontos.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Body:** `multipart/form-data` mit dem Feld `file` (Datei): PDF oder Bild (JPEG, PNG, WebP, HEIC), höchstens 10 MB. Der Server prüft den Inhalt, nicht den Namen; Bilder werden aufgerichtet und ohne Metadaten neu geschrieben.
- **Antwort `201`:** [`QualificationOut`](modelle.md#qualificationout).
- **Fehler:**
  - `403` ohne `mitglieder.bearbeiten`.
  - `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person oder Eintrag.
  - `409` mit Fehlercode `quota_exceeded`, wenn der Speicher des Kontos voll ist.
  - `422` bei einer leeren, beschädigten, zu großen oder nicht erlaubten Datei.
  - `429` über der Begrenzung „upload“ (`Retry-After`).

### DELETE /api/v1/g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}/proof

Entfernt den Nachweis einer Qualifikation, der Eintrag bleibt.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403`, `404` bei ausgeschaltetem Modul, für eine fremde oder unbekannte Person oder einen Eintrag und ohne gespeicherten Nachweis.

### GET /api/v1/g/{slug}/register/people/{person_id}/teacher

Liest die Ausbilder-Angaben einer Person (#718). Ohne gespeicherte Angaben sind alle Felder leer und `exists` ist `false`. Der Stundensatz erscheint nur für ein Mitglied mit `mitglieder.beitraege`, sonst ist `hourly_rate` `null` und `hourly_rate_visible` `false`.

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Antwort `200`:** [`TeacherOut`](modelle.md#teacherout).
- **Fehler:** `403` ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person.

### PATCH /api/v1/g/{slug}/register/people/{person_id}/teacher

Legt die Ausbilder-Angaben einer Person an oder ändert sie. Ausgelassene Felder bleiben, `null` leert eine Zahl. Den Stundensatz (er gehört zu den Beiträgen) setzt nur, wer `mitglieder.beitraege` hat. Das Protokoll der Person nennt Instrumente, Schüler und Wochenstunden und vermerkt nur, dass der Stundensatz geändert wurde, nie seinen Wert.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`; für `hourly_rate` zusätzlich `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Body:** [`TeacherPatch`](modelle.md#teacherpatch).
- **Antwort `200`:** [`TeacherOut`](modelle.md#teacherout).
- **Fehler:** `403` ohne `mitglieder.bearbeiten` und für `hourly_rate` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person, `422` bei negativen, zu großen oder zu genauen Zahlen.

### DELETE /api/v1/g/{slug}/register/people/{person_id}/teacher

Entfernt die Ausbilder-Angaben einer Person. Steht ein Stundensatz in der Zeile, braucht das `mitglieder.beitraege` (sonst `403`).

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403`, `404` bei ausgeschaltetem Modul, für eine fremde oder unbekannte Person und für eine Person ohne Ausbilder-Angaben.

### GET /api/v1/g/{slug}/register/fee-kinds

Listet die Beitragsarten des Vereins (#719), archivierte eingeschlossen, in der Reihenfolge der Liste. `in_use` zählt die Beiträge von Personen, die die Art benutzen. `legal_entity` nennt, an wen der Beitrag geht: den Verein selbst oder einen weiteren Rechtsträger mit eigenen Büchern (#1391).

- **Rolle:** Mitglied mit `mitglieder.beitraege` oder `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Antwort `200`:** Liste von [`FeeKindOut`](modelle.md#feekindout).
- **Fehler:** `403` mit keinem der beiden Rechte (auch mit `mitglieder.lesen` allein), `404` bei ausgeschaltetem Modul.

### POST /api/v1/g/{slug}/register/fee-kinds

Legt eine Beitragsart am Ende der Liste an. Der Name ist im Verein eindeutig. Mit `books_id` geht der Beitrag an einen weiteren Rechtsträger (#1391).

- **Rolle:** Mitglied mit `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Body:** [`FeeKindIn`](modelle.md#feekindin).
- **Antwort `201`:** [`FeeKindOut`](modelle.md#feekindout).
- **Fehler:** `403` ohne `mitglieder.einrichten`, `404` bei ausgeschaltetem Modul oder für Bücher, die der Verein nicht hat, `409` für einen vergebenen Namen, `422` bei leerem Namen, Betrag außerhalb von 0 bis 99999,99, unbekanntem Rhythmus oder Fälligkeit außerhalb des Bereichs.

### PATCH /api/v1/g/{slug}/register/fee-kinds/{fee_kind_id}

Ändert eine Beitragsart. Ausgelassene Felder bleiben, `suggest_max_age: null` und `suggest_status_id: null` entfernen den Vorschlag. Eine archivierte Art lässt sich nicht mehr zuweisen, bestehende Beiträge bleiben.

- **Rolle:** Mitglied mit `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Body:** [`FeeKindPatch`](modelle.md#feekindpatch).
- **Antwort `200`:** [`FeeKindOut`](modelle.md#feekindout).
- **Fehler:** `403` ohne `mitglieder.einrichten`, `404` bei ausgeschaltetem Modul oder für eine Art, einen Status oder Bücher eines anderen Vereins, `409` für einen vergebenen Namen und für einen anderen Rechtsträger, sobald jemand den Beitrag hat oder ein Lauf ihn benutzt hat, `422` bei ungültigen Werten.

### DELETE /api/v1/g/{slug}/register/fee-kinds/{fee_kind_id}

Löscht eine Beitragsart, die keine Person benutzt.

- **Rolle:** Mitglied mit `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `mitglieder.einrichten`, `404` bei ausgeschaltetem Modul oder für eine Art eines anderen Vereins, `409` solange die Art vergeben ist (stattdessen mit `archived` archivieren).

### GET /api/v1/g/{slug}/register/fee-settings

Liest die Einstellungen der Beiträge (#719, #720): die Gläubiger-ID des Vereins, das Konto für die Gutschrift der Lastschriften (nur `has_iban`, `iban_hint` und `account_holder`) und ob die Bankdaten freigeschaltet sind. `legal_entities` nennt dasselbe je Rechtsträger, auch für den Verein selbst (#1391). `data_encryption_available` ist `false`, solange `DATA_ENCRYPTION_KEY` nicht gesetzt ist.

- **Rolle:** Mitglied mit `mitglieder.beitraege` oder `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Antwort `200`:** [`FeeSettingsOut`](modelle.md#feesettingsout).
- **Fehler:** `403` mit keinem der beiden Rechte, `404` bei ausgeschaltetem Modul.

### PATCH /api/v1/g/{slug}/register/fee-settings

Ändert die Gläubiger-ID und das Konto des Vereins für Lastschriften. Ausgelassene Felder bleiben. Bei der Gläubiger-ID werden Leerzeichen entfernt und die Buchstaben großgeschrieben, ein leerer Wert entfernt sie. Die IBAN wird verschlüsselt gespeichert und nie zurückgegeben, `null` entfernt sie. Mit `books_id` ändern sich die Angaben eines weiteren Rechtsträgers (#1391). `honorary_exempt` legt fest, dass Ehrenmitglieder ihm keinen Beitrag zahlen (#1409).

- **Rolle:** Mitglied mit `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Body:** [`FeeSettingsPatch`](modelle.md#feesettingspatch).
- **Antwort `200`:** [`FeeSettingsOut`](modelle.md#feesettingsout).
- **Fehler:** `403` ohne `mitglieder.einrichten` und für einen KI-Assistenten, der `iban` mitschickt, `404` bei ausgeschaltetem Modul oder für Bücher, die der Verein nicht hat, `409` (`data_locked`) für eine IBAN ohne `DATA_ENCRYPTION_KEY`, `422` für eine Gläubiger-ID, die nicht die Form `DE98ZZZ09999999999` hat, oder eine ungültige IBAN.

### GET /api/v1/g/{slug}/register/joining-forms

Liest die Beitrittserklärung auf Papier (#1429) jedes Rechtsträgers: ihre Texte mit den Platzhaltern `{verein}` und `{beitrag}`, ob die Seite mit dem SEPA-Lastschriftmandat dazugehört, und in `own`, welche Felder von der Vorgabe abweichen. Zuerst der Verein selbst, dann die weiteren nach Namen.

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Antwort `200`:** Liste von [`JoiningFormOut`](modelle.md#joiningformout).
- **Fehler:** `403` ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul.

### PATCH /api/v1/g/{slug}/register/joining-forms/{books_id}

Ändert die Beitrittserklärung eines Rechtsträgers. `books_id` steht in der Liste, für den Verein selbst ist es die Id des Kontos. Ausgelassene Felder bleiben, ein geleerter Text lässt seinen Abschnitt weg, `use_built_in` bringt die Vorgabe zurück. Ein Text, der der Vorgabe gleicht, gilt nicht als eigener.

- **Rolle:** Mitglied mit `mitglieder.einrichten`. **Modul:** `mitglieder`.
- **Body:** [`JoiningFormPatch`](modelle.md#joiningformpatch).
- **Antwort `200`:** [`JoiningFormOut`](modelle.md#joiningformout).
- **Fehler:** `403` ohne `mitglieder.einrichten`, `404` bei ausgeschaltetem Modul oder für Bücher, die der Verein nicht hat, `422` für einen zu langen Text oder einen Link ohne `http://` oder `https://`.

### GET /api/v1/g/{slug}/register/joining-forms/{books_id}/form.pdf

Zeichnet das leere Formular zum Ausdrucken im Druckdesign der Gruppe: Seite 1 mit den Angaben zur Person und der Unterschrift, Seite 2 mit dem SEPA-Lastschriftmandat samt Gläubiger-ID und Beiträgen aus den Beitragsarten. Es enthält nie Daten einer Person und wird nicht gespeichert.

- **Rolle:** Mitglied mit `mitglieder.lesen`. **Modul:** `mitglieder`.
- **Antwort `200`:** das PDF (`application/pdf`), `Content-Disposition: inline`, `Cache-Control: private, no-store`.
- **Fehler:** `403` ohne `mitglieder.lesen`, `404` bei ausgeschaltetem Modul oder für Bücher, die der Verein nicht hat, `429` über der Grenze `slips` (30 je 60 Sekunden und Benutzer).

### GET /api/v1/g/{slug}/register/people/{person_id}/fees

Listet die Beiträge einer Person (#719), die laufenden zuerst. `amount` ist, was je Zahlung berechnet wird: 0 bei Befreiung und für beitragsfreie Ehrenmitglieder (`honorary_exempt`), sonst der eigene Betrag oder der der Art. Beiträge sehen nur Mitglieder mit `mitglieder.beitraege`, `mitglieder.lesen` allein genügt nicht.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Antwort `200`:** Liste von [`PersonFeeOut`](modelle.md#personfeeout).
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person.

### POST /api/v1/g/{slug}/register/people/{person_id}/fees

Weist einer Person eine Beitragsart zu, ab einem Tag und optional bis zu einem Tag. Mit `exempt` ist die Person befreit, `amount` überschreibt den Betrag der Art, `payer_person_id` nennt bei einer Familienart, wer zahlt. Die Änderung steht im Protokoll der Person.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Body:** [`PersonFeeIn`](modelle.md#personfeein).
- **Antwort `201`:** [`PersonFeeOut`](modelle.md#personfeeout).
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul oder für eine fremde Person, Beitragsart oder Zahlungspflichtigen, `409` für eine archivierte Art, `422` bei einem Ende vor dem Beginn, einem Betrag außerhalb des Bereichs, zu langer Bemerkung oder einem Zahlungspflichtigen, der die Person selbst ist oder dessen Daten gelöscht sind.

### PATCH /api/v1/g/{slug}/register/people/{person_id}/fees/{fee_id}

Ändert einen Beitrag einer Person. Ausgelassene Felder bleiben, `valid_to: null` entfernt das Ende, `amount: null` nimmt den Betrag der Art, `payer_person_id: null` entfernt den Zahlungspflichtigen.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Body:** [`PersonFeePatch`](modelle.md#personfeepatch).
- **Antwort `200`:** [`PersonFeeOut`](modelle.md#personfeeout).
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person, einen Beitrag, eine Art oder einen Zahlungspflichtigen, `422` wie bei `POST`. Wer schon zahlt, darf bleiben, auch wenn seine Daten inzwischen gelöscht sind.

### DELETE /api/v1/g/{slug}/register/people/{person_id}/fees/{fee_id}

Entfernt einen Beitrag einer Person.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person oder einen unbekannten Beitrag.

### GET /api/v1/g/{slug}/register/people/{person_id}/bank

Liest die Bankdaten einer Person (#719). Die IBAN liefert keine Route, nur `has_iban` und `iban_hint` (Land und letzte vier Stellen, etwa `DE•• •••• 3000`). Ohne gespeicherte Daten ist `exists` `false` und die übrigen Felder sind leer. `mandate_state` ist `expired`, wenn das Mandat 36 Monate nicht benutzt wurde, und `iban_changed`, wenn es zu einer früheren IBAN gehört. Die Mandatsfelder sind das Mandat für den Verein selbst, `mandates` nennt die für weitere Rechtsträger (#1391). Sind Bankdaten gespeichert, schreibt der Abruf einen Eintrag ins Zugriffsprotokoll (#724; derselbe Benutzer und dieselbe Person innerhalb von zehn Minuten nur einmal), nie mit einem Wert.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Antwort `200`:** [`BankOut`](modelle.md#bankout).
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person.

### PATCH /api/v1/g/{slug}/register/people/{person_id}/bank

Legt die Bankdaten einer Person an oder ändert sie. Ausgelassene Felder bleiben. Eine neue `iban` wird geprüft und verschlüsselt gespeichert, `iban: null` entfernt sie. Ist `mandate_date` gesetzt und keine Referenz vorhanden, bildet der Server sie aus der Mitgliedsnummer. Eine andere IBAN braucht ein neues Mandat: `mandate_state` ist dann `iban_changed` und kein Beitragslauf zieht ein, bis `mandate_reference` oder `mandate_date` einen neuen Wert bekommt. Den Tag zu leeren und denselben wieder einzutragen, erneuert das Mandat nicht. Das neue Mandat gilt als unbenutzt. Eine andere IBAN beendet auch die Mandate für weitere Rechtsträger, jedes wird für sich erneuert (#1391). Das Protokoll nennt die Änderung, nie die IBAN. Ändert die Anfrage nichts, steht sie als Ansehen im Zugriffsprotokoll (#1068), weil die Antwort die Bankdaten nennt.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Body:** [`BankPatch`](modelle.md#bankpatch).
- **Antwort `200`:** [`BankOut`](modelle.md#bankout).
- **Fehler:** `403` ohne `mitglieder.beitraege` und für einen KI-Assistenten, der `iban` sendet, `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person oder einen Kontoinhaber eines anderen Vereins, `409` bei Setzen oder Entfernen der IBAN, solange `DATA_ENCRYPTION_KEY` nicht gesetzt ist, und für eine vergebene Mandatsreferenz, `422` bei ungültiger IBAN, BIC, Zahlungsart, Mandatsreferenz oder Datum.

### DELETE /api/v1/g/{slug}/register/people/{person_id}/bank

Entfernt alle Bankdaten einer Person samt IBAN und den Mandaten für weitere Rechtsträger.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `mitglieder.beitraege` und immer für einen Aufruf über den MCP-Server (KI-Assistent, #1078), `404` bei ausgeschaltetem Modul, für eine fremde oder unbekannte Person und für eine Person ohne Bankdaten.

### PATCH /api/v1/g/{slug}/register/people/{person_id}/bank/mandates/{books_id}

Trägt das SEPA-Mandat ein, das eine Person einem Rechtsträger des Vereins erteilt hat, etwa dem Förderverein (#1391). Ausgelassene Felder bleiben. `books_id` kommt aus `mandates` der Bankdaten, die Id des Kontos meint das Mandat für den Verein selbst. Das Mandat gilt für das Konto der Person, eine IBAN nimmt die Route nicht an. Ein Beitragslauf zieht nur mit dem Mandat für seinen eigenen Rechtsträger ein. Für Referenz, Verfall und Erneuern gilt dasselbe wie bei den Bankdaten. Ändert die Anfrage nichts, steht sie als Ansehen im Zugriffsprotokoll.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Body:** [`MandateFieldsPatch`](modelle.md#mandatefieldspatch).
- **Antwort `200`:** [`BankOut`](modelle.md#bankout).
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul, für eine fremde oder unbekannte Person oder für Bücher, die der Verein nicht hat, `409` für eine Mandatsreferenz, die der Rechtsträger schon vergeben hat, `422` bei ungültiger Mandatsreferenz oder ungültigem Datum.

### GET /api/v1/g/{slug}/register/fee-runs

Listet die Beitragsläufe des Vereins (#720), den neuesten zuerst. Ein Lauf ist `draft`, bis ihn ein Mensch abschließt, danach `closed` und unveränderlich, oder `cancelled`, wenn er zurückgenommen wurde. Keine Antwort zum Einzug enthält eine IBAN, auch nicht gekürzt, nur die Datei selbst.

**Brechende Änderung (#1285):** `due_from` und `due_to` heißen `starts_on` und `ends_on`.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`FeeRunsOut`](modelle.md#feerunsout).
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul.

### POST /api/v1/g/{slug}/register/fee-runs

Bereitet einen Beitragslauf als Entwurf vor: welche Beitragsarten, welche Fälligkeiten (`starts_on` bis `ends_on`, höchstens ein Jahr) und wann die Bank einzieht. Berechnet wird erst beim Abschließen. Ein Lauf zieht für einen Rechtsträger ein, mit dessen Gläubiger-ID, Konto und Mandaten (#1391).

**Brechende Änderung (#1285):** `due_from` und `due_to` heißen `starts_on` und `ends_on`.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Body:** [`FeeRunIn`](modelle.md#feerunin).
- **Antwort `201`:** [`FeeRunOut`](modelle.md#feerunout).
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul oder für eine Beitragsart eines anderen Vereins, `422` für Beitragsarten verschiedener Rechtsträger, Tage in falscher Reihenfolge, mehr als ein Jahr oder einen Einzug vor der letzten Fälligkeit, vor dem nächsten möglichen Tag, mehr als 90 Tage voraus, am Wochenende oder an einem Bankfeiertag.

### GET /api/v1/g/{slug}/register/fee-runs/{fee_run_id}

Liest einen Beitragslauf. Anzahl und Summen stehen erst nach dem Abschließen darin, für einen Entwurf rechnet sie `…/preview`.

**Brechende Änderung (#1285):** `due_from` und `due_to` heißen `starts_on` und `ends_on`.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Antwort `200`:** [`FeeRunOut`](modelle.md#feerunout).
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul oder für einen unbekannten Lauf oder einen eines anderen Vereins.

### PATCH /api/v1/g/{slug}/register/fee-runs/{fee_run_id}

Ändert einen Entwurf. Ausgelassene Felder bleiben, `fee_kind_ids` ersetzt alle Beitragsarten.

**Brechende Änderung (#1285):** `due_from` und `due_to` heißen `starts_on` und `ends_on`.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Body:** [`FeeRunPatch`](modelle.md#feerunpatch).
- **Antwort `200`:** [`FeeRunOut`](modelle.md#feerunout).
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul oder für einen unbekannten Lauf oder einen eines anderen Vereins, `409` (`closed`), sobald der Lauf abgeschlossen ist, `422` wie bei `POST`.

### DELETE /api/v1/g/{slug}/register/fee-runs/{fee_run_id}

Löscht einen Entwurf. Ein abgeschlossener Lauf bleibt als Nachweis.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul oder für einen unbekannten Lauf oder einen eines anderen Vereins, `409` (`closed`), sobald der Lauf abgeschlossen ist.

### GET /api/v1/g/{slug}/register/fee-runs/{fee_run_id}/preview

Rechnet aus, was ein Entwurf jetzt berechnen und einziehen würde: eine Position je Zahler mit ihren Forderungen, was ausgelassen wird und was dem Abschließen im Weg steht. Forderungen aus früheren Läufen, die noch einzuziehen sind, stehen mit `fee_charge_id` darin. Der `fingerprint` gehört zu genau dieser Vorschau und wird beim Abschließen mitgeschickt.

**Brechende Änderung (#1285):** In den `items` einer Position heißen `period_from` und `period_to` jetzt `starts_on` und `ends_on`.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Antwort `200`:** [`FeeRunPreviewOut`](modelle.md#feerunpreviewout).
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul oder für einen unbekannten Lauf oder einen eines anderen Vereins, `409` (`closed`), sobald der Lauf abgeschlossen ist.

### PUT /api/v1/g/{slug}/register/fee-runs/{fee_run_id}/exclusions/{person_id}

Nimmt einen Zahler aus einem Entwurf heraus: Der Lauf berechnet und zieht für ihn nichts ein. Ein zweiter Aufruf ändert nichts.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul oder für einen unbekannten Lauf oder einen eines anderen Vereins, `409` (`closed`), sobald der Lauf abgeschlossen ist.

### DELETE /api/v1/g/{slug}/register/fee-runs/{fee_run_id}/exclusions/{person_id}

Nimmt einen Zahler wieder in den Entwurf auf.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul oder für einen unbekannten Lauf oder einen eines anderen Vereins, `409` (`closed`), sobald der Lauf abgeschlossen ist.

### POST /api/v1/g/{slug}/register/fee-runs/{fee_run_id}/close

Schließt einen Lauf endgültig ab: Er berechnet die Beiträge, legt je Zahler mit Lastschrift eine Lastschrift an und erzeugt die Datei für die Bank. Was die Datei einzieht, gilt ab dem Einzugstag als bezahlt, alles andere bleibt offen. Führt der Verein die Buchhaltung, entsteht dort ein Vorschlag über die Summe der Lastschriften. Ein doppelt gesendeter Aufruf wird beim zweiten Mal abgelehnt.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Body:** [`FeeRunCloseIn`](modelle.md#feerunclosein).
- **Antwort `200`:** [`FeeRunOut`](modelle.md#feerunout).
- **Fehler:** `403` ohne `mitglieder.beitraege` und immer für einen KI-Assistenten (MCP), `404` bei ausgeschaltetem Modul oder für einen unbekannten Lauf oder einen eines anderen Vereins, `409`: `closed`, wenn er schon abgeschlossen ist, `version_conflict`, wenn sich seit der Vorschau etwas geändert hat (neu laden und wieder zeigen), `creditor_id_changed`, wenn die Vorschau davor warnt und `confirm_creditor_id` fehlt, `data_locked` ohne passenden Schlüssel, sonst `conflict` mit dem Grund aus `blockers`.

### POST /api/v1/g/{slug}/register/fee-runs/{fee_run_id}/cancel

Nimmt einen abgeschlossenen Lauf zurück, dessen Datei die Bank **nicht** ausgeführt hat (nie eingereicht oder abgelehnt). Seine Forderungen entfallen, die aus früheren Läufen sind wieder offen, die Mandate stehen wie vorher, die Datei ist gelöscht. Hat die Bank die Datei doch ausgeführt, würde ein neuer Lauf dasselbe noch einmal einziehen. Ab dem Tag des Einzugs (`collect_on`) verlangt ein Lauf mit Lastschriften deshalb `confirm_not_collected`.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Body (optional):** [`FeeRunCancelIn`](modelle.md#feeruncancelin).
- **Antwort `200`:** [`FeeRunOut`](modelle.md#feerunout).
- **Fehler:** `403` ohne `mitglieder.beitraege` und immer für einen KI-Assistenten (MCP), `404` bei ausgeschaltetem Modul oder für einen unbekannten Lauf oder einen eines anderen Vereins, `409`, wenn er nicht abgeschlossen ist, `already_done`, wenn eine Lastschrift zurückkam oder der Einzug gebucht ist, `collection_due`, wenn der Tag des Einzugs erreicht ist und `confirm_not_collected` fehlt.

### GET /api/v1/g/{slug}/register/fee-runs/{fee_run_id}/file

Lädt die Datei für die Bank (`pain.008.001.08`, SEPA-Basislastschrift), bei jedem Abruf dieselben Bytes. Sie enthält die IBANs aller Zahler, der Abruf steht deshalb für jeden von ihnen im Zugriffsprotokoll (`collect`). `Cache-Control: no-store`.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Antwort `200`:** die Datei (`application/xml`).
- **Fehler:** `403` ohne `mitglieder.beitraege` und immer für einen KI-Assistenten (MCP), `404` bei ausgeschaltetem Modul oder für einen unbekannten Lauf oder einen eines anderen Vereins, `409`: `nothing_to_download` für einen Entwurf, einen zurückgenommenen Lauf, einen ohne Lastschrift und nach einem Kontoumzug, `data_locked` ohne passenden Schlüssel.

### GET /api/v1/g/{slug}/register/fee-runs/{fee_run_id}/debits

Listet die Lastschriften eines Laufs nach dem Namen des Zahlers, für einen Entwurf keine.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Antwort `200`:** Liste von [`FeeDebitOut`](modelle.md#feedebitout).
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul oder für einen unbekannten Lauf oder einen eines anderen Vereins.

### POST /api/v1/g/{slug}/register/fee-runs/{fee_run_id}/debits/{fee_debit_id}/return

Trägt eine Rücklastschrift ein: Die Forderungen der Lastschrift sind wieder offen. Mit `collect_again` zieht der nächste Lauf sie noch einmal ein, mit `charge_fee` schuldet der Zahler zusätzlich die Gebühr der Bank. Manche Rückgaben meldet die Bank schon vor dem Tag des Einzugs, sie gehen ab dem Tag, an dem der Lauf abgeschlossen wurde. Vor dem Tag des Einzugs verlangt die Route `confirm_refused`, weil die Datei die Lastschrift weiter enthält und der nächste Lauf sonst doppelt einziehen könnte.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Body:** [`FeeDebitReturnIn`](modelle.md#feedebitreturnin).
- **Antwort `200`:** [`FeeDebitOut`](modelle.md#feedebitout).
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul, für einen fremden oder unbekannten Lauf oder eine Lastschrift eines anderen Laufs, `409`: `already_done`, wenn sie schon zurückkam, `collection_ahead`, wenn der Tag des Einzugs noch kommt und `confirm_refused` fehlt, `422` für einen Tag vor dem Abschluss des Laufs oder in der Zukunft.

### GET /api/v1/g/{slug}/register/fee-charges

Listet, was Mitglieder schulden, bezahlt haben oder nicht mehr zahlen müssen, nach Zahler und Fälligkeit. Forderungen entstehen beim Abschließen eines Laufs und durch die Gebühr einer Rücklastschrift. `amount` ist die Summe aller Treffer, nicht nur der Seite.

**Brechende Änderung (#1285):** `period_from` und `period_to` heißen `starts_on` und `ends_on`.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Parameter:** `status` (`open`, `paid` oder `waived`), `fee_run_id` (was dieser Lauf berechnet oder eingezogen hat), `q` (Teil eines Namens oder einer Mitgliedsnummer, höchstens 100 Zeichen), `books_id` (was dem Rechtsträger mit diesen Büchern zusteht, #1391).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`FeeChargesOut`](modelle.md#feechargesout).
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul.

### GET /api/v1/g/{slug}/register/fee-charges/bank-matches

Schlägt Geldeingänge aus den Kontoauszügen der Buchhaltung vor, die zu offenen Forderungen passen (Betrag und Name oder Mitgliedsnummer im Verwendungszweck, die letzten zwölf Monate). Eingetragen wird dabei nichts, das macht `POST …/payments` mit `bank_transaction_id`. Die Liste ist leer, wenn der Verein keine Bücher in Tutti führt oder das Mitglied sie nicht lesen darf (`buchhaltung.lesen` in der führenden Gruppe).

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Antwort `200`:** Liste von [`FeeMatchOut`](modelle.md#feematchout).
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul.

### POST /api/v1/g/{slug}/register/fee-charges/payments

Trägt ein, dass offene Forderungen per Überweisung oder bar bezahlt wurden. Mit `bank_transaction_id` kommt der Tag vom Umsatz, und der Umsatz bezahlt danach nichts anderes mehr.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Body:** [`FeePaymentIn`](modelle.md#feepaymentin).
- **Antwort `201`:** Liste von [`FeeChargeOut`](modelle.md#feechargeout).
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul oder für eine fremde Forderung oder einen fremden Umsatz, `409`, wenn eine Forderung schon bezahlt oder erlassen ist oder der Umsatz schon etwas anderes bezahlt hat, `422` ohne Tag, für einen Tag in der Zukunft, `direct_debit` als Zahlweg oder einen Umsatz über einen anderen Betrag. `errors` nennt bei einer bezahlten oder erlassenen Forderung ihre Stelle (`fee_charge_ids.1`), sonst das Feld.

### PATCH /api/v1/g/{slug}/register/fee-charges/{fee_charge_id}

Legt fest, ob der nächste Lauf eine offene Forderung per Lastschrift einzieht.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Body:** [`FeeChargePatch`](modelle.md#feechargepatch).
- **Antwort `200`:** [`FeeChargeOut`](modelle.md#feechargeout).
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul oder für eine unbekannte Forderung oder eine eines anderen Vereins, `409`, wenn sie bezahlt oder erlassen ist oder der Zahler nicht per Lastschrift zahlt. Im letzten Fall nennt `errors` `to_collect`.

### DELETE /api/v1/g/{slug}/register/fee-charges/{fee_charge_id}/payment

Öffnet eine Forderung wieder, deren Zahlung aus Versehen eingetragen wurde. Eine eingezogene öffnet nur die Rücklastschrift.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul oder für eine unbekannte Forderung oder eine eines anderen Vereins, `409`, wenn sie nicht bezahlt ist oder eingezogen wurde.

### POST /api/v1/g/{slug}/register/fee-charges/{fee_charge_id}/waiver

Erlässt eine offene Forderung (#1225): Der Verein verzichtet auf das Geld, sie gilt als erledigt, und kein Lauf zieht sie ein oder berechnet den Zeitraum noch einmal. Hat ein Lauf im Entwurf sie schon in der Vorschau, fällt sie dort heraus, und die Vorschau muss vor dem Abschließen neu geprüft werden. Ist sie schon eingezogen, geht der Erlass erst nach der Rücklastschrift. Der Verlauf des Zahlers nennt den Erlass, nicht den Grund.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Body:** [`FeeWaiverIn`](modelle.md#feewaiverin).
- **Antwort `201`:** [`FeeChargeOut`](modelle.md#feechargeout).
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul oder für eine unbekannte Forderung oder eine eines anderen Vereins, `409` `already_done`, wenn sie bezahlt, eingezogen oder schon erlassen ist, `422` ohne Grund oder für einen zu langen.

### DELETE /api/v1/g/{slug}/register/fee-charges/{fee_charge_id}/waiver

Nimmt den Erlass zurück: Die Forderung ist wieder offen, der Grund ist gelöscht. Eingezogen wird sie erst, wenn `to_collect` wieder gesetzt ist.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul oder für eine unbekannte Forderung oder eine eines anderen Vereins, `409`, wenn sie nicht erlassen ist.

### GET /api/v1/g/{slug}/register/people/{person_id}/fee-account

Liest das Beitragskonto einer Person: je Kalenderjahr, was sie bezahlt hat, noch schuldet und was der Verein erlassen hat, das neueste zuerst. Was andere für die Person zahlen (Familienbeitrag), steht in `charges`, zählt aber nicht in den Summen.

**Brechende Änderung (#1285):** In `charges` heißen `period_from` und `period_to` jetzt `starts_on` und `ends_on`.

- **Rolle:** Mitglied mit `mitglieder.beitraege`. **Modul:** `mitglieder`.
- **Antwort `200`:** Liste von [`FeeAccountYearOut`](modelle.md#feeaccountyearout).
- **Fehler:** `403` ohne `mitglieder.beitraege`, `404` bei ausgeschaltetem Modul oder für eine fremde oder unbekannte Person.

### GET /api/v1/g/{slug}/register/changes

Listet die offenen Hinweise „Geänderte Daten“ (#715): was Mitglieder an ihren eigenen Angaben geändert haben, der älteste zuerst. Ein Hinweis nennt die Person und den Teil (`address`, `contact`, `sharing`, `consent`, `photo`), nie die Werte. Mehrere Änderungen desselben Teils vor dem Abhaken ergeben einen Hinweis mit der Zeit der letzten.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`ChangeNoticePage`](modelle.md#changenoticepage).
- **Fehler:** `403` ohne `mitglieder.bearbeiten`, `404` bei ausgeschaltetem Modul.

### POST /api/v1/g/{slug}/register/changes/{notice_id}/done

Hakt einen Hinweis als erledigt ab. Ein Hinweis, der schon erledigt ist, bleibt unverändert; eine spätere Änderung desselben Teils eröffnet einen neuen.

- **Rolle:** Mitglied mit `mitglieder.bearbeiten`. **Modul:** `mitglieder`.
- **Antwort `200`:** [`ChangeNoticeOut`](modelle.md#changenoticeout) mit `done_at`.
- **Fehler:** `403` ohne `mitglieder.bearbeiten`, `404` bei ausgeschaltetem Modul oder für einen unbekannten Hinweis oder einen eines anderen Vereins.

## Buchhaltung

### GET /api/v1/g/{slug}/accounting

Meldet, dass die Gruppe die Buchhaltung führt, und dient Clients als Prüfung, ob das Modul eingeschaltet ist und das Token es lesen darf. Die Buchhaltung gehört dem Verein (dem Konto, `scope` = `account`) und läuft nur in der führenden Gruppe. Führt das Konto Bücher für mehrere Rechtsträger (`several_entities`, #1390), nennt `legal_entity`, wessen Bücher das sind, Apps zeigen den Namen dann über der Buchhaltung. Die Übergabe an den Steuerberater folgt mit dem Meilenstein „Modul: Buchhaltung“ (#691 bis #707).

- **Rolle:** Mitglied mit `buchhaltung.lesen` (Standardrollen Kassier, Kassenprüfer und Vorstand). **Modul:** `buchhaltung`.
- **Antwort `200`:** [`AccountingInfoOut`](modelle.md#accountinginfoout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404`, wenn die Gruppe das Modul ausgeschaltet hat (auch, weil eine andere Gruppe des Kontos es führt) oder das Token kein Mitglied der Gruppe ist.

### GET /api/v1/g/{slug}/accounting/setup/settings

Liest die allgemeinen Einstellungen der Bücher (#693): Beginn des Geschäftsjahrs, Gemeinnützigkeit, Finanzamt, Nummern bei DATEV, Kontenrahmen und den Umsatzsteuerstatus von heute.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`AccountingSettingsOut`](modelle.md#accountingsettingsout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul.

### PATCH /api/v1/g/{slug}/accounting/setup/settings

Ändert die allgemeinen Einstellungen. Ein neuer Startmonat gilt erst für das nächste angelegte Geschäftsjahr, davor entsteht ein Rumpfjahr. Ein neuer Betrag für die zweite Freigabe (`second_approval_from`) steht danach im Protokoll der Bücher.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Body:** [`AccountingSettingsPatch`](modelle.md#accountingsettingspatch).
- **Antwort `200`:** [`AccountingSettingsOut`](modelle.md#accountingsettingsout).
- **Fehler:** `403` ohne `buchhaltung.einrichten` und für einen KI-Assistenten, der `second_approval_from` mitschickt, `404` bei ausgeschaltetem Modul, `409` für eine neue Länge der Kontonummern, solange es Sachkonten gibt, `422` bei ungültigen Werten.

### GET /api/v1/g/{slug}/accounting/setup/checklist

Meldet, welche Schritte der Einrichtung erledigt sind. Die Startseite zeigt dieselbe Liste, bis `complete` wahr ist.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`AccountingChecklistOut`](modelle.md#accountingchecklistout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul.

### GET /api/v1/g/{slug}/accounting/setup/vat-periods

Liest den Verlauf des Umsatzsteuerstatus, den neuesten Eintrag zuerst. Ohne Eintrag gilt der Verein als Kleinunternehmer. Es zählt der Tag der Leistung, ohne ihn das Belegdatum, ohne beide das Buchungsdatum.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`VatPeriodsOut`](modelle.md#vatperiodsout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul.

### POST /api/v1/g/{slug}/accounting/setup/vat-periods

Setzt den Status ab einem Tag; gibt es für den Tag schon einen Eintrag, wird er ersetzt. Bestehende Buchungen bleiben, `entries_against_status` zählt die, die nicht mehr passen. Jede Änderung steht im Prüfprotokoll.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Body:** [`VatPeriodIn`](modelle.md#vatperiodin).
- **Antwort `201`:** [`VatPeriodsOut`](modelle.md#vatperiodsout).
- **Fehler:** `403` ohne `buchhaltung.einrichten`, `404` bei ausgeschaltetem Modul, `409` (`closed`), wenn der Tag festgeschrieben ist, `422` bei unbekanntem Status.

### DELETE /api/v1/g/{slug}/accounting/setup/vat-periods/{vat_period_id}

Entfernt einen Eintrag, danach gilt wieder der Status davor. Antwortet mit dem neuen Verlauf.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`VatPeriodsOut`](modelle.md#vatperiodsout).
- **Fehler:** `403` ohne `buchhaltung.einrichten`, `404` bei ausgeschaltetem Modul oder für einen Eintrag eines anderen Vereins, `409` (`closed`), wenn sein erster Tag festgeschrieben ist.

### GET /api/v1/g/{slug}/accounting/setup/tax-keys

Listet die Steuerschlüssel mit den Sätzen eines Tages und ob sie mit dem Umsatzsteuerstatus dieses Tages wählbar sind. Für Kleinunternehmer haben nur Umsatzsteuer und Vorsteuer (`output_*`, `input_*`) `available: false`.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `day` (Datum, Tag der Leistung, ohne Angabe heute).
- **Antwort `200`:** [`TaxKeysOut`](modelle.md#taxkeysout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul.

### GET /api/v1/g/{slug}/accounting/setup/ledger-accounts

Listet den Kontenplan nach Nummer, archivierte eingeschlossen, mit der Zahl der Buchungszeilen.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** Liste von [`LedgerAccountOut`](modelle.md#ledgeraccountout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul.

### POST /api/v1/g/{slug}/accounting/setup/ledger-accounts

Legt ein Sachkonto an.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Body:** [`LedgerAccountIn`](modelle.md#ledgeraccountin).
- **Antwort `201`:** [`LedgerAccountOut`](modelle.md#ledgeraccountout).
- **Fehler:** `403` ohne `buchhaltung.einrichten`, `404` bei ausgeschaltetem Modul, `409` für eine vergebene Nummer, `422` für eine Nummer falscher Länge oder einen Steuerschlüssel, der nicht zur Art passt.

### POST /api/v1/g/{slug}/accounting/setup/ledger-accounts/load-chart

Übernimmt den mitgelieferten Auszug aus dem Kontenrahmen SKR 42 für Vereine. Vorhandene Nummern bleiben unverändert, ein zweiter Aufruf ergänzt nur, was fehlt. Nur beim ersten Mal werden auch die Konten für Vorschläge gesetzt. Hat der Verein noch keine Kontengruppen, kommen die des Auszugs (#701) mit, Konten ohne Gruppe werden ihnen zugeordnet.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Body:** [`ChartIn`](modelle.md#chartin).
- **Antwort `200`:** [`ChartOut`](modelle.md#chartout).
- **Fehler:** `403` ohne `buchhaltung.einrichten`, `404` bei ausgeschaltetem Modul, `409`, wenn die Länge der Kontonummern nicht zum Kontenrahmen passt.

### PATCH /api/v1/g/{slug}/accounting/setup/ledger-accounts/{ledger_account_id}

Ändert ein Sachkonto. `sphere: null` und `default_tax_key: null` entfernen den Vorschlag, `ledger_group_id: null` nimmt das Konto aus seiner Kontengruppe. Ein archiviertes wird nicht mehr angeboten, seine Buchungen bleiben.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Body:** [`LedgerAccountPatch`](modelle.md#ledgeraccountpatch).
- **Antwort `200`:** [`LedgerAccountOut`](modelle.md#ledgeraccountout).
- **Fehler:** `403` ohne `buchhaltung.einrichten`, `404` bei ausgeschaltetem Modul oder für ein Konto eines anderen Vereins, `409` für eine vergebene Nummer, für eine neue Nummer, wenn darauf gebucht ist, für eine neue Art, wenn das Konto benutzt wird, und beim Archivieren, solange ein nicht archiviertes Geldkonto es hat, `422` bei ungültigen Werten und für eine Kontengruppe der anderen Seite.

### DELETE /api/v1/g/{slug}/accounting/setup/ledger-accounts/{ledger_account_id}

Löscht ein Sachkonto, das nichts benutzt.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `buchhaltung.einrichten`, `404` bei ausgeschaltetem Modul oder für ein Konto eines anderen Vereins, `409`, solange es benutzt wird (stattdessen mit `archived` archivieren).

### GET /api/v1/g/{slug}/accounting/setup/ledger-groups

Listet die Kontengruppen (#701), die für Einnahmen zuerst, je Seite in ihrer Reihenfolge. Sie fassen Sachkonten für Budget und Berichte zusammen.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** Liste von [`LedgerGroupOut`](modelle.md#ledgergroupout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul.

### POST /api/v1/g/{slug}/accounting/setup/ledger-groups

Legt eine Kontengruppe an, als letzte ihrer Seite. Sachkonten kommen über deren `ledger_group_id` hinein.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Body:** [`LedgerGroupIn`](modelle.md#ledgergroupin).
- **Antwort `201`:** [`LedgerGroupOut`](modelle.md#ledgergroupout).
- **Fehler:** `403` ohne `buchhaltung.einrichten`, `404` bei ausgeschaltetem Modul, `409` für einen Namen, den es auf dieser Seite schon gibt, und ab 100 Kontengruppen, `422` bei ungültigen Werten.

### PATCH /api/v1/g/{slug}/accounting/setup/ledger-groups/{ledger_group_id}

Benennt eine Kontengruppe um oder setzt sie an eine andere Stelle, die übrigen rücken nach. Einnahmen oder Ausgaben steht fest.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Body:** [`LedgerGroupPatch`](modelle.md#ledgergrouppatch).
- **Antwort `200`:** [`LedgerGroupOut`](modelle.md#ledgergroupout).
- **Fehler:** `403` ohne `buchhaltung.einrichten`, `404` bei ausgeschaltetem Modul oder für eine Kontengruppe eines anderen Vereins, `409` für einen vergebenen Namen, `422` bei ungültigen Werten.

### DELETE /api/v1/g/{slug}/accounting/setup/ledger-groups/{ledger_group_id}

Löscht eine Kontengruppe. Ihre Sachkonten bleiben ohne Gruppe bestehen.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `buchhaltung.einrichten`, `404` bei ausgeschaltetem Modul oder für eine Kontengruppe eines anderen Vereins, `409`, solange es Planwerte für sie gibt.

### GET /api/v1/g/{slug}/accounting/setup/proposal-accounts

Liest, welches Sachkonto die Vorschläge anderer Module bekommen, eine Zeile je Anlass.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** Liste von [`ProposalAccountOut`](modelle.md#proposalaccountout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul.

### PATCH /api/v1/g/{slug}/accounting/setup/proposal-accounts

Ändert die Konten für Vorschläge. Nur die genannten Anlässe ändern sich.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Body:** [`ProposalAccountsPatch`](modelle.md#proposalaccountspatch).
- **Antwort `200`:** Liste von [`ProposalAccountOut`](modelle.md#proposalaccountout).
- **Fehler:** `403` ohne `buchhaltung.einrichten`, `404` bei ausgeschaltetem Modul, `422` für ein archiviertes Konto, eines der Art `money` oder eines anderen Vereins. `errors` nennt das Thema (`accounts.repair`).

### GET /api/v1/g/{slug}/accounting/setup/money-accounts

Listet die Geldkonten nach Name, archivierte eingeschlossen. Von einer IBAN kommt nur der Hinweis.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** Liste von [`MoneyAccountOut`](modelle.md#moneyaccountout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul.

### POST /api/v1/g/{slug}/accounting/setup/money-accounts

Legt ein Geldkonto an. Es braucht ein eigenes Sachkonto der Art `money`.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Body:** [`MoneyAccountIn`](modelle.md#moneyaccountin).
- **Antwort `201`:** [`MoneyAccountOut`](modelle.md#moneyaccountout).
- **Fehler:** `403` ohne `buchhaltung.einrichten` und für eine IBAN von einem KI-Assistenten, `404` bei ausgeschaltetem Modul, `409` für ein Sachkonto, das schon ein Geldkonto hat, und für eine IBAN ohne `DATA_ENCRYPTION_KEY`, `422` für eine ungültige IBAN, eine IBAN bei anderer Art als `bank` oder ein falsches Sachkonto.

### PATCH /api/v1/g/{slug}/accounting/setup/money-accounts/{money_account_id}

Ändert ein Geldkonto. `iban: null` oder eine andere Art als `bank` entfernt sie.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Body:** [`MoneyAccountPatch`](modelle.md#moneyaccountpatch).
- **Antwort `200`:** [`MoneyAccountOut`](modelle.md#moneyaccountout).
- **Fehler:** `403` ohne `buchhaltung.einrichten` und für eine IBAN von einem KI-Assistenten oder wenn er die Art eines Kontos mit IBAN so ändert, dass sie wegfiele (#1124), `404` bei ausgeschaltetem Modul oder für ein Geldkonto eines anderen Vereins, `409` für ein anderes Sachkonto, wenn schon gebucht ist oder es ein anderes Geldkonto hat, und für eine IBAN ohne `DATA_ENCRYPTION_KEY`, `422` bei ungültigen Werten.

### DELETE /api/v1/g/{slug}/accounting/setup/money-accounts/{money_account_id}

Löscht ein Geldkonto ohne Buchungen mit seinen Anfangsbeständen.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `buchhaltung.einrichten` und für einen KI-Assistenten, wenn das Konto eine IBAN hat (#1124), `404` bei ausgeschaltetem Modul oder für ein Geldkonto eines anderen Vereins, `409`, sobald darauf gebucht oder ein Kontoauszug dazu eingelesen ist, eine wiederkehrende Buchung es nutzt oder ein Anfangsbestand davon festgeschrieben ist (stattdessen archivieren).

### GET /api/v1/g/{slug}/accounting/setup/money-accounts/{money_account_id}/csv-mapping

Liest, welche Spalten die CSV-Dateien eines Geldkontos haben (#696). `null`, solange nur die bekannten Formate gelesen werden: CSV-CAMT der Banken und der Aktivitätenbericht von PayPal auf Deutsch.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`CsvMappingOut`](modelle.md#csvmappingout) oder `null`.
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul oder für ein Geldkonto eines anderen Vereins.

### PUT /api/v1/g/{slug}/accounting/setup/money-accounts/{money_account_id}/csv-mapping

Legt fest, was die Spalten der CSV-Dateien eines Geldkontos bedeuten. Danach liest `POST …/accounting/bank-imports` jede Datei damit, in der alle genannten Spalten vorkommen. Groß- und Kleinschreibung, Umlaute, Leer- und Satzzeichen in den Namen spielen keine Rolle.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`CsvMappingIn`](modelle.md#csvmappingin).
- **Antwort `200`:** [`CsvMappingOut`](modelle.md#csvmappingout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für ein Geldkonto eines anderen Vereins, `422` ohne Spalte für das Datum oder wenn nicht entweder `amount` oder `amount_in`/`amount_out` angegeben ist.

### DELETE /api/v1/g/{slug}/accounting/setup/money-accounts/{money_account_id}/csv-mapping

Vergisst die Spalten wieder, danach werden nur noch die bekannten Formate gelesen.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für ein Geldkonto eines anderen Vereins.

### GET /api/v1/g/{slug}/accounting/setup/cost-centers

Listet die Kostenstellen: Gruppen, Projekte, eigene, jeweils nach Name, archivierte eingeschlossen. Jede Gruppe des Vereins hat von selbst eine, ein Projekt bekommt sie über [`PUT …/cost-center`](#put-apiv1gslugorganisationprojectsproject_idcost-center).

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** Liste von [`CostCenterOut`](modelle.md#costcenterout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul.

### POST /api/v1/g/{slug}/accounting/setup/cost-centers

Legt eine eigene Kostenstelle an.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Body:** [`CostCenterIn`](modelle.md#costcenterin).
- **Antwort `201`:** [`CostCenterOut`](modelle.md#costcenterout).
- **Fehler:** `403` ohne `buchhaltung.einrichten`, `404` bei ausgeschaltetem Modul, `409` für ein vergebenes Kürzel, `422` für ein Kürzel mit unerlaubten Zeichen.

### PATCH /api/v1/g/{slug}/accounting/setup/cost-centers/{cost_center_id}

Ändert Name, Kürzel oder Archivierung. Mit einem eigenen Namen folgt sie Gruppe oder Projekt nicht mehr, wenn diese umbenannt werden.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Body:** [`CostCenterPatch`](modelle.md#costcenterpatch).
- **Antwort `200`:** [`CostCenterOut`](modelle.md#costcenterout).
- **Fehler:** `403` ohne `buchhaltung.einrichten`, `404` bei ausgeschaltetem Modul oder für eine Kostenstelle eines anderen Vereins, `409` für ein vergebenes Kürzel, `422` bei ungültigen Werten.

### DELETE /api/v1/g/{slug}/accounting/setup/cost-centers/{cost_center_id}

Löscht eine Kostenstelle ohne Buchungen, die für keine Gruppe und kein Projekt steht.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `buchhaltung.einrichten`, `404` bei ausgeschaltetem Modul oder für eine Kostenstelle eines anderen Vereins, `409`, solange `deletable` falsch ist (stattdessen archivieren).

### GET /api/v1/g/{slug}/accounting/setup/recurring-entries

Listet die wiederkehrenden Buchungen (#1004), etwa Miete oder Versicherung: nach dem nächsten Termin, pausierte und beendete zuletzt. An jedem Termin entsteht ein Entwurf, gebucht wird nie von selbst. `obstacle` nennt den Grund, wenn der Termin da ist und kein Entwurf entstehen konnte (Zeitraum festgeschrieben, kein offenes Geschäftsjahr, Konto archiviert). Der Termin wartet dann, bis der Grund weg ist oder jemand ihn auslässt.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** Liste von [`RecurringEntryOut`](modelle.md#recurringentryout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul.

### POST /api/v1/g/{slug}/accounting/setup/recurring-entries

Legt eine wiederkehrende Buchung an. Ist der erste Termin heute oder vorbei, entstehen die fälligen Entwürfe sofort, sonst im nächtlichen Wartungslauf.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`RecurringEntryIn`](modelle.md#recurringentryin).
- **Antwort `201`:** [`RecurringEntrySavedOut`](modelle.md#recurringentrysavedout), nach einem Entwurf schon mit dem nächsten Termin.
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul, `409` für einen festgeschriebenen Termin, `422`, wenn Geldkonto, Sachkonto oder Kostenstelle fehlen oder von einem anderen Verein sind, ein Steuerschlüssel nicht passt, die Angaben zur Umbuchung nicht stimmen, das Ende vor dem ersten Termin liegt oder dieser mehr als zehn Jahre entfernt ist. Ist eines davon archiviert, ist es `409` mit `archived`. `errors` nennt bei einer Zeile ihre Stelle in der Liste (`lines.1.ledger_account_id`).

### GET /api/v1/g/{slug}/accounting/setup/recurring-entries/{recurring_entry_id}

Liest eine wiederkehrende Buchung.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`RecurringEntryOut`](modelle.md#recurringentryout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul oder für eine wiederkehrende Buchung eines anderen Vereins.

### PATCH /api/v1/g/{slug}/accounting/setup/recurring-entries/{recurring_entry_id}

Ändert, pausiert oder beendet eine wiederkehrende Buchung. Schon entstandene Entwürfe ändern sich nicht mit. Mit `paused` = `false` geht es mit dem nächsten Termin ab heute weiter, Termine aus der Pause werden nicht nachgeholt. Dasselbe gilt, wenn eine beendete ein neues Ende bekommt.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`RecurringEntryPatch`](modelle.md#recurringentrypatch).
- **Antwort `200`:** [`RecurringEntrySavedOut`](modelle.md#recurringentrysavedout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine wiederkehrende Buchung eines anderen Vereins, `409` für einen neuen Termin in einem festgeschriebenen Zeitraum, `422`, wenn Geldkonto, Sachkonto oder Kostenstelle fehlen oder von einem anderen Verein sind, ein Steuerschlüssel nicht passt, die Angaben zur Umbuchung nicht stimmen oder der Termin mehr als zehn Jahre entfernt ist. Ist eines davon archiviert, ist es `409` mit `archived`.

### DELETE /api/v1/g/{slug}/accounting/setup/recurring-entries/{recurring_entry_id}

Löscht eine wiederkehrende Buchung. Entwürfe und Buchungen daraus bleiben und verlieren nur den Verweis.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine wiederkehrende Buchung eines anderen Vereins.

### POST /api/v1/g/{slug}/accounting/setup/recurring-entries/{recurring_entry_id}/skip

Lässt den nächsten Termin aus: Für ihn entsteht kein Entwurf, danach geht es wie gewohnt weiter.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`SkipIn`](modelle.md#skipin).
- **Antwort `200`:** [`RecurringEntrySavedOut`](modelle.md#recurringentrysavedout) mit dem Termin danach.
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine wiederkehrende Buchung eines anderen Vereins, `409`, wenn sie beendet ist oder ihr nächster Termin inzwischen ein anderer ist.

### GET /api/v1/g/{slug}/accounting/setup/bank-rules

Listet die Bankregeln (#696). Eine Regel sagt, auf welches Sachkonto und welche Kostenstelle Umsätze einer IBAN oder mit einem Text gehören. Sie füllt nur das Formular einer neuen Buchung vor, von selbst wird nie gebucht.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** Liste von [`BankRuleOut`](modelle.md#bankruleout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul.

### POST /api/v1/g/{slug}/accounting/setup/bank-rules

Legt eine Regel an, aus einem Umsatz (`transaction_id`) oder frei. Gibt es zu derselben Richtung, IBAN und demselben Text schon eine, wird diese geändert. Mit IBAN und Text müssen beide passen.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`BankRuleIn`](modelle.md#bankrulein).
- **Antwort `201`:** [`BankRuleOut`](modelle.md#bankruleout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für einen Umsatz eines anderen Vereins, `409` für eine IBAN ohne `DATA_ENCRYPTION_KEY` und ab 500 Regeln, `422` ohne IBAN und Text, mit `iban` und `transaction_id` zusammen, bei einem Text mit weniger als 3 Buchstaben oder Ziffern, einer ungültigen IBAN, der Richtung `transfer` und wenn Sachkonto oder Kostenstelle fehlen oder von einem anderen Verein sind. Ist eines davon archiviert, ist es `409` mit `archived`.

### PATCH /api/v1/g/{slug}/accounting/setup/bank-rules/{bank_rule_id}

Ändert eine Regel. Buchungen, die mit ihr entstanden sind, bleiben. Ohne `iban` bleibt die gespeicherte, `null` entfernt sie.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`BankRulePatch`](modelle.md#bankrulepatch).
- **Antwort `200`:** [`BankRuleOut`](modelle.md#bankruleout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine Regel eines anderen Vereins, `409` für eine IBAN ohne `DATA_ENCRYPTION_KEY`, `422` wie beim Anlegen.

### DELETE /api/v1/g/{slug}/accounting/setup/bank-rules/{bank_rule_id}

Löscht eine Regel. Buchungen, die mit ihr entstanden sind, bleiben.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine Regel eines anderen Vereins.

### GET /api/v1/g/{slug}/accounting/setup/fiscal-years

Listet die Geschäftsjahre, das neueste zuerst.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** Liste von [`FiscalYearOut`](modelle.md#fiscalyearout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul.

### POST /api/v1/g/{slug}/accounting/setup/fiscal-years

Legt ein Geschäftsjahr direkt nach dem letzten oder direkt vor dem ersten an. Zwischen den Jahren bleibt nie eine Lücke.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Body:** [`FiscalYearIn`](modelle.md#fiscalyearin).
- **Antwort `201`:** [`FiscalYearOut`](modelle.md#fiscalyearout).
- **Fehler:** `403` ohne `buchhaltung.einrichten`, `404` bei ausgeschaltetem Modul, `409`, wenn das Jahr schon da ist oder eine Lücke entstünde, `422` für ein Jahr außerhalb von 2000 bis 2100.

### DELETE /api/v1/g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}

Löscht das erste oder letzte Geschäftsjahr mit seinen Anfangsbeständen und seinem Budget, solange darin nicht gebucht ist.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `buchhaltung.einrichten`, `404` bei ausgeschaltetem Modul oder für ein Geschäftsjahr eines anderen Vereins, `409` mit Buchungen, für ein abgeschlossenes Jahr und für eines zwischen zwei anderen.

### GET /api/v1/g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/opening-balances

Liest, was zu Beginn des Jahres auf jedem Geldkonto lag, mit dem Endbestand des Vorjahres als Vorschlag.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** Liste von [`OpeningBalanceOut`](modelle.md#openingbalanceout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul oder für ein Geschäftsjahr eines anderen Vereins.

### PUT /api/v1/g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/opening-balances

Setzt die Anfangsbestände der genannten Geldkonten, die übrigen bleiben.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Body:** [`OpeningBalancesIn`](modelle.md#openingbalancesin).
- **Antwort `200`:** Liste von [`OpeningBalanceOut`](modelle.md#openingbalanceout).
- **Fehler:** `403` ohne `buchhaltung.einrichten`, `404` bei ausgeschaltetem Modul oder für ein Geschäftsjahr eines anderen Vereins, `409` für ein abgeschlossenes Jahr, `422` für ein unbekanntes Geldkonto oder einen ungültigen Betrag. `errors` nennt das Feld mit seiner Stelle in der Liste (`balances.1.amount`).

### GET /api/v1/g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/budget

Liest das Budget eines Geschäftsjahrs (#701): die Planwerte nach Kostenstelle mit ihren Summen.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`BudgetPlanOut`](modelle.md#budgetplanout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul oder für ein Geschäftsjahr eines anderen Vereins.

### POST /api/v1/g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/budget

Legt einen Planwert für ein Sachkonto oder eine Kontengruppe an, je Kostenstelle höchstens einen. Der Betrag gilt für das ganze Jahr.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Body:** [`BudgetLineIn`](modelle.md#budgetlinein).
- **Antwort `201`:** [`BudgetLineOut`](modelle.md#budgetlineout).
- **Fehler:** `403` ohne `buchhaltung.einrichten`, `404` bei ausgeschaltetem Modul oder für ein Geschäftsjahr eines anderen Vereins, `409` für ein abgeschlossenes Jahr, wenn es dafür schon einen Planwert gibt, und ab 1000 Planwerten im Jahr, `422`, wenn Sachkonto und Kontengruppe beide oder gar nicht genannt sind, für ein unbekanntes oder archiviertes Ziel und einen ungültigen Betrag.

### POST /api/v1/g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/budget/take-over

Übernimmt das Vorjahr als Anfang des Budgets: dessen Planwerte oder das dort Gebuchte, auf ganze Euro gerundet. Vorhandene Planwerte bleiben, und was sie schon abdecken (die Gruppe eines Kontos oder ein Konto der Gruppe in derselben Kostenstelle), kommt nicht dazu. Kostenstellen von Projekten werden ausgelassen, weil ein Projekt nur einmal stattfindet.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Body:** [`TakeOverIn`](modelle.md#takeoverin).
- **Antwort `200`:** [`TakenOverOut`](modelle.md#takenoverout).
- **Fehler:** `403` ohne `buchhaltung.einrichten`, `404` bei ausgeschaltetem Modul oder für ein Geschäftsjahr eines anderen Vereins, `409` für ein abgeschlossenes Jahr, ohne Vorjahr, wenn es dort nichts zu übernehmen gibt und bei mehr als 1000 Planwerten, `422` bei ungültigen Werten.

### PATCH /api/v1/g/{slug}/accounting/setup/budget-lines/{budget_line_id}

Ändert einen Planwert. Bei `ledger_account_id`, `ledger_group_id` und `cost_center_id` ist `null` ein Wert: Wer von einem Sachkonto zu einer Kontengruppe wechselt, schickt `ledger_account_id: null` mit.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Body:** [`BudgetLinePatch`](modelle.md#budgetlinepatch).
- **Antwort `200`:** [`BudgetLineOut`](modelle.md#budgetlineout).
- **Fehler:** `403` ohne `buchhaltung.einrichten`, `404` bei ausgeschaltetem Modul oder für einen Planwert eines anderen Vereins, `409` für ein abgeschlossenes Jahr und wenn es dafür schon einen Planwert gibt, `422` bei ungültigen Werten.

### DELETE /api/v1/g/{slug}/accounting/setup/budget-lines/{budget_line_id}

Löscht einen Planwert.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `buchhaltung.einrichten`, `404` bei ausgeschaltetem Modul oder für einen Planwert eines anderen Vereins, `409` für ein abgeschlossenes Jahr.

### GET /api/v1/g/{slug}/accounting/setup/donations

Liest, was auf den Zuwendungsbestätigungen über den Verein steht (#700) und was noch fehlt. Steuernummer und Finanzamt stehen in den allgemeinen Einstellungen.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`DonationSettingsOut`](modelle.md#donationsettingsout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul.

### PATCH /api/v1/g/{slug}/accounting/setup/donations

Ändert diese Angaben. Ausgestellte Bestätigungen bleiben, wie sie sind.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Body:** [`DonationSettingsPatch`](modelle.md#donationsettingspatch).
- **Antwort `200`:** [`DonationSettingsOut`](modelle.md#donationsettingsout).
- **Fehler:** `403` ohne `buchhaltung.einrichten` und für einen KI-Assistenten, der `machine_reported_on` oder `signer` ändert, `404` bei ausgeschaltetem Modul, `422` bei ungültigen Werten.

### GET /api/v1/g/{slug}/accounting/setup/donations/signature

Liefert das Bild der Unterschrift, nur für wen es ändern darf.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Antwort `200`:** das Bild als PNG.
- **Fehler:** `403` ohne `buchhaltung.einrichten` und immer für einen KI-Assistenten, `404` bei ausgeschaltetem Modul und ohne Bild.

### PUT /api/v1/g/{slug}/accounting/setup/donations/signature

Hinterlegt das Bild der Unterschrift und ersetzt ein vorhandenes. Gedruckt wird es erst, wenn das maschinelle Verfahren dem Finanzamt angezeigt ist, und nur auf Bestätigungen, die allein Geldspenden enthalten.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Body:** Formular (multipart) mit `file`, PNG oder JPEG bis 2 MB.
- **Antwort `200`:** [`DonationSettingsOut`](modelle.md#donationsettingsout).
- **Fehler:** `403` ohne `buchhaltung.einrichten` und immer für einen KI-Assistenten, `404` bei ausgeschaltetem Modul, `422`, wenn es kein lesbares Bild ist, `429` bei zu vielen Uploads.

### DELETE /api/v1/g/{slug}/accounting/setup/donations/signature

Löscht das Bild der Unterschrift. Neue Bestätigungen werden dann von Hand unterschrieben.

- **Rolle:** Mitglied mit `buchhaltung.einrichten`. **Modul:** `buchhaltung`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `buchhaltung.einrichten` und immer für einen KI-Assistenten, `404` bei ausgeschaltetem Modul.

### GET /api/v1/g/{slug}/accounting/setup/donations/sample

Liefert ein Muster mit den Angaben des Vereins und dem Aufdruck „MUSTER“. Die hinterlegte Unterschrift steht nur darauf, wenn `buchhaltung.einrichten` vorliegt.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `kind` ([`DonationReceiptKind`](modelle.md#donationreceiptkind), ohne Angabe `money`).
- **Antwort `200`:** die PDF zum Speichern.
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul, `409`, solange Angaben fehlen, `422` bei ungültigen Werten.

### POST /api/v1/g/{slug}/accounting/import/analyze

Prüft eine Arbeitsmappe mit den Büchern eines anderen Programms und meldet, was `apply` tun würde (#1377): Konten, Kostenstellen, Geschäftsjahre, Anfangsbestände und Buchungen. Es wird nichts geändert, die Datei wird nicht gespeichert. Blätter und Spalten beschreibt [Buchungen aus einem anderen Programm übernehmen](../buchhaltung-import.md).

- **Rolle:** Mitglied mit `buchhaltung.einrichten` und `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** `multipart/form-data`

| Feld | Pflicht | Bedeutung |
|---|---|---|
| `file` | ja | die Arbeitsmappe (`.xlsx`), höchstens 20.000 Zeilen |
| `options` | nein | JSON-Objekt mit den Entscheidungen, siehe unten |

Felder von `options` (alle optional, unbekannte ergeben `422`):

| Feld | Typ | Bedeutung |
|---|---|---|
| `program` | Text | Name des anderen Programms, höchstens 50 Zeichen. Jede Buchung nennt ihn als Grund, warum sie keinen Beleg hat |
| `targets` | Objekt[] | `{"kind": …, "source": …, "target": …}`: wofür ein Konto oder eine Kostenstelle der Mappe steht. `kind` und `source` wie in [`BooksChoiceOut`](modelle.md#bookschoiceout), `target` ist `new`, die Id aus `choices[].options` oder bei einer Kostenstelle `skip` |
| `archive` | Boolean? | ob neue Sachkonten und Kostenstellen danach archiviert werden. `null` (Standard) tut es, wenn der Verein schon einen Kontenplan hat |
| `accept_differences` | Boolean | ob auch übernommen wird, wenn Bestände nicht passen (`differences`). Standard `false` |
| `checked` | Text | `digest` des Berichts, den der Nutzer gesehen hat. `apply` antwortet mit `409`, wenn es etwas anderes schreiben würde |

- **Verhalten:**
  - Übernommen wird nur in Geschäftsjahre ohne Buchungen, die weder abgeschlossen noch festgeschrieben sind. Fehlende Jahre entstehen, auch die dazwischen.
  - Hat der Verein schon Geldkonten, ist jedes Geldkonto der Mappe ohne gleichen Namen offen (`target` leer), bis eine Entscheidung mitkommt. Zwei können nicht dasselbe sein. Sachkonten und Kostenstellen ohne gleichen Namen stehen auf `new`.
  - `differences` nennt jeden Anfangs- und Endbestand der Mappe, den die Buchungen nicht ergeben.
  - Alles, was sich nicht lesen oder buchen lässt, steht in `problems` und verhindert den Import.
- **Antwort `200`:** [`AccountingImportResult`](modelle.md#accountingimportresult) mit `outcome` = `null`.
- **Fehler:** `422` für eine nicht lesbare Datei, eine Mappe ohne Buchungen oder Geldkonten, ein Blatt ohne nötige Spalte, zu viele Zeilen und fehlerhafte `options`, `403` ohne eines der beiden Rechte, `404` bei ausgeschaltetem Modul oder für ein Nicht-Mitglied, `429` beim Limit „upload“.

### POST /api/v1/g/{slug}/accounting/import/apply

Prüft die Mappe wie `analyze` und schreibt alles in **einer Transaktion** oder nichts. Die Buchungen sind danach gebucht und bekommen Nummern in der Reihenfolge der Mappe, `document_number` ist die Belegnummer des anderen Programms. Ihr Verlauf enthält das Ereignis `taken_over`, das Protokoll je Buchung `booked` und einmal `books_imported`.

- **Rolle, Body, Verhalten:** wie bei `analyze`.
- **Antwort `200`:** [`AccountingImportResult`](modelle.md#accountingimportresult), `outcome` nennt, was geschrieben wurde. Alles andere beschreibt den Stand davor.
- **Fehler:** wie bei `analyze`, dazu `409` mit `version_conflict`, wenn sich die Bücher seit dem Bericht `checked` geändert haben, und `409` mit `conflict`, solange etwas offen ist (`ready` = `false`). Es wurde nichts geschrieben.

### GET /api/v1/g/{slug}/accounting/sync

Was sich in den Büchern seit dem letzten Abgleich geändert hat (#706), für die App des Kassiers: Geschäftsjahre mit Anfangsbeständen und Budget (#1064), Kontengruppen, Sachkonten, Geldkonten, Kostenstellen, Belege (nur die Angaben, die Datei kommt über `GET …/documents/{accounting_document_id}/file`), Buchungen mit ihren Zeilen, Vorschläge und die Auslagen des Vereins, dazu was gelöscht wurde. Bankdaten stehen nie in der Antwort, weder eine IBAN noch ihre letzten Stellen noch der Kontoinhaber. Bankumsätze, Spender, Spenden, Einstellungen und die Kassenprüfung bleiben online. Der Ablauf steht unter [Buchhaltung offline abgleichen](ablaeufe.md#buchhaltung-offline-abgleichen).

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Query:** `since` = Cursor aus der vorigen Antwort (weggelassen oder leer: vollständiger Abgleich), `limit` = Einträge je Seite, 1 bis 1000, Standard 200 (Objekte aller Arten und Löschungen zusammen).
- **Antwort `200`:** [`AccountingSyncOut`](modelle.md#accountingsyncout). Die Objekte kommen, wie sie gespeichert sind, und nennen einander mit ihrer Id. Summen, Bestände und Stände wie „storniert“ rechnet die App selbst, so veralten sie nicht zwischen zwei Abgleichen.
  - **Vollabgleich** (ohne `since`): Art für Art in der Reihenfolge der Felder, jede nach `id`, `full` ist auf allen Seiten wahr.
  - **Delta** (mit `since`): Einträge in der Reihenfolge ihrer Änderung, jeder mit seinem aktuellen Stand. Eine Buchung kommt auch wieder, wenn eine Zeile oder ein Beleg dazukommt oder wegfällt, ein Vorschlag auch mit seinen Zeilen, ein Geschäftsjahr auch, wenn sich ein Anfangsbestand oder das Budget ändert, und ein Beleg auch, wenn eine Buchung, ein Vorschlag, ein Kontoauszug oder eine Spende ihn neu nennt oder nicht mehr nennt (`waiting`, #1461).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul oder für wen nicht Mitglied der Gruppe ist, `410` mit Fehlercode `cursor_expired`, wenn der Cursor unlesbar ist, zu einem anderen Verein oder zum Abgleich der eigenen Auslagen gehört, älter als 90 Tage ist oder sich die Mitglieder der Gruppe oder die eigenen Rechte geändert haben, `422` für ein `limit` außerhalb des Bereichs.

### GET /api/v1/g/{slug}/accounting/overview

Liest die Startseite (#694, #705): Bestände der Geldkonten, Einnahmen und Ausgaben des laufenden Geschäftsjahrs, der Rest des Budgets (#701), der Abstand zur Besteuerungsgrenze (#703) und was zu tun ist. Jeder Punkt in `tasks` nennt die Seite, deren Liste genau diese Einträge zeigt. Was nicht vorkommt, fehlt. Ein Bestand ist der von heute, Buchungen mit späterem Datum stehen getrennt in `upcoming` (#1060).

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`AccountingOverviewOut`](modelle.md#accountingoverviewout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul.

### GET /api/v1/g/{slug}/accounting/search

Durchsucht Buchungen, Belege und Spenden aller Jahre auf einmal (#705), je Art die neuesten zuerst. Weitere Treffer liefert die Liste der Art mit demselben `q`.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `q` (Pflicht, Text mit 1 bis 100 Zeichen: Text, Name, Nummer einer Buchung, Rechnung oder Zuwendungsbestätigung oder ein Betrag; `~50` findet auch Beträge in der Nähe, fünf Prozent und mindestens einen Euro nach oben und unten), `limit` (Zahl 1 bis 50, Standard 10, Treffer je Art).
- **Antwort `200`:** [`AccountingSearchOut`](modelle.md#accountingsearchout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul, `422` bei ungültigen Werten.

### GET /api/v1/g/{slug}/accounting/reports/budget

Vergleicht Plan und Ist eines Geschäftsjahrs je Kostenstelle (#701). Der Plan gilt immer für das ganze Jahr, `starts_on` und `ends_on` grenzen nur das Ist ein. Entwürfe zählen nicht, durchlaufende Posten stehen für sich. Wer nur `buchhaltung.budget` hat, bekommt die Summen je Kostenstelle, `rows` ist dann leer und `detailed` ist `false`.

- **Rolle:** Mitglied mit `buchhaltung.lesen` oder `buchhaltung.budget`. **Modul:** `buchhaltung`.
- **Parameter:** `fiscal_year_id` (UUID, ohne Angabe das laufende Geschäftsjahr, sonst das neueste), `starts_on` und `ends_on` (Datum der Zahlung, innerhalb des Jahres, nur mit `buchhaltung.lesen`), `cost_center_id` (UUID oder `none` für Buchungen ohne Kostenstelle).
- **Antwort `200`:** [`BudgetReportOut`](modelle.md#budgetreportout).
- **Fehler:** `403` ohne `buchhaltung.lesen` und `buchhaltung.budget` und für einen Zeitraum ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul, für ein Geschäftsjahr oder eine Kostenstelle eines anderen Vereins, `409`, solange es kein Geschäftsjahr gibt, `422` für einen Zeitraum außerhalb des Jahres.

### GET /api/v1/g/{slug}/accounting/reports/budget/export

Liefert denselben Vergleich als Datei, mit `buchhaltung.budget` allein eine Zeile je Kostenstelle und Seite.

- **Rolle:** Mitglied mit `buchhaltung.lesen` oder `buchhaltung.budget`. **Modul:** `buchhaltung`.
- **Parameter:** `format` (`xlsx` oder `csv`, ohne Angabe `xlsx`), dazu wie oben `fiscal_year_id`, `starts_on`, `ends_on` und `cost_center_id`.
- **Antwort `200`:** die Datei zum Speichern.
- **Fehler:** `403` ohne `buchhaltung.lesen` und `buchhaltung.budget` und für einen Zeitraum ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul, für ein Geschäftsjahr oder eine Kostenstelle eines anderen Vereins, `409`, solange es kein Geschäftsjahr gibt, `422` für einen Zeitraum außerhalb des Jahres oder ein unbekanntes Format, `429` über dem Limit `export`.

### GET /api/v1/g/{slug}/accounting/reports/annual

Liest den Kassenbericht eines Geschäftsjahrs für die Mitgliederversammlung (#703): Bestände der Geldkonten am Anfang und Ende, Einnahmen und Ausgaben nach Kontengruppen mit dem Vorjahr daneben, dazu die Kostenstellen. Es zählen nur gebuchte Buchungen, brutto. Der Bericht geht immer auf: `opening` plus `result` plus `transit` ist `closing`.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `fiscal_year_id` (UUID, ohne Angabe das laufende Geschäftsjahr, sonst das neueste).
- **Antwort `200`:** [`AnnualReportOut`](modelle.md#annualreportout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul und für ein Geschäftsjahr eines anderen Vereins, `409`, solange es kein Geschäftsjahr gibt.

### GET /api/v1/g/{slug}/accounting/reports/annual/export

Liefert den Kassenbericht als Datei, das PDF im Druckdesign der Gruppe.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `fiscal_year_id` (UUID, ohne Angabe das laufende Geschäftsjahr, sonst das neueste), `format` (`pdf`, `csv` oder `xlsx`, ohne Angabe `pdf`), `cost_centers` (`true` für die Kostenstellen, sonst fehlen sie).
- **Antwort `200`:** die Datei zum Speichern.
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul und für ein Geschäftsjahr eines anderen Vereins, `409`, solange es kein Geschäftsjahr gibt, `422` für ein unbekanntes Format, `429` über dem Limit `export`.

### GET /api/v1/g/{slug}/accounting/reports/spheres

Liest Einnahmen und Ausgaben eines Geschäftsjahrs nach den vier steuerlichen Bereichen (EÜR, #703). Es zählt der Bereich der Buchungszeile, nicht der übliche ihres Sachkontos. Für einen gemeinnützigen Verein steht dabei, wie nah der wirtschaftliche Geschäftsbetrieb der Besteuerungsgrenze nach § 64 Abs. 3 AO ist (`commercial_limit`): ein Hinweis, keine steuerliche Beurteilung.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `fiscal_year_id` (UUID, ohne Angabe das laufende Geschäftsjahr, sonst das neueste).
- **Antwort `200`:** [`SphereReportOut`](modelle.md#spherereportout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul und für ein Geschäftsjahr eines anderen Vereins, `409`, solange es kein Geschäftsjahr gibt.

### GET /api/v1/g/{slug}/accounting/reports/spheres/export

Liefert die Aufstellung nach Bereichen als Datei.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `fiscal_year_id` (UUID, ohne Angabe das laufende Geschäftsjahr, sonst das neueste), `format` (`pdf`, `csv` oder `xlsx`, ohne Angabe `pdf`).
- **Antwort `200`:** die Datei zum Speichern.
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul und für ein Geschäftsjahr eines anderen Vereins, `409`, solange es kein Geschäftsjahr gibt, `422` für ein unbekanntes Format, `429` über dem Limit `export`.

### GET /api/v1/g/{slug}/accounting/entries

Listet die Buchungen (Journal), die neueste zuerst, mit den Summen über alle Treffer. Jeder Filter grenzt weiter ein.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `q` (Text, höchstens 100 Zeichen: Buchungstext, Zahlungspartner, eine Nummer wie `2027-0042` oder `42` oder ein Betrag, mit `~50` auch Beträge in der Nähe), `starts_on` und `ends_on` (Datum, Tag der Zahlung), `money_account_id` (auch als Ziel einer Umbuchung), `ledger_account_id`, `cost_center_id`, `sphere` ([`Sphere`](modelle.md#sphere)), `without_sphere` (Boolean, nur Zeilen ohne steuerlichen Bereich), `direction` ([`EntryDirection`](modelle.md#entrydirection)), `status` ([`EntryStatus`](modelle.md#entrystatus)), `without_document` (Boolean, nur ohne Beleg), `changeable` (Boolean, nur was sich noch ändern lässt, auch um einen Beleg ergänzen: weder festgeschrieben noch storniert noch selbst ein Storno), `tax_misfit` (Boolean, nur Buchungen, deren Steuerschlüssel nicht zum Umsatzsteuerstatus ihres Tages passt).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`AccountingEntriesOut`](modelle.md#accountingentriesout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul, `422` bei ungültigen Werten.

### POST /api/v1/g/{slug}/accounting/entries

Legt einen Entwurf an, mit `book: true` gleich eine gebuchte Buchung. Ein Entwurf darf unvollständig sein, etwa ohne Zeilen. Für `book` gelten zusätzlich die Regeln von [`POST …/book`](#post-apiv1gslugaccountingentriesaccounting_entry_idbook). Mit `bank_transaction_ids` entsteht die Buchung aus offenen Umsätzen der Bank und ist ihnen gleich zugeordnet, mit `proposal_id` aus einem Vorschlag eines anderen Moduls (#697). Der Beleg des Vorschlags kommt nur dazu, wenn er in `document_ids` steht. Schick mit `proposal_version` die Fassung mit, aus der die Werte stammen: Hat sich der Kauf seitdem geändert, entsteht die Buchung trotzdem, und der Vorschlag steht gleich auf `changed`. Über einen KI-Assistenten entsteht immer ein Entwurf (#707).

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`AccountingEntryIn`](modelle.md#accountingentryin).
- **Antwort `201`:** [`AccountingEntryOut`](modelle.md#accountingentryout).
- **Fehler:** `403` ohne `buchhaltung.buchen` und mit `book` über einen KI-Assistenten, `404` bei ausgeschaltetem Modul oder für einen Umsatz oder Vorschlag eines anderen Vereins, `409` mit `book`, wenn es für den Tag kein offenes Geschäftsjahr gibt, und wenn ein Umsatz schon zugeordnet oder der Vorschlag schon erledigt ist, `422`, wenn die Umsätze nicht den Betrag ergeben, Geldkonto, Sachkonto, Kostenstelle oder Beleg fehlen oder von einem anderen Verein sind, ein Steuerschlüssel nicht zum Sachkonto oder zum Umsatzsteuerstatus passt oder die Angaben zur Umbuchung nicht stimmen. Ist eines davon archiviert, ist es `409` mit `archived`. `errors` nennt das Feld, bei einer Zeile mit ihrer Stelle in der Liste (`lines.1.tax_key`). Ergeben alle Zeilen zusammen nicht den Betrag, ist es `lines`.

### GET /api/v1/g/{slug}/accounting/entries/{accounting_entry_id}

Liest eine Buchung mit Aufteilung und Belegen.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`AccountingEntryOut`](modelle.md#accountingentryout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul oder für eine Buchung eines anderen Vereins.

### PATCH /api/v1/g/{slug}/accounting/entries/{accounting_entry_id}

Ändert einen Entwurf oder eine gebuchte Buchung, solange sie nicht festgeschrieben ist. Eine gebuchte muss danach weiter vollständig sein, Nummer und Geschäftsjahr bleiben. Jede Änderung steht im Verlauf.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`AccountingEntryPatch`](modelle.md#accountingentrypatch).
- **Antwort `200`:** [`AccountingEntryOut`](modelle.md#accountingentryout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine Buchung eines anderen Vereins, `409` für eine andere `version`, eine festgeschriebene oder stornierte Buchung, eine Stornobuchung, einen festgeschriebenen Tag, ein abgeschlossenes Geschäftsjahr, ein Datum in einem anderen Geschäftsjahr oder einen anderen Betrag, eine andere Richtung oder ein anderes Geldkonto, solange die Buchung einem Umsatz der Bank zugeordnet ist, `422`, wenn Geldkonto, Sachkonto, Kostenstelle oder Beleg fehlen oder von einem anderen Verein sind, ein Steuerschlüssel nicht zum Sachkonto oder zum Umsatzsteuerstatus passt oder die Angaben zur Umbuchung nicht stimmen. Ist eines davon archiviert, ist es `409` mit `archived`.

### DELETE /api/v1/g/{slug}/accounting/entries/{accounting_entry_id}

Löscht einen Entwurf, seine Belege bleiben im Eingang, seine Umsätze der Bank sind wieder offen. Eine gebuchte Buchung wird nie gelöscht.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Parameter:** `version` (Zahl, optional: Version, die der Client gesehen hat).
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine Buchung eines anderen Vereins, `409` für eine gebuchte Buchung, eine andere `version` und solange eine Spende zu ihr gehört.

### POST /api/v1/g/{slug}/accounting/entries/{accounting_entry_id}/book

Bucht einen Entwurf: prüft ihn vollständig und gibt ihm die nächste Nummer seines Geschäftsjahrs, lückenlos. Ohne Beleg ist eine Begründung Pflicht, auch bei einer Umbuchung.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`BookIn`](modelle.md#bookin).
- **Antwort `200`:** [`AccountingEntryOut`](modelle.md#accountingentryout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine Buchung eines anderen Vereins, `409` für eine schon gebuchte Buchung, eine andere `version` oder wenn es für den Tag kein offenes Geschäftsjahr gibt, `422` ohne Zeilen, bei einer Aufteilung, die nicht den Betrag ergibt, ohne Bereich in einer Zeile (außer bei Sachkonten der Art `transit` und `tax`) oder ohne Beleg und Begründung. `errors` nennt nur `no_document_reason`. Was an der gespeicherten Buchung nicht stimmt, sagt `message`.

### POST /api/v1/g/{slug}/accounting/entries/{accounting_entry_id}/reverse

Storniert eine gebuchte Buchung, auch eine festgeschriebene (#695): Eine neue Buchung mit umgekehrten Beträgen, denselben Zeilen und denselben Belegen hebt sie auf, der Buchungstext nennt Nummer und Grund. Die stornierte Buchung ändert sich danach nicht mehr, ihre Umsätze der Bank sind wieder offen für die richtige Buchung. Zurücknehmen lässt sich ein Storno nicht, die richtige Buchung wird neu erfasst. Vorschläge anderer Module, aus denen die Buchung entstand, sind danach wieder offen (#697): Die richtige Buchung nennt einen davon mit aktueller `proposal_version`, weitere verknüpft `POST …/accounting/proposals/{accounting_proposal_id}/link`.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`ReverseIn`](modelle.md#reversein).
- **Antwort `201`:** [`AccountingEntryOut`](modelle.md#accountingentryout), die Stornobuchung.
- **Fehler:** `403` ohne `buchhaltung.buchen` und für einen KI-Assistenten (#707), `404` bei ausgeschaltetem Modul oder für eine Buchung eines anderen Vereins, `409` für einen Entwurf, ein Storno, eine schon stornierte Buchung, eine andere `version`, einen festgeschriebenen Tag oder einen Tag ohne offenes Geschäftsjahr, `422` ohne Grund oder für einen Tag vor der Buchung.

### GET /api/v1/g/{slug}/accounting/entries/{accounting_entry_id}/events

Liefert den Verlauf einer Buchung (Protokollart `buchhaltung.entry`), neueste Einträge zuerst, mit altem und neuem Wert je Änderung.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `event` (Text, höchstens 32 Zeichen, nur dieses Ereignis).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`EventPageOut`](modelle.md#eventpageout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul oder für eine Buchung eines anderen Vereins, `422` für ein ungültiges `page`.

### POST /api/v1/g/{slug}/accounting/entries/{accounting_entry_id}/events

Fügt dem Verlauf einer Buchung eine Korrektur hinzu (`event` = `correction`). Frühere Einträge und die Buchung selbst bleiben unverändert.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput).
- **Antwort `201`:** [`EventOut`](modelle.md#eventout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine Buchung eines anderen Vereins, `422` bei leerer Notiz oder mehr als 2000 Zeichen.

### GET /api/v1/g/{slug}/accounting/money-accounts/{money_account_id}/ledger

Liest das Kontoblatt eines Geldkontos: was in einem Geschäftsjahr darauf gebucht ist, die älteste Buchung zuerst, mit dem Bestand danach. 200 Buchungen je Seite.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `fiscal_year_id` (UUID, ohne Angabe das Jahr von heute, sonst das neueste).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`MoneyLedgerOut`](modelle.md#moneyledgerout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul, für ein Geldkonto oder Geschäftsjahr eines anderen Vereins und solange es kein Geschäftsjahr gibt.

### GET /api/v1/g/{slug}/accounting/documents

Listet die Belege, den neuesten zuerst. `unlinked=true` zeigt den Eingang: hochgeladen, aber noch zu keiner Buchung. Eingelesene Kontoauszüge (#696) stehen nicht im Eingang.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `q` (Text, höchstens 100 Zeichen: Dateiname, Aussteller oder Betrag, mit `~50` auch Beträge in der Nähe), `kind` ([`AccountingDocumentKind`](modelle.md#accountingdocumentkind)), `unlinked` (Boolean, nur ohne Buchung), `damaged` (Boolean, nur Belege, deren Datei bei einer Prüfung fehlte oder verändert war).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`AccountingDocumentsOut`](modelle.md#accountingdocumentsout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul, `422` bei ungültigen Werten.

### POST /api/v1/g/{slug}/accounting/documents

Lädt einen Beleg hoch. Er wartet im Eingang, bis eine Buchung ihn in `document_ids` nennt. Die Datei liegt im Dateispeicher und zählt zum Speicher des Kontos.

**Brechende Änderung (#1285):** `duplicate_of` heißt `duplicate_of_id`.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** `multipart/form-data` mit `file` (Datei, Pflicht: PDF, JPEG oder PNG, höchstens 10 MB; der Server prüft den Inhalt, nicht den Namen) und optional `kind` ([`AccountingDocumentKind`](modelle.md#accountingdocumentkind), Standard `invoice`), `document_date` (Datum), `amount` (Dezimalzahl größer als 0) und `issuer` (Text, höchstens 200 Zeichen).
- **Antwort `201`:** [`UploadedDocumentOut`](modelle.md#uploadeddocumentout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul, `409` mit Fehlercode `quota_exceeded`, wenn der Speicher des Kontos voll ist, `422` für eine leere oder zu große Datei oder einen anderen Dateityp, `429` bei zu vielen Uploads.

### GET /api/v1/g/{slug}/accounting/documents/{accounting_document_id}

Liest einen Beleg mit den Buchungen, zu denen er gehört.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`AccountingDocumentOut`](modelle.md#accountingdocumentout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul oder für einen Beleg eines anderen Vereins.

### PATCH /api/v1/g/{slug}/accounting/documents/{accounting_document_id}

Ändert die Angaben zu einem Beleg. Die Datei selbst lässt sich nie ersetzen.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`AccountingDocumentPatch`](modelle.md#accountingdocumentpatch).
- **Antwort `200`:** [`AccountingDocumentOut`](modelle.md#accountingdocumentout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für einen Beleg eines anderen Vereins, `409`, wenn eine Buchung mit dem Beleg festgeschrieben ist, `422` bei ungültigen Werten.

### DELETE /api/v1/g/{slug}/accounting/documents/{accounting_document_id}

Löscht einen Beleg samt Datei. Ein Entwurf verliert dabei nur die Verknüpfung.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für einen Beleg eines anderen Vereins, `409`, wenn er zu einer gebuchten Buchung gehört oder ein eingelesener Kontoauszug ist (dann `DELETE …/bank-imports/{bank_import_id}`).

### GET /api/v1/g/{slug}/accounting/documents/{accounting_document_id}/file

Liefert die Datei eines Belegs, mit `Range` als `206` in Teilen.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `download` (Boolean, Standard `false`): `true` liefert die Datei zum Speichern statt zur Anzeige; ein Kontoauszug kommt immer zum Speichern.
- **Antwort `200`:** die Datei als `application/pdf`, `image/jpeg` oder `image/png`, ein Kontoauszug als `application/xml`, `application/zip` oder `text/csv`.
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul, für einen Beleg eines anderen Vereins oder wenn die Datei fehlt.

### GET /api/v1/g/{slug}/accounting/documents/{accounting_document_id}/events

Liefert den Verlauf eines Belegs (Protokollart `buchhaltung.document`), neueste Einträge zuerst.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `event` (Text, höchstens 32 Zeichen, nur dieses Ereignis).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`EventPageOut`](modelle.md#eventpageout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul oder für einen Beleg eines anderen Vereins, `422` für ein ungültiges `page`.

### POST /api/v1/g/{slug}/accounting/documents/{accounting_document_id}/events

Fügt dem Verlauf eines Belegs eine Korrektur hinzu (`event` = `correction`). Frühere Einträge bleiben unverändert.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput).
- **Antwort `201`:** [`EventOut`](modelle.md#eventout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für einen Beleg eines anderen Vereins, `422` bei leerer Notiz oder mehr als 2000 Zeichen.

### GET /api/v1/g/{slug}/accounting/bank

Vergleicht jedes Geldkonto außer den Barkassen mit seinen Kontoauszügen (#696): offene Umsätze, Saldo der Bank, Bestand in den Büchern am selben Tag und was die Differenz erklärt.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** Liste von [`BankMoneyOut`](modelle.md#bankmoneyout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul.

### GET /api/v1/g/{slug}/accounting/bank-transactions

Listet die Umsätze der eingelesenen Kontoauszüge, den neuesten zuerst. Ein offener Umsatz bringt bis zu fünf Vorschläge mit: Buchungen und Vorschläge anderer Module über genau seinen Betrag, bewertet nach Tag, Name und Rechnungsnummer. Zugeordnet wird nie von selbst.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `q` (Text, höchstens 100 Zeichen: Name, Verwendungszweck, Referenz oder ein Betrag, mit `~50` auch Beträge in der Nähe), `money_account_id`, `status` ([`BankTransactionStatus`](modelle.md#banktransactionstatus)), `starts_on` und `ends_on` (Datum, Buchungstag), `import_id` (nur die eines Kontoauszugs).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`BankTransactionsOut`](modelle.md#banktransactionsout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul, `422` bei ungültigen Werten.

### GET /api/v1/g/{slug}/accounting/bank-transactions/{bank_transaction_id}

Liest einen Umsatz mit seinen Buchungen oder, solange er offen ist, mit Vorschlägen und der passenden Bankregel. Eine Buchung daraus legt [`POST …/accounting/entries`](#post-apiv1gslugaccountingentries) mit `bank_transaction_ids` an.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`BankTransactionDetailOut`](modelle.md#banktransactiondetailout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul oder für einen Umsatz eines anderen Vereins.

### GET /api/v1/g/{slug}/accounting/bank-transactions/{bank_transaction_id}/candidates

Listet, was sich einem offenen Umsatz von Hand zuordnen lässt, unabhängig vom Betrag: höchstens 100 Buchungen auf seinem Geldkonto ohne Umsatz und 100 weitere offene Umsätze, jeweils bis 60 Tage davor und danach. Für einen zugeordneten Umsatz sind beide Listen leer.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`BankCandidatesOut`](modelle.md#bankcandidatesout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul oder für einen Umsatz eines anderen Vereins.

### POST /api/v1/g/{slug}/accounting/bank-transactions/{bank_transaction_id}/match

Ordnet einen Umsatz einer oder mehreren Buchungen zu, mit `transaction_ids` auch mehrere Umsätze zusammen (Sammellastschrift, Raten). Beide Seiten müssen denselben Betrag ergeben. Entwürfe sind erlaubt. Betrag, Richtung und Geldkonto der Buchungen lassen sich danach erst wieder ändern, wenn die Zuordnung gelöst ist.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`BankMatchIn`](modelle.md#bankmatchin).
- **Antwort `200`:** [`BankTransactionDetailOut`](modelle.md#banktransactiondetailout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für einen Umsatz eines anderen Vereins, `409`, wenn einer der Umsätze schon zugeordnet ist, `422`, wenn die Beträge nicht gleich sind, die Umsätze zu verschiedenen Geldkonten gehören oder eine Buchung nicht passt (fremd, anderes Geldkonto, storniert, schon mit Umsatz). `errors` nennt `entry_ids` oder `transaction_ids`, bei ungleichen Beträgen `entry_ids`.

### DELETE /api/v1/g/{slug}/accounting/bank-transactions/{bank_transaction_id}/match

Löst eine Zuordnung als Ganzes, auch für die anderen Umsätze darin. Die Buchungen bleiben, wie sie sind.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`BankTransactionDetailOut`](modelle.md#banktransactiondetailout), wieder offen.
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für einen Umsatz eines anderen Vereins, `409` für einen offenen Umsatz.

### POST /api/v1/g/{slug}/accounting/bank-transactions/{bank_transaction_id}/donation

Bucht einen offenen Geldeingang als Spende: Buchung, Zuordnung und Spende in einem Schritt (#700). Über einen KI-Assistenten bleibt die Buchung ein Entwurf (#707), die Spende ist dann `unbooked`, bis jemand ihn bucht.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`DonatedTransactionIn`](modelle.md#donatedtransactionin).
- **Antwort `201`:** [`DonationOut`](modelle.md#donationout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für einen Umsatz eines anderen Vereins, `409`, wenn der Umsatz kein offener Geldeingang mehr ist, `422` ohne passendes Konto oder Geschäftsjahr.

### GET /api/v1/g/{slug}/accounting/bank-imports

Listet die eingelesenen Kontoauszüge, den neuesten zuerst.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `money_account_id`.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`BankImportsOut`](modelle.md#bankimportsout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul, `422` bei ungültigen Werten.

### POST /api/v1/g/{slug}/accounting/bank-imports

Liest einen Kontoauszug ein. Umsätze, die ein früherer Auszug schon gebracht hat, werden erkannt und ausgelassen, auch wenn dieselben Tage einmal als CAMT und einmal als CSV kommen. Die Datei bleibt als Beleg der Art `bank_statement`. Gebucht wird dabei nichts.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** `multipart/form-data` mit `file` (Datei, Pflicht: CAMT.053 als XML oder ZIP mit XML-Dateien oder CSV, höchstens 10 MB und 5000 Umsätze) und `money_account_id` (UUID, Pflicht: Geldkonto, keine Barkasse).
- **Antwort `201`:** [`BankImportOut`](modelle.md#bankimportout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für ein Geldkonto eines anderen Vereins, `409` für eine Datei, die schon eingelesen ist, und mit Fehlercode `quota_exceeded`, wenn der Speicher des Kontos voll ist, `422` für eine Datei, die kein Kontoauszug ist, zu einer anderen IBAN gehört oder unbekannte Spalten hat (dann `PUT …/csv-mapping`), für eine Barkasse, `409` mit `archived` für ein archiviertes Geldkonto, `429` bei zu vielen Uploads.

### GET /api/v1/g/{slug}/accounting/bank-imports/{bank_import_id}

Liest einen Kontoauszug. Seine Datei liefert `GET …/accounting/documents/{accounting_document_id}/file` mit seiner `document_id`.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`BankImportOut`](modelle.md#bankimportout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul oder für einen Kontoauszug eines anderen Vereins.

### DELETE /api/v1/g/{slug}/accounting/bank-imports/{bank_import_id}

Löscht einen Kontoauszug mit seinen Umsätzen und seiner Datei, solange keiner davon zugeordnet ist.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für einen Kontoauszug eines anderen Vereins, `409`, wenn ein Umsatz daraus zugeordnet ist oder ein später eingelesener Auszug sich mit ihm überschneidet.

### GET /api/v1/g/{slug}/accounting/proposals

Listet, was andere Module zu buchen vorschlagen (#697): Käufe von Noten und Inventar, fertige Reparaturen, abgeschlossene Kassen von Veranstaltungen (#698) aller Gruppen des Vereins und freigegebene Auslagen (#699). Geänderte stehen oben, danach die neuesten Käufe. Gebucht wird nie von selbst: Eine Buchung daraus legt [`POST …/accounting/entries`](#post-apiv1gslugaccountingentries) mit `proposal_id` und `proposal_version` an.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `status` ([`ProposalTab`](modelle.md#proposaltab), ohne Angabe alle).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`ProposalsOut`](modelle.md#proposalsout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul, `422` bei ungültigen Werten.

### POST /api/v1/g/{slug}/accounting/proposals/catch-up

Schlägt die Käufe, Reparaturen und Kassenabrechnungen eines Zeitraums vor, zu denen es noch keinen Vorschlag gibt, etwa die von vor der Einführung der Buchhaltung. Es zählt der Tag des Kaufs. Käufe außerhalb der offenen Geschäftsjahre bleiben aus. Vorhandene Vorschläge des Zeitraums werden mit ihrem Kauf abgeglichen, falls das beim Speichern nicht ging: `updated` und `removed` nennen, was sich dabei ändert. Ein Aufruf legt höchstens 500 Vorschläge an, die ältesten zuerst: Ist `left` größer als 0, denselben Body noch einmal schicken.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`CatchUpIn`](modelle.md#catchupin).
- **Antwort `200`:** [`CatchUpOut`](modelle.md#catchupout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul, `422`, wenn das Ende vor dem Anfang liegt.

### GET /api/v1/g/{slug}/accounting/proposals/{accounting_proposal_id}

Liest einen Vorschlag mit Beleg, Aufteilung und, solange er offen ist, den Umsätzen der Bank, die seinen Betrag haben.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`ProposalOut`](modelle.md#proposalout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul oder für einen Vorschlag eines anderen Vereins.

### GET /api/v1/g/{slug}/accounting/proposals/{accounting_proposal_id}/candidates

Listet die Buchungen, zu denen ein offener Vorschlag schon gehören kann: höchstens 100 von 30 Tagen vor bis 90 Tage nach dem Kauf, die über denselben Betrag zuerst. Ist er erledigt, ist die Liste leer.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** Liste von [`ProposalEntryOut`](modelle.md#proposalentryout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul oder für einen Vorschlag eines anderen Vereins.

### POST /api/v1/g/{slug}/accounting/proposals/{accounting_proposal_id}/reject

Lehnt einen offenen Vorschlag ab. Er bleibt abgelehnt, auch wenn sich der Kauf danach ändert.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`ProposalRejectIn`](modelle.md#proposalrejectin).
- **Antwort `200`:** [`ProposalOut`](modelle.md#proposalout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für einen Vorschlag eines anderen Vereins, `409`, wenn der Vorschlag nicht mehr offen ist oder sich seit `version` geändert hat, `422` ohne Grund oder mit mehr als 200 Zeichen.

### POST /api/v1/g/{slug}/accounting/proposals/{accounting_proposal_id}/reopen

Nimmt eine Ablehnung zurück. Der Vorschlag ist wieder offen und hat den heutigen Stand des Kaufs.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`ProposalOut`](modelle.md#proposalout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für einen Vorschlag eines anderen Vereins, `409`, wenn er nicht abgelehnt ist.

### POST /api/v1/g/{slug}/accounting/proposals/{accounting_proposal_id}/confirm

Bestätigt, dass jemand die Änderung nach dem Buchen gesehen hat. Die Buchung bleibt, wie sie ist, der Vorschlag ist wieder `accepted`. Mit `attach_document` kommt der neue Beleg des Kaufs an die Buchung.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`ProposalConfirmIn`](modelle.md#proposalconfirmin).
- **Antwort `200`:** [`ProposalOut`](modelle.md#proposalout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für einen Vorschlag eines anderen Vereins, `409`, wenn er nicht `changed` ist oder sich seit `version` geändert hat, und mit `attach_document`, wenn die Buchung keinen Beleg mehr annimmt.

### POST /api/v1/g/{slug}/accounting/proposals/{accounting_proposal_id}/link

Verknüpft einen offenen Vorschlag mit einer vorhandenen Buchung, etwa wenn eine Rechnung mehrere Käufe enthält. Die Beträge dürfen sich unterscheiden. Nur bei einer Auslage muss die Buchung reichen, zusammen mit den anderen Auslagen, die sie schon bezahlt. Der Beleg des Kaufs kommt dazu, solange die Buchung noch einen annimmt.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`ProposalLinkIn`](modelle.md#proposallinkin).
- **Antwort `200`:** [`ProposalOut`](modelle.md#proposalout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für einen Vorschlag eines anderen Vereins, `409`, wenn der Vorschlag nicht mehr offen ist oder sich seit `version` geändert hat, `422`, wenn es die Buchung im Verein nicht gibt, sie storniert ist oder das Geld in die andere Richtung geht oder für die Auslage nicht reicht.

### GET /api/v1/g/{slug}/accounting/my-expenses

Listet die eigenen Auslagen (#699), die neueste zuerst. Das Recht hat jedes Mitglied, das Leserecht der Buchhaltung ist nicht nötig. Eine Auslage durchläuft die Stände aus [`ExpenseStatus`](modelle.md#expensestatus).

- **Rolle:** Mitglied mit `buchhaltung.auslagen` (in jeder Standardrolle). **Modul:** `buchhaltung`.
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`MyExpensesOut`](modelle.md#myexpensesout).
- **Fehler:** `403` ohne `buchhaltung.auslagen`, `404` bei ausgeschaltetem Modul oder für wen nicht Mitglied der Gruppe ist, `422` bei ungültigen Werten.

### POST /api/v1/g/{slug}/accounting/my-expenses

Reicht eine Auslage mit ihrem Beleg ein. Sie bekommt eine fortlaufende Nummer (`AL-00017`), die auch nach dem Löschen nie wieder vergeben wird, und wartet auf den Kassier, der einmal am Tag eine E-Mail bekommt. Der Beleg zählt zum Speicher des Kontos.

- **Rolle:** Mitglied mit `buchhaltung.auslagen` (in jeder Standardrolle). **Modul:** `buchhaltung`.
- **Body:** `multipart/form-data` mit `file` (Datei, Pflicht: PDF, JPEG oder PNG, höchstens 10 MB), `amount` (Dezimalzahl größer als 0, Pflicht), `spent_on` (Datum des Belegs, höchstens heute, Pflicht), `purpose` (Text, 1 bis 200 Zeichen, Pflicht), `cost_center_id` (UUID), `iban` (Text, leer nimmt die gemerkte), `account_holder` (Text, höchstens 70 Zeichen, leer nimmt den Namen des Mitglieds), `donate` (Boolean, das Mitglied verzichtet auf das Geld), `remember` (Boolean, IBAN und Kontoinhaber für das nächste Mal merken) und `client_id` (UUID, von der App vergeben, damit ein wiederholtes Senden nichts doppelt anlegt).
- **Antwort `201`:** [`MyExpenseOut`](modelle.md#myexpenseout). `200` mit der vorhandenen Auslage, wenn das Mitglied schon eine mit dieser `client_id` eingereicht hat; dann ändert sich nichts, auch wenn andere Werte mitkommen.
- **Fehler:** `403` ohne `buchhaltung.auslagen`, `404` bei ausgeschaltetem Modul oder für wen nicht Mitglied der Gruppe ist, `409` mit Fehlercode `quota_exceeded`, wenn der Speicher des Kontos voll ist, mit `client_id_taken`, wenn die `client_id` zur Auslage von jemand anderem gehört, und für eine IBAN ohne `DATA_ENCRYPTION_KEY`, `422` für ungültige Werte, eine leere oder zu große Datei oder einen anderen Dateityp, `429` bei zu vielen Uploads.

### GET /api/v1/g/{slug}/accounting/my-expenses/sync

Was sich an den eigenen Auslagen seit dem letzten Abgleich geändert hat (#706), damit die App sie mit ihrem Stand offline zeigt. Von den Auslagen anderer erfährt sie nichts, auch nicht für wen die ganze Buchhaltung lesen darf. Bankdaten fehlen, die liefert nur `GET …/my-expenses/{accounting_expense_claim_id}`. Der Ablauf steht unter [Auslage einreichen, auch ohne Netz](ablaeufe.md#auslage-einreichen-auch-ohne-netz).

- **Rolle:** Mitglied mit `buchhaltung.auslagen` (in jeder Standardrolle). **Modul:** `buchhaltung`.
- **Query:** `since` und `limit` wie bei [`GET …/accounting/sync`](#get-apiv1gslugaccountingsync). Der Cursor gilt nur für diese Route.
- **Antwort `200`:** [`MyExpensesSyncOut`](modelle.md#myexpensessyncout).
- **Fehler:** `403` ohne `buchhaltung.auslagen`, `404` bei ausgeschaltetem Modul oder für wen nicht Mitglied der Gruppe ist, `410` mit Fehlercode `cursor_expired` wie dort, `422` für ein `limit` außerhalb des Bereichs.

### GET /api/v1/g/{slug}/accounting/my-expenses/cost-centers

Listet, wofür eine Auslage sein kann: Gruppen und Projekte mit Kostenstelle. Projekte, die das Mitglied nicht sieht, und freie Kostenstellen fehlen.

- **Rolle:** Mitglied mit `buchhaltung.auslagen` (in jeder Standardrolle). **Modul:** `buchhaltung`.
- **Antwort `200`:** [`ExpenseCentersOut`](modelle.md#expensecentersout).
- **Fehler:** `403` ohne `buchhaltung.auslagen`, `404` bei ausgeschaltetem Modul oder für wen nicht Mitglied der Gruppe ist.

### GET /api/v1/g/{slug}/accounting/my-expenses/payout-details

Liest die Bankverbindung, die der Server für die nächste Auslage gemerkt hat, die IBAN verkürzt.

- **Rolle:** Mitglied mit `buchhaltung.auslagen` (in jeder Standardrolle). **Modul:** `buchhaltung`.
- **Antwort `200`:** [`PayoutDetailsOut`](modelle.md#payoutdetailsout).
- **Fehler:** `403` ohne `buchhaltung.auslagen`, `404` bei ausgeschaltetem Modul oder für wen nicht Mitglied der Gruppe ist.

### DELETE /api/v1/g/{slug}/accounting/my-expenses/payout-details

Vergisst die gemerkte Bankverbindung. Eingereichte Auslagen behalten ihre.

- **Rolle:** Mitglied mit `buchhaltung.auslagen` (in jeder Standardrolle). **Modul:** `buchhaltung`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `buchhaltung.auslagen`, `404` bei ausgeschaltetem Modul oder für wen nicht Mitglied der Gruppe ist.

### GET /api/v1/g/{slug}/accounting/my-expenses/drafts

Listet die eigenen Entwürfe von Auslagen (#707), den zuletzt geänderten zuerst. Ein Entwurf darf unvollständig sein, auch ohne Beleg. Nur das Mitglied sieht ihn, weder der Kassier noch der Abgleich noch ein Export kennt ihn.

- **Rolle:** Mitglied mit `buchhaltung.auslagen` (in jeder Standardrolle). **Modul:** `buchhaltung`.
- **Antwort `200`:** [`MyExpenseDraftsOut`](modelle.md#myexpensedraftsout), höchstens 50 Einträge.
- **Fehler:** `403` ohne `buchhaltung.auslagen`, `404` bei ausgeschaltetem Modul oder für wen nicht Mitglied der Gruppe ist.

### POST /api/v1/g/{slug}/accounting/my-expenses/drafts

Legt einen Entwurf an. Der Beleg kommt danach mit `PUT …/file`. Eine Bankverbindung gehört erst zum Einreichen.

- **Rolle:** Mitglied mit `buchhaltung.auslagen` (in jeder Standardrolle). **Modul:** `buchhaltung`.
- **Body:** [`ExpenseDraftIn`](modelle.md#expensedraftin).
- **Antwort `201`:** [`MyExpenseDraftOut`](modelle.md#myexpensedraftout).
- **Fehler:** `403` ohne `buchhaltung.auslagen`, `404` bei ausgeschaltetem Modul oder für wen nicht Mitglied der Gruppe ist, `409` bei schon 50 Entwürfen, `422` bei ungültigen Werten oder einem Tag in der Zukunft.

### GET /api/v1/g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}

Liest einen eigenen Entwurf.

- **Rolle:** Mitglied mit `buchhaltung.auslagen` (in jeder Standardrolle). **Modul:** `buchhaltung`.
- **Antwort `200`:** [`MyExpenseDraftOut`](modelle.md#myexpensedraftout).
- **Fehler:** `403` ohne `buchhaltung.auslagen`, `404` bei ausgeschaltetem Modul, für wen nicht Mitglied der Gruppe ist oder für einen Entwurf von jemand anderem.

### PATCH /api/v1/g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}

Ändert einen Entwurf. Ausgelassene Felder bleiben.

- **Rolle:** Mitglied mit `buchhaltung.auslagen` (in jeder Standardrolle). **Modul:** `buchhaltung`.
- **Body:** [`ExpenseDraftPatch`](modelle.md#expensedraftpatch).
- **Antwort `200`:** [`MyExpenseDraftOut`](modelle.md#myexpensedraftout).
- **Fehler:** `403` ohne `buchhaltung.auslagen`, `404` bei ausgeschaltetem Modul, für wen nicht Mitglied der Gruppe ist oder für einen Entwurf von jemand anderem, `409`, wenn sich der Entwurf seit `version` geändert hat, `422` bei ungültigen Werten.

### DELETE /api/v1/g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}

Löscht einen Entwurf mit seinem Beleg.

- **Rolle:** Mitglied mit `buchhaltung.auslagen` (in jeder Standardrolle). **Modul:** `buchhaltung`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `buchhaltung.auslagen`, `404` bei ausgeschaltetem Modul, für wen nicht Mitglied der Gruppe ist oder für einen Entwurf von jemand anderem.

### GET /api/v1/g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}/file

Liefert den Beleg eines Entwurfs, mit `Range` als `206` in Teilen.

- **Rolle:** Mitglied mit `buchhaltung.auslagen` (in jeder Standardrolle). **Modul:** `buchhaltung`.
- **Parameter:** `download` (Boolean, Standard `false`): `true` liefert die Datei zum Speichern statt zur Anzeige.
- **Antwort `200`:** die Datei als `application/pdf`, `image/jpeg` oder `image/png`.
- **Fehler:** `403` ohne `buchhaltung.auslagen`, `404` bei ausgeschaltetem Modul, für wen nicht Mitglied der Gruppe ist oder für einen Entwurf von jemand anderem oder ohne Beleg.

### PUT /api/v1/g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}/file

Fügt den Beleg hinzu oder ersetzt ihn.

- **Rolle:** Mitglied mit `buchhaltung.auslagen` (in jeder Standardrolle). **Modul:** `buchhaltung`.
- **Body:** `multipart/form-data` mit `file` (Datei, Pflicht: PDF, JPEG oder PNG, höchstens 10 MB) und `version` (Zahl, Stand, den der Client gesehen hat).
- **Antwort `200`:** [`MyExpenseDraftOut`](modelle.md#myexpensedraftout).
- **Fehler:** `403` ohne `buchhaltung.auslagen`, `404` bei ausgeschaltetem Modul, für wen nicht Mitglied der Gruppe ist oder für einen Entwurf von jemand anderem, `409` mit Fehlercode `quota_exceeded`, wenn der Speicher des Kontos voll ist, oder wenn sich der Entwurf seit `version` geändert hat, `422` für eine leere oder zu große Datei oder einen anderen Dateityp, `429` bei zu vielen Uploads.

### POST /api/v1/g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}/submit

Reicht einen Entwurf ein: Er wird eine Auslage mit demselben Beleg und verschwindet aus den Entwürfen. Ohne Beleg geht das nicht. Die Id des Entwurfs steht danach in `client_id` der Auslage, deshalb liefert ein zweiter Aufruf dieselbe Auslage.

- **Rolle:** Mitglied mit `buchhaltung.auslagen` (in jeder Standardrolle). **Modul:** `buchhaltung`.
- **Body:** [`ExpenseDraftSubmitIn`](modelle.md#expensedraftsubmitin). Ohne `iban` gilt die gemerkte Bankverbindung.
- **Antwort `201`:** [`MyExpenseOut`](modelle.md#myexpenseout), `200` mit derselben Auslage, wenn der Entwurf schon eingereicht ist.
- **Fehler:** `403` ohne `buchhaltung.auslagen`, `404` bei ausgeschaltetem Modul, für wen nicht Mitglied der Gruppe ist oder für einen Entwurf von jemand anderem, `409`, wenn sich der Entwurf seit `version` geändert hat oder für eine IBAN ohne `DATA_ENCRYPTION_KEY`, `422`, wenn Beleg, Betrag, Tag oder Zweck fehlen oder die IBAN ungültig ist. Bankdaten von einem KI-Assistenten lehnt der Server mit `403` ab.

### GET /api/v1/g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}

Liest eine eigene Auslage.

- **Rolle:** Mitglied mit `buchhaltung.auslagen` (in jeder Standardrolle). **Modul:** `buchhaltung`.
- **Antwort `200`:** [`MyExpenseOut`](modelle.md#myexpenseout).
- **Fehler:** `403` ohne `buchhaltung.auslagen`, `404` bei ausgeschaltetem Modul, für wen nicht Mitglied der Gruppe ist oder für eine Auslage von jemand anderem.

### PATCH /api/v1/g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}

Ändert eine Auslage, solange niemand sie freigegeben hat. Steht sie auf `question`, gehört `answer` dazu, danach ist sie wieder `submitted`.

- **Rolle:** Mitglied mit `buchhaltung.auslagen` (in jeder Standardrolle). **Modul:** `buchhaltung`.
- **Body:** [`MyExpensePatch`](modelle.md#myexpensepatch).
- **Antwort `200`:** [`MyExpenseOut`](modelle.md#myexpenseout).
- **Fehler:** `403` ohne `buchhaltung.auslagen`, `404` bei ausgeschaltetem Modul, für wen nicht Mitglied der Gruppe ist oder für eine Auslage von jemand anderem, `409`, wenn sich die Auslage seit `version` geändert hat oder schon weiter ist, `422` bei ungültigen Werten oder ohne Antwort auf eine Rückfrage. Bankdaten von einem KI-Assistenten lehnt der Server mit `403` ab.

### DELETE /api/v1/g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}

Löscht eine Auslage mit ihrem Beleg, solange niemand sie freigegeben hat oder wenn sie abgelehnt ist.

- **Rolle:** Mitglied mit `buchhaltung.auslagen` (in jeder Standardrolle). **Modul:** `buchhaltung`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `buchhaltung.auslagen`, `404` bei ausgeschaltetem Modul, für wen nicht Mitglied der Gruppe ist oder für eine Auslage von jemand anderem, `409`, wenn sie schon freigegeben ist.

### GET /api/v1/g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}/file

Liefert den Beleg, mit `Range` als `206` in Teilen.

- **Rolle:** Mitglied mit `buchhaltung.auslagen` (in jeder Standardrolle). **Modul:** `buchhaltung`.
- **Parameter:** `download` (Boolean, Standard `false`): `true` liefert die Datei zum Speichern statt zur Anzeige.
- **Antwort `200`:** die Datei als `application/pdf`, `image/jpeg` oder `image/png`.
- **Fehler:** `403` ohne `buchhaltung.auslagen`, `404` bei ausgeschaltetem Modul, für wen nicht Mitglied der Gruppe ist oder für eine Auslage von jemand anderem.

### PUT /api/v1/g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}/file

Ersetzt den Beleg, solange niemand die Auslage freigegeben hat. Eine offene Rückfrage bleibt offen.

- **Rolle:** Mitglied mit `buchhaltung.auslagen` (in jeder Standardrolle). **Modul:** `buchhaltung`.
- **Body:** `multipart/form-data` mit `file` (Datei, Pflicht: PDF, JPEG oder PNG, höchstens 10 MB) und `version` (Zahl, Stand, den der Client gesehen hat).
- **Antwort `200`:** [`MyExpenseOut`](modelle.md#myexpenseout).
- **Fehler:** `403` ohne `buchhaltung.auslagen`, `404` bei ausgeschaltetem Modul, für wen nicht Mitglied der Gruppe ist oder für eine Auslage von jemand anderem, `409` mit Fehlercode `quota_exceeded`, wenn der Speicher des Kontos voll ist, wenn sich die Auslage seit `version` geändert hat oder schon freigegeben ist, `422` für eine leere oder zu große Datei oder einen anderen Dateityp, `429` bei zu vielen Uploads.

### GET /api/v1/g/{slug}/accounting/expense-sheet.pdf

Zeichnet den leeren Vordruck für Auslagen auf Papier (#1429) im Druckdesign der Gruppe, mit dem Namen des Rechtsträgers, dessen Bücher die Gruppe führt, Platz für den Beleg und den Angaben, die auch das Formular der App abfragt. Hinweis und Fußzeile stehen in den Einstellungen der Bücher. Den ausgefüllten Zettel trägt der Kassier mit `POST …/accounting/expenses` ein.

- **Rolle:** Mitglied mit `buchhaltung.auslagen`, `buchhaltung.lesen`, `buchhaltung.buchen` oder `buchhaltung.freigeben`. **Modul:** `buchhaltung`.
- **Antwort `200`:** das PDF (`application/pdf`), `Content-Disposition: inline`, `Cache-Control: private, no-store`.
- **Fehler:** `403` ohne eines der vier Rechte, `404` bei ausgeschaltetem Modul, `429` über der Grenze `slips` (30 je 60 Sekunden und Benutzer).

### GET /api/v1/g/{slug}/accounting/expenses

Listet die Auslagen des Vereins (#699). Was auf etwas wartet, steht mit dem ältesten zuerst, sonst mit dem neuesten. Wer nur `buchhaltung.freigeben` hat, sieht nur, was auf die zweite Freigabe wartet, und keine Bankverbindung.

- **Rolle:** Mitglied mit `buchhaltung.lesen`, `buchhaltung.buchen` oder `buchhaltung.freigeben`. **Modul:** `buchhaltung`.
- **Parameter:** `tab` ([`ExpenseTab`](modelle.md#expensetab), Standard `all`), `q` (Text, höchstens 100 Zeichen: Mitglied, Zweck oder Nummer).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`ExpensesOut`](modelle.md#expensesout).
- **Fehler:** `403` ohne eines der drei Rechte, `404` bei ausgeschaltetem Modul, `422` bei ungültigen Werten.

### POST /api/v1/g/{slug}/accounting/expenses

Trägt eine Auslage für ein Mitglied ein, das den Beleg auf Papier bringt. Das Mitglied kann aus jeder Gruppe des Vereins sein.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** `multipart/form-data` mit `file` (Datei, Pflicht: PDF, JPEG oder PNG, höchstens 10 MB), `user_id` (UUID des Mitglieds, Pflicht), `amount` (Dezimalzahl größer als 0, Pflicht), `spent_on` (Datum des Belegs, höchstens heute, Pflicht), `purpose` (Text, 1 bis 200 Zeichen, Pflicht), `cost_center_id` (UUID), `iban` (Text, leer nimmt die gemerkte), `account_holder` (Text, höchstens 70 Zeichen, leer nimmt den Namen des Mitglieds), `donate` (Boolean, das Mitglied verzichtet auf das Geld).
- **Antwort `201`:** [`ExpenseOut`](modelle.md#expenseout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul, `409` mit Fehlercode `quota_exceeded`, wenn der Speicher des Kontos voll ist, und für eine IBAN ohne `DATA_ENCRYPTION_KEY`, `422` für ungültige Werte, eine leere oder zu große Datei oder einen anderen Dateityp, `429` bei zu vielen Uploads.

### GET /api/v1/g/{slug}/accounting/expenses/members

Listet, für wen sich eine Auslage eintragen lässt: die Mitglieder aller Gruppen des Vereins nach Namen.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`ExpenseMembersOut`](modelle.md#expensemembersout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul.

### GET /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}

Liest eine Auslage. Die ganze IBAN bekommt nur, wer `buchhaltung.buchen` hat, nie ein KI-Assistent.

- **Rolle:** Mitglied mit `buchhaltung.lesen`, `buchhaltung.buchen` oder `buchhaltung.freigeben`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`ExpenseOut`](modelle.md#expenseout).
- **Fehler:** `403` ohne eines der drei Rechte, `404` bei ausgeschaltetem Modul oder für eine Auslage, die man nicht sieht.

### PATCH /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}

Korrigiert eine Auslage, solange sie nicht freigegeben ist.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`ExpensePatch`](modelle.md#expensepatch).
- **Antwort `200`:** [`ExpenseOut`](modelle.md#expenseout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine Auslage, die man nicht sieht, `409`, wenn sich die Auslage seit `version` geändert hat oder schon weiter ist, `422` bei ungültigen Werten. Bankdaten von einem KI-Assistenten lehnt der Server mit `403` ab.

### GET /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}/file

Liefert den Beleg, mit `Range` als `206` in Teilen.

- **Rolle:** Mitglied mit `buchhaltung.lesen`, `buchhaltung.buchen` oder `buchhaltung.freigeben`. **Modul:** `buchhaltung`.
- **Parameter:** `download` (Boolean, Standard `false`): `true` liefert die Datei zum Speichern statt zur Anzeige.
- **Antwort `200`:** die Datei als `application/pdf`, `image/jpeg` oder `image/png`.
- **Fehler:** `403` ohne eines der drei Rechte, `404` bei ausgeschaltetem Modul oder für eine Auslage, die man nicht sieht.

### PUT /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}/file

Ersetzt den Beleg, solange die Auslage nicht freigegeben ist.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** `multipart/form-data` mit `file` (Datei, Pflicht: PDF, JPEG oder PNG, höchstens 10 MB) und `version` (Zahl, Stand, den der Client gesehen hat).
- **Antwort `200`:** [`ExpenseOut`](modelle.md#expenseout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine Auslage, die man nicht sieht, `409` mit Fehlercode `quota_exceeded`, wenn der Speicher des Kontos voll ist, wenn sich die Auslage seit `version` geändert hat oder schon freigegeben ist, `422` für eine leere oder zu große Datei oder einen anderen Dateityp, `429` bei zu vielen Uploads.

### POST /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}/ask

Fragt das Mitglied. Die Auslage steht auf `question`, bis es antwortet, und es bekommt eine E-Mail.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`ExpenseQuestionIn`](modelle.md#expensequestionin).
- **Antwort `200`:** [`ExpenseOut`](modelle.md#expenseout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine Auslage, die man nicht sieht, `409`, wenn sich die Auslage seit `version` geändert hat oder schon weiter ist, `422` ohne Frage.

### POST /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}/approve

Gibt eine Auslage frei und legt fest, worauf sie gebucht wird. Ab `second_approval_from` aus den Einstellungen wartet sie danach auf eine zweite Person (`second_approval`), sonst auf ihr Geld (`approved`). Verzichtet das Mitglied, ist sie `donated` und erledigt.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`ExpenseApproveIn`](modelle.md#expenseapprovein).
- **Antwort `200`:** [`ExpenseOut`](modelle.md#expenseout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine Auslage, die man nicht sieht, `409`, wenn sich die Auslage seit `version` geändert hat oder schon weiter ist, oder bei einem Verzicht, wenn es das Benutzerkonto des Mitglieds nicht mehr gibt (es entstünde keine Spende), `422` für ein Sachkonto, das keine Ausgabe oder Anlage ist, oder eine unbekannte Kostenstelle.

### POST /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}/approve-second

Gibt die zweite Freigabe. Wer zuerst freigegeben hat oder das Geld bekommt, kann das nicht sein. Mit dem Recht allein sieht man die Auslage danach nicht mehr, die Antwort zeigt sie noch einmal.

- **Rolle:** Mitglied mit `buchhaltung.freigeben`, kein KI-Assistent. **Modul:** `buchhaltung`.
- **Body:** [`ExpenseVersionIn`](modelle.md#expenseversionin).
- **Antwort `200`:** [`ExpenseOut`](modelle.md#expenseout).
- **Fehler:** `403` ohne `buchhaltung.freigeben` und für einen KI-Assistenten, `404` bei ausgeschaltetem Modul oder für eine Auslage, die man nicht sieht, `409`, wenn sich die Auslage seit `version` geändert hat oder schon weiter ist, oder bei einem Verzicht, wenn es das Benutzerkonto des Mitglieds nicht mehr gibt (es entstünde keine Spende) oder für dieselbe Person.

### POST /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}/take-back

Nimmt die Freigabe zurück, solange die Auslage in keiner Zahlungsdatei steht und nicht gebucht ist. Sie ist wieder `submitted`.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`ExpenseVersionIn`](modelle.md#expenseversionin).
- **Antwort `200`:** [`ExpenseOut`](modelle.md#expenseout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine Auslage, die man nicht sieht, `409`, wenn sich die Auslage seit `version` geändert hat oder schon weiter ist.

### POST /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}/reject

Lehnt eine Auslage ab, bevor sie freigegeben ist. Das Mitglied bekommt den Grund per E-Mail, die Bankverbindung wird gelöscht. Wer nur `buchhaltung.freigeben` hat, lehnt nur ab, was auf die zweite Freigabe wartet.

- **Rolle:** Mitglied mit `buchhaltung.buchen` oder `buchhaltung.freigeben`. **Modul:** `buchhaltung`.
- **Body:** [`ExpenseRejectIn`](modelle.md#expenserejectin).
- **Antwort `200`:** [`ExpenseOut`](modelle.md#expenseout).
- **Fehler:** `403` ohne eines der beiden Rechte, `404` bei ausgeschaltetem Modul oder für eine Auslage, die man nicht sieht, `409`, wenn sich die Auslage seit `version` geändert hat oder schon weiter ist, `422` ohne Grund.

### POST /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}/pay

Trägt ein, dass das Geld von Hand überwiesen wurde. Es entsteht eine Buchung als Entwurf, die Auslage ist `reimbursed`. Steht die Abbuchung schon in einem eingelesenen Kontoauszug, legt stattdessen [`POST …/accounting/entries`](#post-apiv1gslugaccountingentries) mit `proposal_id` und `bank_transaction_ids` die Buchung an.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`ExpensePayIn`](modelle.md#expensepayin).
- **Antwort `200`:** [`ExpenseOut`](modelle.md#expenseout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine Auslage, die man nicht sieht, `409`, wenn sich die Auslage seit `version` geändert hat oder schon weiter ist, `422` für ein unbekanntes Geldkonto, einen Tag in der Zukunft oder ohne offenes Geschäftsjahr.

### POST /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}/take-out

Nimmt eine Auslage aus ihrer Zahlungsdatei, etwa weil die Bank die Überweisung abgelehnt hat. Sie ist wieder `approved`. Die Zahlungsdatei hat danach eine neue `reference` und ein neues `created_at` (#1261), ohne weitere Auslagen verschwindet sie.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`ExpenseVersionIn`](modelle.md#expenseversionin).
- **Antwort `200`:** [`ExpenseOut`](modelle.md#expenseout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine Auslage, die man nicht sieht, `409`, wenn sich die Auslage seit `version` geändert hat oder schon weiter ist.

### GET /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}/events

Liefert den Verlauf einer Auslage (Protokollart `buchhaltung.expense`), neueste Einträge zuerst. Eine IBAN steht nie darin.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `event` (Text, höchstens 32 Zeichen, nur dieses Ereignis).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`EventPageOut`](modelle.md#eventpageout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul oder für eine Auslage, die man nicht sieht, `422` für ein ungültiges `page`.

### POST /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}/events

Fügt dem Verlauf einer Auslage eine Korrektur hinzu (`event` = `correction`). Frühere Einträge und die Auslage selbst bleiben unverändert.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput).
- **Antwort `201`:** [`EventOut`](modelle.md#eventout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine Auslage, die man nicht sieht, `422` bei leerer Notiz oder mehr als 2000 Zeichen.

### GET /api/v1/g/{slug}/accounting/expense-payments

Listet die Zahlungsdateien, deren Auslagen noch unterwegs sind, die älteste zuerst.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`ExpensePaymentsOut`](modelle.md#expensepaymentsout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul.

### POST /api/v1/g/{slug}/accounting/expense-payments

Fasst freigegebene Auslagen zu einer Zahlungsdatei (SEPA, `pain.001.001.09`) für das Onlinebanking zusammen, sie sind danach `handed_over`. Tutti überweist nichts selbst. Der nächste eingelesene Kontoauszug findet die Abbuchung und bucht die Auslagen als erstattet.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`ExpensePaymentIn`](modelle.md#expensepaymentin).
- **Antwort `201`:** [`ExpensePaymentOut`](modelle.md#expensepaymentout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul, `409`, wenn eine Auslage nicht mehr `approved` ist oder keine IBAN hat oder die IBANs nicht lesbar sind, `422` für ein Geldkonto ohne IBAN oder einen Tag außerhalb der nächsten 15. `errors` nennt bei einer Auslage `expense_ids`.

### GET /api/v1/g/{slug}/accounting/expense-payments/{accounting_expense_payment_id}

Liest eine Zahlungsdatei: Konto, Tag, Anzahl und Summe.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`ExpensePaymentOut`](modelle.md#expensepaymentout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine Zahlungsdatei eines anderen Vereins.

### GET /api/v1/g/{slug}/accounting/expense-payments/{accounting_expense_payment_id}/file

Liefert die Datei für die Bank. Sie enthält die Bankverbindungen der Mitglieder und wird jedes Mal neu erzeugt, auf dem Server liegt sie nicht. Erneutes Laden liefert dieselbe Datei: Name und IBAN des Vereins bleiben die vom Anlegen, auch wenn sich das Geldkonto danach ändert (#1060). Erst wenn eine Auslage herausgenommen wird, ist es eine andere Datei mit neuer Kennung (`MsgId`, `PmtInfId`, etwa `TUTTI-260520-ABCDEFGH-2`) und Zeit (#1261).

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** die Datei als `application/xml` zum Speichern.
- **Fehler:** `403` ohne `buchhaltung.buchen` und für einen KI-Assistenten, `404` bei ausgeschaltetem Modul oder für eine Zahlungsdatei eines anderen Vereins, `409`, sobald eine Auslage daraus nicht mehr unterwegs ist (die Datei ist dann ausgeführt) oder eine IBAN fehlt oder nicht lesbar ist.

### POST /api/v1/g/{slug}/accounting/expense-payments/{accounting_expense_payment_id}/book

Trägt ein, dass die Bank die Datei ausgeführt hat, für Vereine, die keine Kontoauszüge einlesen. Jede Auslage bekommt eine Buchung als Entwurf.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`ExpensePaymentBookIn`](modelle.md#expensepaymentbookin).
- **Antwort `200`:** [`ExpensePaymentOut`](modelle.md#expensepaymentout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine Zahlungsdatei eines anderen Vereins, `409`, wenn nichts mehr darin unterwegs ist, `422` für einen Tag in der Zukunft oder ohne offenes Geschäftsjahr.

### DELETE /api/v1/g/{slug}/accounting/expense-payments/{accounting_expense_payment_id}

Verwirft eine Zahlungsdatei, ihre Auslagen sind wieder `approved`, schon erstattete bleiben erstattet. Bleibt die Zahlungsdatei wegen ihnen bestehen, hat sie danach eine neue `reference` und ein neues `created_at` (#1261), sonst verschwindet sie. Nur, wenn sie bei der Bank nicht freigegeben wurde, sonst würde doppelt überwiesen.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine Zahlungsdatei eines anderen Vereins.

### GET /api/v1/g/{slug}/accounting/donors

Listet, wer dem Verein etwas gespendet hat (#700), nach Name, mit Zahl und Summe der Spenden.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `q` (Name, Ort oder E-Mail-Adresse).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`DonorsOut`](modelle.md#donorsout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul, `422` bei ungültigen Werten.

### POST /api/v1/g/{slug}/accounting/donors

Trägt einen Spender ein, mit Name und Anschrift oder verknüpft mit einer Person der Mitgliederkartei. Verknüpfen kann nur, wer die Kartei lesen darf.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`DonorIn`](modelle.md#donorin).
- **Antwort `201`:** [`DonorOut`](modelle.md#donorout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul, `409`, wenn die Person schon ein Spender ist, `422` ohne Name und Person oder bei ungültigen Werten.

### GET /api/v1/g/{slug}/accounting/donors/people

Listet die Personen der Kartei, die noch kein Spender sind.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`DonorPeopleOut`](modelle.md#donorpeopleout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul.

### GET /api/v1/g/{slug}/accounting/donors/{accounting_donor_id}

Liest einen Spender.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`DonorOut`](modelle.md#donorout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul oder für einen Spender eines anderen Vereins.

### PATCH /api/v1/g/{slug}/accounting/donors/{accounting_donor_id}

Ändert einen Spender. Schon ausgestellte Bestätigungen behalten Namen und Anschrift von damals.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`DonorPatch`](modelle.md#donorpatch).
- **Antwort `200`:** [`DonorOut`](modelle.md#donorout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für einen Spender eines anderen Vereins, `409`, wenn er sich seit `version` geändert hat, `422` bei ungültigen Werten.

### DELETE /api/v1/g/{slug}/accounting/donors/{accounting_donor_id}

Löscht einen Spender ohne Spenden und Bestätigungen.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für einen Spender eines anderen Vereins, `409`, solange es zu ihm Spenden oder Bestätigungen gibt.

### GET /api/v1/g/{slug}/accounting/donations

Listet die Spenden mit ihrer Summe, die neueste zuerst. Geld ist erst bestätigungsfähig, wenn der Eingang gebucht ist.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `year` (Kalenderjahr), `state` ([`DonationState`](modelle.md#donationstate)), `kind` ([`DonationKind`](modelle.md#donationkind)), `donor_id`, `entry_id`, `q` (Spender, Zweck, Sache, Nummer der Zuwendungsbestätigung oder ein Betrag, mit `~50` auch Beträge in der Nähe).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`DonationsOut`](modelle.md#donationsout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul, `422` bei ungültigen Werten.

### POST /api/v1/g/{slug}/accounting/donations

Trägt eine Spende ein. Für einen Zahlungseingang, der noch nicht gebucht ist, gibt es `POST …/bank-transactions/{bank_transaction_id}/donation`. Der Verzicht auf eine Auslage wird von selbst zur Spende, sobald der Kassier die Auslage freigibt.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`DonationIn`](modelle.md#donationin).
- **Antwort `201`:** [`DonationOut`](modelle.md#donationout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul, `409`, wenn die Buchung nicht passt oder nicht mehr genug enthält, `422` bei ungültigen Werten, auch wenn das Geld in einem anderen Jahr als `donated_on` und mehr als 31 Tage davon entfernt kam. Es zählt der günstigste Tag aus `booked_on`, `service_date` und `document_date` der Buchung.

### GET /api/v1/g/{slug}/accounting/donations/entries

Listet Einnahmen auf Konten für Spenden, die noch nicht ganz auf Spenden verteilt sind.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `donation_id` (nur Buchungen, die für diese Spende reichen; ihre eigene ist immer dabei).
- **Antwort `200`:** [`DonationEntriesOut`](modelle.md#donationentriesout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul oder für eine Spende eines anderen Vereins, `422` bei einer ungültigen Id.

### GET /api/v1/g/{slug}/accounting/donations/{accounting_donation_id}

Liest eine Spende.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`DonationOut`](modelle.md#donationout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul oder für eine Spende eines anderen Vereins.

### PATCH /api/v1/g/{slug}/accounting/donations/{accounting_donation_id}

Ändert eine Spende ohne gültige Bestätigung. Mit einer Bestätigung muss diese zuerst storniert werden.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`DonationPatch`](modelle.md#donationpatch).
- **Antwort `200`:** [`DonationOut`](modelle.md#donationout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine Spende eines anderen Vereins, `409`, wenn sie bestätigt ist oder sich seit `version` geändert hat, `422` bei ungültigen Werten, auch wenn das Geld in einem anderen Jahr als `donated_on` und mehr als 31 Tage davon entfernt kam. Es zählt der günstigste Tag aus `booked_on`, `service_date` und `document_date` der Buchung.

### DELETE /api/v1/g/{slug}/accounting/donations/{accounting_donation_id}

Löscht eine Spende, die nie bestätigt wurde. Ihre Buchung bleibt.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine Spende eines anderen Vereins, `409`, wenn es eine Bestätigung gibt, auch eine stornierte.

### PUT /api/v1/g/{slug}/accounting/donations/{accounting_donation_id}/entry

Legt fest, mit welcher Buchung das Geld gebucht ist, auch bei einer bestätigten Spende, etwa nach einer Korrektur der Buchung.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`DonationEntryIn`](modelle.md#donationentryin).
- **Antwort `200`:** [`DonationOut`](modelle.md#donationout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine Spende eines anderen Vereins, `409`, wenn die Buchung nicht passt oder sich die Spende seit `version` geändert hat, `422` bei ungültigen Werten, auch wenn das Geld in einem anderen Jahr als `donated_on` und mehr als 31 Tage davon entfernt kam. Es zählt der günstigste Tag aus `booked_on`, `service_date` und `document_date` der Buchung.

### POST /api/v1/g/{slug}/accounting/donations/{accounting_donation_id}/receipt

Stellt die Bestätigung für eine einzelne Spende aus. Sie bekommt eine fortlaufende Nummer im Jahr der Spende, die PDF zählt zum Speicher des Kontos. Ein KI-Assistent darf das nicht, der Verein haftet für falsche Bestätigungen.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Antwort `201`:** [`DonationReceiptOut`](modelle.md#donationreceiptout).
- **Fehler:** `403` ohne `buchhaltung.buchen` und für einen KI-Assistenten, `404` bei ausgeschaltetem Modul oder für eine Spende eines anderen Vereins, `409`, solange beim Verein, beim Spender oder an der Spende etwas fehlt (`blocked` nennt den Grund), und mit Fehlercode `quota_exceeded`, wenn der Speicher voll ist.

### GET /api/v1/g/{slug}/accounting/donations/{accounting_donation_id}/events

Verlauf der Spende: angelegt, geändert, bestätigt, storniert, verschickt.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `event` (nur diese Art).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`EventPageOut`](modelle.md#eventpageout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul oder für eine Spende eines anderen Vereins, `422` bei ungültigen Werten.

### POST /api/v1/g/{slug}/accounting/donations/{accounting_donation_id}/events

Trägt eine Korrektur in den Verlauf ein.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput).
- **Antwort `201`:** [`EventOut`](modelle.md#eventout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul oder für eine Spende eines anderen Vereins, `422` bei leerer Notiz oder mehr als 2000 Zeichen.

### GET /api/v1/g/{slug}/accounting/donation-receipts

Listet die Zuwendungsbestätigungen (#700), auch die stornierten.

**Brechende Änderung (#1285):** `period_start` und `period_end` heißen `starts_on` und `ends_on`.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `year` (Jahr der Spenden), `donor_id`, `q` (Spender oder Nummer).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`DonationReceiptsOut`](modelle.md#donationreceiptsout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul, `422` bei ungültigen Werten.

### POST /api/v1/g/{slug}/accounting/donation-receipts

Stellt aus, was für ein Jahr noch fehlt: eine Sammelbestätigung für jeden Spender mit mehreren Geldzuwendungen, sonst eine einzelne, und eine je Sache. Was sich nicht bestätigen lässt, steht mit Grund in `skipped`. Ein KI-Assistent darf das nicht.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`DonationReceiptsIn`](modelle.md#donationreceiptsin).
- **Antwort `201`:** [`DonationReceiptsIssuedOut`](modelle.md#donationreceiptsissuedout).
- **Fehler:** `403` ohne `buchhaltung.buchen` und für einen KI-Assistenten, `404` bei ausgeschaltetem Modul, `409`, solange der Verein nichts bestätigen darf, und mit Fehlercode `quota_exceeded`, wenn der Speicher voll ist, `422` bei ungültigen Werten.

### GET /api/v1/g/{slug}/accounting/donation-receipts/file

Liefert alle gültigen Bestätigungen eines Jahres in einer PDF, zum Ausdrucken.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `year` (Pflicht).
- **Antwort `200`:** die PDF zum Speichern.
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul und wenn es für das Jahr keine gibt, `409`, wenn eine Datei fehlt oder verändert wurde, `422` bei ungültigen Werten.

### POST /api/v1/g/{slug}/accounting/donation-receipts/mail

Verschickt alle Bestätigungen eines Jahres, die noch nicht verschickt wurden und ohne eigenhändige Unterschrift gelten. Ein KI-Assistent darf das nicht.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`DonationReceiptsMailIn`](modelle.md#donationreceiptsmailin).
- **Antwort `200`:** [`DonationReceiptsMailedOut`](modelle.md#donationreceiptsmailedout).
- **Fehler:** `403` ohne `buchhaltung.buchen` und für einen KI-Assistenten, `404` bei ausgeschaltetem Modul, `409` ohne eingerichteten Mailversand, `422` bei ungültigen Werten.

### GET /api/v1/g/{slug}/accounting/donation-receipts/{accounting_donation_receipt_id}

Liest eine Bestätigung.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`DonationReceiptOut`](modelle.md#donationreceiptout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul oder für eine Bestätigung eines anderen Vereins.

### GET /api/v1/g/{slug}/accounting/donation-receipts/{accounting_donation_receipt_id}/file

Liefert die PDF genau so, wie sie ausgestellt wurde.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** die PDF zum Speichern.
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul oder für eine Bestätigung eines anderen Vereins, `409`, wenn die Datei fehlt oder verändert wurde.

### POST /api/v1/g/{slug}/accounting/donation-receipts/{accounting_donation_receipt_id}/cancel

Storniert eine Bestätigung. Sie bleibt mit ihrer Nummer erhalten, ihre Spenden lassen sich wieder ändern und neu bestätigen. Das Original muss zurückgefordert werden. Ein KI-Assistent darf das nicht.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`DonationReceiptCancelIn`](modelle.md#donationreceiptcancelin).
- **Antwort `200`:** [`DonationReceiptOut`](modelle.md#donationreceiptout).
- **Fehler:** `403` ohne `buchhaltung.buchen` und für einen KI-Assistenten, `404` bei ausgeschaltetem Modul oder für eine Bestätigung eines anderen Vereins, `409`, wenn sie schon storniert ist, `422` ohne Grund.

### POST /api/v1/g/{slug}/accounting/donation-receipts/{accounting_donation_receipt_id}/mail

Verschickt eine Bestätigung per E-Mail, auch noch einmal. Das geht nur, wenn sie ohne eigenhändige Unterschrift gilt. Ein KI-Assistent darf das nicht.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`DonationReceiptMailIn`](modelle.md#donationreceiptmailin).
- **Antwort `200`:** [`DonationReceiptOut`](modelle.md#donationreceiptout).
- **Fehler:** `403` ohne `buchhaltung.buchen` und für einen KI-Assistenten, `404` bei ausgeschaltetem Modul oder für eine Bestätigung eines anderen Vereins, `409`, wenn sie storniert ist, eine Unterschrift braucht oder kein Mailversand eingerichtet ist, `422` ohne gültige E-Mail-Adresse.

### GET /api/v1/g/{slug}/accounting/locking

Liest, bis zu welchem Tag die Bücher festgeschrieben sind (#695), welche Monate offen sind, was mit den Geschäftsjahren geht und was die letzte Prüfung ergab. Festgeschrieben heißt: Bis zu diesem Tag lässt sich nichts mehr buchen, ändern oder löschen, auch nicht direkt in der Datenbank.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`LockingOut`](modelle.md#lockingout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul.

### POST /api/v1/g/{slug}/accounting/locking

Schreibt alles bis zu einem Tag endgültig fest, in der Regel bis zum Ende eines Monats. Dabei vergleicht der Server die Belege des Zeitraums mit ihrer Prüfsumme. Es gibt keinen Weg zurück, Fehler korrigiert danach ein Storno. Ein Assistent (MCP) darf das nicht.

- **Rolle:** Mitglied mit `buchhaltung.festschreiben`. **Modul:** `buchhaltung`.
- **Body:** [`LockIn`](modelle.md#lockin).
- **Antwort `200`:** [`LockedOut`](modelle.md#lockedout).
- **Fehler:** `403` ohne `buchhaltung.festschreiben` oder für einen Assistenten, `404` bei ausgeschaltetem Modul, `409`, wenn der Tag schon festgeschrieben oder in keinem Geschäftsjahr ist, es bis dahin noch Entwürfe gibt, die Datei eines Belegs fehlt oder verändert ist, ein Anfangsbestand fehlt oder nicht der Endbestand des Vorjahres ist, `422` für heute oder einen Tag in der Zukunft.

### POST /api/v1/g/{slug}/accounting/integrity

Prüft, ob Protokoll und festgeschriebene Buchungen unverändert sind, auf Wunsch auch die Dateien der Belege eines Geschäftsjahrs. Dasselbe prüft Tutti jede Nacht (ohne Dateien). An den Büchern ändert sich nichts, nur das Ergebnis wird gespeichert.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Body:** [`IntegrityIn`](modelle.md#integrityin).
- **Antwort `200`:** [`IntegrityOut`](modelle.md#integrityout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul oder für ein Geschäftsjahr eines anderen Vereins, `429` nach zehn Prüfungen in zehn Minuten.

### GET /api/v1/g/{slug}/accounting/audits

Listet die Kassenprüfungen des Vereins (#704), die offenen Rückfragen an den Kassier und, für jemanden mit `buchhaltung.pruefen`, wer prüfen kann.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`AccountingAuditsOut`](modelle.md#accountingauditsout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul.

### POST /api/v1/g/{slug}/accounting/audits

Legt eine Kassenprüfung für ein Geschäftsjahr oder einen Teil davon an. Der Zeitraum darf nicht in der Zukunft enden und muss gebuchte Buchungen enthalten. Kassenprüfer sind ein oder zwei Personen aus `candidates`.

- **Rolle:** Mitglied mit `buchhaltung.pruefen`. **Modul:** `buchhaltung`.
- **Body:** [`AccountingAuditIn`](modelle.md#accountingauditin).
- **Antwort `201`:** [`AccountingAuditDetailOut`](modelle.md#accountingauditdetailout).
- **Fehler:** `403` ohne `buchhaltung.pruefen`, `404` bei ausgeschaltetem Modul und für ein Geschäftsjahr eines anderen Vereins, `409`, wenn für einen Teil des Zeitraums schon eine Prüfung läuft oder nichts darin gebucht ist, `422` für einen Zeitraum außerhalb des Geschäftsjahrs oder in der Zukunft und für eine Person, die nicht prüfen kann. `errors` nennt bei einer Person `auditor_ids`.

### GET /api/v1/g/{slug}/accounting/audits/{accounting_audit_id}

Liest eine Kassenprüfung mit Stichproben, Rückfragen und Beanstandungen. Solange sie läuft, steht unter `check`, was in den Büchern des Zeitraums auffällt: fehlende Nummern, Buchungen ohne Beleg, Stornos, spätere Änderungen, Geldkonten neben dem Kontoauszug und die Prüfung des Protokolls.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`AccountingAuditDetailOut`](modelle.md#accountingauditdetailout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul und für eine Kassenprüfung eines anderen Vereins.

### DELETE /api/v1/g/{slug}/accounting/audits/{accounting_audit_id}

Löscht eine laufende Kassenprüfung mit allen Vermerken. Im Protokoll der Bücher bleibt stehen, dass es sie gab. Löschen darf, wer hier prüft, und wer sie angelegt hat, solange nichts vermerkt ist. Kann keiner der eingetragenen Kassenprüfer mehr prüfen, darf es jeder mit `buchhaltung.pruefen`. Ein Assistent (MCP) darf es nicht.

- **Rolle:** Mitglied mit `buchhaltung.pruefen`. **Modul:** `buchhaltung`.
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `buchhaltung.pruefen` oder für jemanden, der hier nicht als Kassenprüfer eingetragen ist oder inzwischen selbst buchen darf, `404` bei ausgeschaltetem Modul und für eine Kassenprüfung eines anderen Vereins, `409`, wenn sie abgeschlossen ist.

### POST /api/v1/g/{slug}/accounting/audits/{accounting_audit_id}/samples

Zieht eine Stichprobe: eine Anzahl zufälliger Buchungen oder alle ab einem Betrag. Der Startwert einer zufälligen Auswahl wird gespeichert, so lässt sie sich nachrechnen. Eine Stichprobe lässt sich nicht zurücknehmen.

- **Rolle:** Mitglied mit `buchhaltung.pruefen`. **Modul:** `buchhaltung`.
- **Body:** [`AccountingAuditSampleIn`](modelle.md#accountingauditsamplein).
- **Antwort `201`:** [`AccountingAuditSampleOut`](modelle.md#accountingauditsampleout), die Buchungen dazu liefert `GET …/entries?show=sample`.
- **Fehler:** `403` ohne `buchhaltung.pruefen` oder für jemanden, der hier nicht als Kassenprüfer eingetragen ist oder inzwischen selbst buchen darf, `404` bei ausgeschaltetem Modul und für eine Kassenprüfung eines anderen Vereins, `409`, wenn sie abgeschlossen ist, `422`, wenn beide Angaben fehlen oder beide da sind oder keine Buchung so hoch ist.

### GET /api/v1/g/{slug}/accounting/audits/{accounting_audit_id}/entries

Listet die gebuchten Buchungen des Zeitraums nach Nummer mit dem, was die Kassenprüfer vermerkt haben, 50 je Seite.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `show` ([`AuditShow`](modelle.md#auditshow), Standard `all`).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`AccountingAuditEntriesOut`](modelle.md#accountingauditentriesout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul und für eine Kassenprüfung eines anderen Vereins, `422` bei ungültigen Werten.

### POST /api/v1/g/{slug}/accounting/audits/{accounting_audit_id}/entries/{accounting_entry_id}/mark

Vermerkt, was ein Kassenprüfer von einer Buchung hält. An der Buchung ändert sich nichts. Ein Assistent (MCP) darf nur `question` senden, und das nur, solange die Buchung nicht geprüft oder beanstandet ist.

- **Rolle:** Mitglied mit `buchhaltung.pruefen`. **Modul:** `buchhaltung`.
- **Body:** [`AccountingAuditMarkIn`](modelle.md#accountingauditmarkin).
- **Antwort `200`:** [`AccountingAuditMarkOut`](modelle.md#accountingauditmarkout), `null`, wenn nach dem Zurücknehmen nichts übrig ist.
- **Fehler:** `403` ohne `buchhaltung.pruefen` oder für jemanden, der hier nicht als Kassenprüfer eingetragen ist oder inzwischen selbst buchen darf und für einen Assistenten, `404` bei ausgeschaltetem Modul und für eine Kassenprüfung eines anderen Vereins oder eine unbekannte Buchung, `409`, wenn sie abgeschlossen ist, die Buchung außerhalb des Zeitraums liegt, inzwischen geändert oder etwas anderes vermerkt wurde, `422` ohne Text bei `question` und `finding` und für `answered`.

### POST /api/v1/g/{slug}/accounting/audits/{accounting_audit_id}/entries/{accounting_entry_id}/answer

Beantwortet eine offene Rückfrage der Kassenprüfer. Frage und Antwort stehen im Prüfbericht.

- **Rolle:** Mitglied mit `buchhaltung.buchen`. **Modul:** `buchhaltung`.
- **Body:** [`AccountingAuditAnswerIn`](modelle.md#accountingauditanswerin).
- **Antwort `200`:** [`AccountingAuditMarkOut`](modelle.md#accountingauditmarkout).
- **Fehler:** `403` ohne `buchhaltung.buchen`, `404` bei ausgeschaltetem Modul und für eine Kassenprüfung eines anderen Vereins oder eine unbekannte Buchung, `409`, wenn sie abgeschlossen ist, keine Rückfrage offen ist oder inzwischen etwas anderes vermerkt wurde, `422` ohne Text.

### POST /api/v1/g/{slug}/accounting/audits/{accounting_audit_id}/close

Schließt eine Kassenprüfung mit dem Prüfbericht ab. Danach kann sie niemand mehr ändern, auch nicht der App-Admin, eine neue Prüfung bleibt möglich. Ein Assistent (MCP) darf das nicht.

- **Rolle:** Mitglied mit `buchhaltung.pruefen`. **Modul:** `buchhaltung`.
- **Body:** [`AccountingAuditCloseIn`](modelle.md#accountingauditclosein).
- **Antwort `200`:** [`AccountingAuditDetailOut`](modelle.md#accountingauditdetailout).
- **Fehler:** `403` ohne `buchhaltung.pruefen` oder für jemanden, der hier nicht als Kassenprüfer eingetragen ist oder inzwischen selbst buchen darf und für einen Assistenten, `404` bei ausgeschaltetem Modul und für eine Kassenprüfung eines anderen Vereins, `409`, wenn sie abgeschlossen ist, noch keine Buchung geprüft ist oder inzwischen etwas vermerkt wurde, `409` mit `quota_exceeded`, wenn kein Speicher mehr frei ist, `422` für `no_discharge` ohne Feststellungen.

### GET /api/v1/g/{slug}/accounting/audits/{accounting_audit_id}/report

Liefert den Prüfbericht als PDF. Solange die Prüfung läuft, ist es eine Vorschau mit den Zahlen von jetzt, danach immer dieselbe Datei.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** PDF zum Speichern.
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul und für eine Kassenprüfung eines anderen Vereins, `409`, wenn die gespeicherte Datei fehlt oder verändert ist, `429` über dem Limit `export`.

### GET /api/v1/g/{slug}/accounting/audits/{accounting_audit_id}/receipts

Liefert alle Belege des Zeitraums als ZIP, nach Belegnummer benannt, dazu das Verzeichnis `_belege.csv`.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Antwort `200`:** ZIP zum Speichern.
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul und für eine Kassenprüfung eines anderen Vereins, `429` über dem Limit `books_check` (gemeinsam mit der Prüfung der Bücher).

### GET /api/v1/g/{slug}/accounting/audit-log

Liest das Protokoll der Bücher, die neueste Zeile zuerst, 50 je Seite: wer was gebucht, geändert, storniert, festgeschrieben oder abgeschlossen hat. Entwürfe stehen nicht darin. Jede Zeile trägt eine Prüfsumme über sich und die Zeile davor, ändern oder löschen lässt sich keine.

- **Rolle:** Mitglied mit `buchhaltung.lesen`. **Modul:** `buchhaltung`.
- **Parameter:** `object_id` (UUID, nur Zeilen zu dieser Buchung, diesem Beleg oder Geschäftsjahr).
- **Seiten:** `page` und `per_page`, siehe [Konventionen](README.md#konventionen)
- **Antwort `200`:** [`AuditLogOut`](modelle.md#auditlogout).
- **Fehler:** `403` ohne `buchhaltung.lesen`, `404` bei ausgeschaltetem Modul, `422` bei ungültigen Werten.

### POST /api/v1/g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/close

Schließt ein Geschäftsjahr endgültig ab. Seine Endbestände werden die Anfangsbestände des nächsten, das bei Bedarf angelegt wird. Ein Assistent (MCP) darf das nicht.

- **Rolle:** Mitglied mit `buchhaltung.festschreiben`. **Modul:** `buchhaltung`.
- **Antwort `200`:** [`LockingOut`](modelle.md#lockingout).
- **Fehler:** `403` ohne `buchhaltung.festschreiben` oder für einen Assistenten, `404` bei ausgeschaltetem Modul oder für ein Geschäftsjahr eines anderen Vereins, `409`, wenn es schon abgeschlossen oder nicht bis zum letzten Tag festgeschrieben ist, das Jahr davor noch offen ist oder das nächste mit anderen Beständen beginnt.

### POST /api/v1/g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/delete-expired

Löscht das älteste Geschäftsjahr mit Buchungen, Belegen, Kontoauszügen, Verlauf und alten Zeilen des Protokolls, sobald seine Aufbewahrungsfrist abgelaufen ist (zehn Jahre nach dem Ende des Kalenderjahrs). Ein Beleg, den ein späteres Jahr noch braucht, bleibt. Ein Assistent (MCP) darf das nicht.

- **Rolle:** Mitglied mit `buchhaltung.festschreiben`. **Modul:** `buchhaltung`.
- **Body:** [`ExpiredYearIn`](modelle.md#expiredyearin).
- **Antwort `204`:** ohne Inhalt.
- **Fehler:** `403` ohne `buchhaltung.festschreiben` oder für einen Assistenten, `404` bei ausgeschaltetem Modul oder für ein Geschäftsjahr eines anderen Vereins, `409`, wenn die Frist noch läuft, es nicht das älteste oder nicht abgeschlossen ist oder ein Storno dazu noch nicht festgeschrieben ist, `422` für einen falschen Namen.
