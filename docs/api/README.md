# Tutti-API (Version 1)

Diese Dokumentation beschreibt die JSON-API unter `/api/v1`, auf der die nativen Apps (iOS, iPadOS, macOS in Swift, Android in Kotlin) aufbauen. Sie ist vollständig: Jeder Endpunkt steht in [endpunkte.md](endpunkte.md), jedes Datenmodell in [modelle.md](modelle.md), typische Abläufe in [ablaeufe.md](ablaeufe.md). Maßgeblich für Generatoren ist das OpenAPI-Schema [openapi-v1.json](openapi-v1.json), es wird aus dem Code erzeugt. Ein Test stellt sicher, dass Schema und diese Dokumentation zum Code passen.

| Datei | Inhalt |
|---|---|
| `README.md` | Grundlagen: Anmeldung, Konventionen, Fehler, Rechte, Versionierung |
| [endpunkte.md](endpunkte.md) | Alle Endpunkte mit Rechten, Parametern, Antworten und Fehlern |
| [modelle.md](modelle.md) | Alle Felder aller Anfrage- und Antwortmodelle und alle Aufzählungen |
| [ablaeufe.md](ablaeufe.md) | Abläufe für die App: Server hinzufügen, Anmeldung in der Demo, Einstieg, Offline-Abgleich, Offline-Mappe, Import-Assistent, Bestandsimport, forScore-Abgleich, QR-Code scannen |
| [openapi-v1.json](openapi-v1.json) | Maschinenlesbares Schema (`make api-schema`) |

## Basisadresse

`<BASE_URL>/api/v1`, wobei `BASE_URL` die öffentliche Adresse der Installation ist, zum Beispiel `https://noten.example.org`. Die Pfade in dieser Dokumentation beginnen immer mit `/api/v1`.

Der Kurzname einer Gruppe (`slug`) ist änderbar (#830, Funktion `group_slug_redirects` in `GET /server`). Ein alter Kurzname antwortet für Benutzer mit Zugriff auf die Gruppe mit `302` (`GET`, `HEAD`) bzw. `307` (andere Methoden) auf denselben Pfad mit dem neuen. Clients folgen Weiterleitungen und laden danach die Gruppenliste (`GET /me`) neu, um den neuen Kurznamen zu speichern.

Ist `OIDC_API_AUDIENCE` auf dem Server nicht gesetzt, ist die API abgeschaltet und **jede** Route unter `/api/v1` antwortet mit `404`.

## Anmeldung

Die App ist ein eigener, öffentlicher OIDC-Client beim Identitätsanbieter (PocketID): Authorization Code Flow mit PKCE, zum Beispiel über `ASWebAuthenticationSession`. Den Client legt der Betreiber an, siehe [API anmelden](../api-anmelden.md). Jeder Aufruf trägt das Access-Token:

```
Authorization: Bearer <access_token>
```

Tutti prüft das Token selbst:

- Signatur über die Schlüssel des Anbieters (`jwks_uri` der Discovery), zugelassen sind RS256, RS384, RS512, PS256, ES256, ES384 und EdDSA
- `iss` ist `OIDC_API_ISSUER`, leer der Aussteller `OIDC_ISSUER`, `aud` ist `OIDC_API_AUDIENCE`
- `exp` ist nicht überschritten (30 Sekunden Toleranz), `sub` ist vorhanden

Der Claim `groups` des Tokens (je nach Anbieter und Einstellung `OIDC_GROUPS_CLAIM` ein anderer Claim, bei Entra z. B. `roles`) entscheidet nur über zwei Dinge: ob der Benutzer App-Admin ist (`is_admin`, Gruppen aus `OIDC_ADMIN_GROUPS`) und ob er sich überhaupt anmelden darf (`OIDC_REQUIRED_GROUPS`, sonst `401`). **Mitgliedschaften und Rollen in Gruppen vergibt der Anbieter nicht:** Sie liegen in der App: Der Vorstand der Gruppe nimmt Mitglieder im Web auf (Verwaltung → Mitglieder, Abschnitt „Angemeldet, aber nicht in der Gruppe“) und vergibt ihre Rollen. Die API hat dafür keinen Endpunkt. Gruppen im Token wie `tutti-<slug>` oder `tutti-<slug>-editor` geben nichts. Fehlt der Claim im Token, fragt der Server den Userinfo-Endpunkt des Anbieters mit demselben Token und merkt sich die Antwort eine Minute. Fehlt er auch dort, gilt der Benutzer als „in keiner Gruppe“ (kein App-Admin, bei gesetztem `OIDC_REQUIRED_GROUPS` abgewiesen). Fehlen E-Mail-Adresse oder Name im Token und kommt auch vom Userinfo-Endpunkt keine Antwort, bleiben die gespeicherten Angaben des Benutzers unverändert. Eine geänderte Admin-Gruppe wirkt spätestens nach Ablauf des Tokens, bei Userinfo nach einer Minute. Das gilt für Anfragen mit diesem Token. Im Browser und im Kalender-Abo zählt, was die letzte Anmeldung im Browser ergeben hat: Ein Token gibt dieses Recht dort nie. Nennt es die Gruppen und ist keine Admin-Gruppe dabei (auch eine leere Liste), nimmt es das Recht dort weg. Fehlt der Claim ganz, bleibt es dort, wie es war. Rechte in einer Gruppe, die ein Besitzer ändert, wirken sofort.

**Demo-Installationen:** Mit `DEMO_MODE` nennt `GET /api/v1/server` in `features` den Wert `demo`. Die App holt dann ohne Identitätsanbieter über `GET /api/v1/demo/users` und `POST /api/v1/demo/token` einen Demo-Token (HS256, Aussteller `<BASE_URL>/demo`, Audience `tutti-demo`, Subject `demo:<key>`, 12 Stunden, kein Refresh) und sendet ihn wie jedes Token als Bearer. Alle Routen nehmen ihn nur im Demo-Modus an, sonst `401`, ebenso für einen Benutzer, den es nicht gibt. Die beiden Demo-Endpunkte antworten ohne `DEMO_MODE` mit `404`. Siehe [Anmeldung in der Demo](ablaeufe.md#anmeldung-in-der-demo).

Es gibt keine Cookies, keinen CSRF-Schutz und keine eigenen Passwörter oder Tokens. Ein Sitzungs-Cookie der Weboberfläche öffnet die API nie.

Beim ersten Aufruf mit einem Token legt der Server den Benutzer an, wie bei der ersten Anmeldung im Web.

Aussteller, Client-ID und Audience sind je Installation verschieden. Die App liest sie ohne Anmeldung aus `GET /api/v1/server` (siehe [Server hinzufügen und anmelden](ablaeufe.md#server-hinzufügen-und-anmelden)), kein Wert davon steht fest in der App. Das ist neben den Demo-Endpunkten (`/demo/users`, `/demo/token`, nur mit `DEMO_MODE`) der einzige Endpunkt ohne Token.

## Rechte

Innerhalb einer Gruppe entscheiden **Berechtigungen** (zum Beispiel `noten.schreiben`). Eine Gruppe bündelt sie in Rollen, die Berechtigungen aller Rollen eines Mitglieds addieren sich. Jede Gruppe hat die Standardrollen Mitglied (`member`), Vorstand (`board`), Ausschuss (`committee`), Notenwart (`editor`), Inventarwart (`inventar`), Organisation (`organisation`), Mitgliederwart (`mitglieder`), Kassier (`kassier`) und Kassenprüfer (`kassenpruefer`), dazu eigene Rollen, die die Besitzer der Gruppe pflegen. Welche Berechtigungen der Benutzer hat, steht in `GET /api/v1/me` (je Gruppe `permissions`, dazu `role` als Zusammenfassung und `is_admin`). Die folgende Tabelle zeigt die Standardrollen und den App-Admin.

| Stufe | Bedeutung |
|---|---|
| Mitglied (`member`) | Liest alles in seiner Gruppe, schreibt Kommentare, lädt seine Mappe, hakt eigene Aufgaben im Modul Organisation ab (`organisation.eigene`) |
| Vorstand (`board`) | Führt die Gruppe und darf alles: alle Berechtigungen des Kerns (Einstellungen, Mitglieder, Rollen) und aller Module |
| Ausschuss (`committee`) | Alle Berechtigungen aller Module, auch künftiger (in `mitglieder` nur `mitglieder.lesen`, in `buchhaltung` nur `buchhaltung.auslagen`), aber keine des Kerns (`gruppe.*`): Einstellungen samt Gruppendesign, Mitglieder, Rollen, „Instrumente & Stimmen“, Statistik, Verbrauch und die Unterschriftszeilen der Leihbedingungen antworten mit `403` |
| Notenwart (`editor`) | Alle Berechtigungen der Module `noten` und `import`: Notensätze, Stimmen, Setlists, Importe verwalten, Noten ausleihen (`noten.ausleihen`), Protokoll und Kaufdaten sehen |
| Inventarwart (`inventar`) | Alle Berechtigungen des Moduls `inventar` |
| Organisation (`organisation`) | Alle Berechtigungen des Moduls `organisation`, dazu `buchhaltung.budget` |
| Mitgliederwart (`mitglieder`) | Alle Berechtigungen des Moduls `mitglieder` außer `mitglieder.beitraege` |
| Kassier (`kassier`) | Alle Berechtigungen des Moduls `buchhaltung` außer `buchhaltung.pruefen`, dazu `mitglieder.lesen` und `mitglieder.beitraege` |
| Kassenprüfer (`kassenpruefer`) | `buchhaltung.lesen` und `buchhaltung.pruefen` |
| App-Admin (`is_admin`) | Hält **jede Berechtigung in jeder Gruppe der Instanz**, auch ohne Mitgliedschaft. Dazu kommt Globales außerhalb der API (Gruppen anlegen, Instrumentenliste) |

Die Berechtigungen der Rollen addieren sich. Die Standardrollen leitet der Server aus dem Katalog ab, ein neues Modul ergänzt sie in allen Gruppen. Der Wert `role` in `GET /me` fasst nur zusammen (`editor` bei Rolle Notenwart, sonst `member`), entscheidend sind die `permissions`.

Jede Anfrage unter `/api/v1/g/{slug}/…` wird gegen die Mitgliedschaft des Benutzers in genau dieser Gruppe geprüft. Es gilt:

- Wer nicht Mitglied ist, bekommt `404`. Eine Gruppe, die es für den Benutzer nicht gibt, ist von einer unbekannten nicht zu unterscheiden. **Ausnahme App-Admin:** Er kommt in jeder Gruppe der Instanz (außer in Konten im Zustand `deletion`) mit allen Berechtigungen durch, auch ohne Mitgliedschaft. Ohne Mitgliedschaft hat er keine eigenen Instrumente, Mappe und Stimmen sind für ihn deshalb leer.
- Ein Objekt (Notensatz, Setlist, Datei …) einer anderen Gruppe in einem Pfad der eigenen Gruppe ergibt ebenfalls `404`.
- Reicht die Rolle nicht, antwortet der Server mit `403`.
- Hat die Gruppe das Modul des Endpunkts ausgeschaltet, antwortet der Server mit `404`, als gäbe es ihn nicht. Welche Module eine Gruppe nutzt, steht in `GET /api/v1/me`.

## Module

Der Funktionsumfang einer Gruppe besteht aus Modulen, die der Notenwart einschaltet. `GET /api/v1/me` nennt je Gruppe die eingeschalteten Module (`modules[].key`). Die App baut ihre Navigation daraus.

| Modul (`key`) | Endpunkte |
|---|---|
| Kern | `/server`, `/me`, `/me/avatar`, `/ping`, `/links/{code}…` (Kurzlinks, 404 ohne Modul der Art), `/labels/layouts`, `/accounts…`, `/g/{slug}/ping`, `/g/{slug}/loans…` (Ausleihen, 404 ohne ausleihendes Modul), `/g/{slug}/accounting-status` (Stand von Käufen in der Buchhaltung, 404 ohne Modul der Art), `/g/{slug}/permissions`, `/g/{slug}/roles…`, `/g/{slug}/members…` |
| `noten` | `/g/{slug}/scores…` (mit Etiketten `…/labels`, Protokoll `…/events` und Beleg `…/receipt`), `/g/{slug}/pieces/suggest`, `/g/{slug}/setlists…`, `/g/{slug}/folder…`, `/g/{slug}/stock-import`, `/g/{slug}/sync` |
| `import` | `/g/{slug}/imports…` |
| `inventar` | `/g/{slug}/inventory/items…` (Gegenstände), `/g/{slug}/inventory/categories…` (Bereiche und Kategorien), `/g/{slug}/inventory/shares…` (Freigaben an andere Gruppen des Kontos), `/g/{slug}/inventory/import…` (Import aus einer Arbeitsmappe), `/g/{slug}/inventory/loans…` (Ausgaben, auch `loans/batch` für mehrere Gegenstände auf einmal), `/g/{slug}/inventory/maintenance…` (Wartung, Reparaturen, Prüfungen), `/g/{slug}/inventory/mine` (Meine Ausrüstung: die an einen selbst ausgegebenen Gegenstände). Berechtigungen `inventar.lesen`, `inventar.schreiben`, `inventar.ausgeben`, `inventar.freigeben`, `inventar.eigene` (braucht nicht `inventar.lesen`, für die Rolle Mitglied standardmäßig aus; in `/g/{slug}/permissions` sichtbar, wenn die Gruppe das Modul eingeschaltet hat) |
| `organisation` | `/g/{slug}/organisation…` (Projekte und Veranstaltungen unter `…/organisation/projects…`, Arbeitspakete und Aufgaben folgen). Berechtigungen `organisation.lesen`, `organisation.schreiben`, `organisation.vorlagen`, `organisation.feedback` (Feedback zu Projekten auswerten, zusammenführen und in Vorlagen übernehmen, Rollen Organisation und Vorstand; erfassen darf, wer `organisation.lesen` hat oder im Projekt eingeteilt ist, unter `…/organisation/projects/{project_id}/feedback…` und `…/organisation/feedback…`), `organisation.schichten` (Schichtplan einrichten und Helfer einteilen, Rollen Organisation und Vorstand, unter `…/organisation/projects/{project_id}/shift-plan…`, `…/shift-days…`, `…/shift-areas…`, `…/info-sheet…`, `…/info-sheets.pdf`, `…/shifts…`, `…/shift-assignments…` und `…/shift-roles…`; Lesen braucht nur `organisation.lesen`), `organisation.helfer` (Kontakte pflegen und deren Telefon, E-Mail und Notiz sehen; deckt auch die Helferkartei und die Anfragen an Helfer unter `…/organisation/helpers…`, `…/projects/{project_id}/requests…` und `…/helper-requests…`, jede Route braucht das Recht auch zum Lesen; ändert außerdem die Mitbringliste unter `…/projects/{project_id}/bring-list`, `…/bring-categories…` und `…/bring-pledges…`, die mit `organisation.lesen` lesbar ist), `organisation.kasse` (Kassen einrichten, alle sehen und wieder öffnen, Rollen Organisation und Vorstand, unter `…/organisation/projects/{project_id}/cash-registers`, `…/organisation/cash-registers…` und `…/cash-choices`, dazu die Getränke nach Verbrauch unter `…/organisation/projects/{project_id}/drinks…`, `…/drink-articles…` und `…/drink-deliveries…`; zählen und bestätigen darf auch, wer für eine Kasse zuständig ist), `organisation.eigene` (braucht nicht `organisation.lesen`); die Rolle Mitglied hat `organisation.lesen` und `organisation.eigene` |
| `ausschuss` | `/g/{slug}/committee…` (Modulinfo, Rubriken, Vorlagen, Besetzung, Sitzungen mit Tagesordnung, Satzung und Ordnungen unter `…/committee/bylaws` und Offline-Abgleich `GET /g/{slug}/committee/sync`). Berechtigungen `ausschuss.lesen`, `ausschuss.satzung` (Satzung und Ordnungen lesen, auch für „Mitglied“), `ausschuss.schreiben`, `ausschuss.freigeben`, `ausschuss.vertraulich`, `ausschuss.vorlagen`, `ausschuss.eigene` (eigene Aufgaben aus Sitzungen, auch ohne Leserecht; ebenfalls für „Mitglied“). Keine eigene Rolle, die Standardrolle Ausschuss und der Vorstand haben alle |
| `mitglieder` | `/g/{slug}/register` (Modulinfo der Mitgliederverwaltung, Offline-Abgleich der Kartei `GET /g/{slug}/register/sync`, Übersicht `…/register/upcoming`, Listen des Vorstands `…/register/lists/{list_kind}`) |
| `buchhaltung` | `/g/{slug}/accounting` (Modulinfo), `/g/{slug}/accounting/setup/…` (Einrichtung: Einstellungen, Umsatzsteuerstatus, Kontenplan, Kontengruppen, Geldkonten, Kostenstellen, Geschäftsjahre, Budget, wiederkehrende Buchungen, Bankregeln, Spendenbescheinigung), `/g/{slug}/accounting/overview` (Startseite: Zahlen und was zu tun ist), `/g/{slug}/accounting/search` (Suche über Buchungen, Belege und Spenden), `/g/{slug}/accounting/sync` (Offline-Abgleich für die App des Kassiers) und `…/my-expenses/sync` (eigene Auslagen), `/g/{slug}/accounting/reports/budget` (Plan und Ist), `…/reports/annual` (Kassenbericht) und `…/reports/spheres` (EÜR nach Bereichen), `/g/{slug}/accounting/entries` (Buchungen), `/g/{slug}/accounting/money-accounts/{money_account_id}/ledger` (Kontoblatt), `/g/{slug}/accounting/documents` (Belege), `/g/{slug}/accounting/bank`, `…/bank-transactions` und `…/bank-imports` (Bankabgleich, Umsätze, Kontoauszüge), `/g/{slug}/accounting/proposals` (Vorschläge aus Käufen), `/g/{slug}/accounting/my-expenses` (eigene Auslagen) und `…/my-expenses/drafts` (Entwürfe davon), `/g/{slug}/accounting/expenses` und `…/expense-payments` (Auslagen des Vereins, Zahlungsdateien), `/g/{slug}/accounting/donations`, `…/donors` und `…/donation-receipts` (Spenden, Spender, Zuwendungsbestätigungen), `/g/{slug}/accounting/locking`, `…/integrity` und `…/audit-log` (Festschreiben, Prüfung, Protokoll), `/g/{slug}/accounting/audits` (Kassenprüfung). Läuft in genau einer Gruppe des Kontos, der führenden (`PUT /accounts/{account_id}/modules/{key}/group`). Berechtigungen `buchhaltung.lesen`, `buchhaltung.buchen`, `buchhaltung.festschreiben`, `buchhaltung.einrichten`, `buchhaltung.pruefen`, `buchhaltung.budget`, `buchhaltung.freigeben` (zweite Freigabe großer Auslagen), `buchhaltung.auslagen` (eigene Auslagen, auch ohne Leserecht; in jeder Standardrolle) |
| Modul des Feldes | `/g/{slug}/suggest/{field}` (Vorschläge, `field` = `<modul>.<feld>`) |

## Konventionen

- **Format:** Anfragen und Antworten sind JSON (`application/json`, UTF-8), Dateien gehen als `multipart/form-data` hoch und kommen als Binärdaten herunter.
- **Namen:** Felder in `snake_case`. Aufzählungen sind kleingeschriebene Zeichenketten (siehe [modelle.md](modelle.md)). Ein Feld oder Filter mit einer Id endet auf `_id` (`status_id`, `duplicate_of_id`), eine Liste von Ids in einer Anfrage auf `_ids` (`topic_ids`, `replaces_ids`, als Filter wiederholt wie `pledge_ids`). `starts_on` und `ends_on` sind Beginn und Ende (eines Zeitraums, einer Veranstaltung, eines Filters), `valid_from` und `valid_to` sagen, von wann bis wann etwas gilt. Der Platz in einer Reihenfolge heißt `position`. Freitext zu einem Eintrag heißt `note`, nur in der Mitgliederkartei `remark`. Der Suchbegriff heißt `q` (#1275, #1285). Anders heißen ein Stichtag, weil er kein Zeitraum ist (`on` in der Mitgliederkartei, `day` bei Satzung und Drucken, `cutoff` bei Wahlen und Ehrungen), und zwei Namen für mehrere Ids: `id` für die ausgewählten Gegenstände in `GET /g/{slug}/inventory/export` (lässt sich wiederholen) und `retired` in der Antwort auf das Aussondern nach einer Inventur.
- **IDs:** UUIDs als Zeichenkette (`3fa85f64-5717-4562-b3fc-2c963f66afa6`).
- **Zeiten:** Ein Zeitpunkt (`…_at`) ist `date-time` nach ISO 8601 mit Zeitzone (UTC), ein Tag (`…_on`) `date` als `JJJJ-MM-TT`, eine Uhrzeit (`…_time`) Text `HH:MM` mit zwei Ziffern je Teil und ohne Sekunden, in Ortszeit des Vereins.
- **Beträge und andere Dezimalzahlen:** immer Text mit Punkt (`"12.50"`), in Anfragen wie in Antworten, seit #1275 ohne Ausnahme: auch Anteile, Millimeter, Jahre und die Werte der Diagramme. Eine JSON-Zahl in einer Antwort ist immer ganz. Eine JSON-Zahl (`12.5`) lehnt der Server mit `422` ab, sie ginge auf dem Weg durch Gleitkommazahlen.
- **Jahr eines Tages:** Einen neu eingegebenen Tag nimmt der Server vom 01.01.1900 bis 100 Jahre nach heute an, sonst ist es `422` am Feld (`0026` statt `2026`). Felder für Ereignisse, die lange her sein können (Geburtstag, Zeiträume und Ehrungen eines Mitglieds, Sitzungen und Wahlen, Amtszeiten, Satzungen, Kaufdatum), nehmen Tage ab dem Jahr 1000. Welche Regel gilt, steht in der Beschreibung des Felds in [openapi-v1.json](openapi-v1.json). Ein Tag, den das Objekt schon hat, darf unverändert zurückkommen, und Filter in Listen kennen die Grenze nicht.
- **Feste Werte und Grenzen:** [openapi-v1.json](openapi-v1.json) nennt für jede Eingabe, was der Server annimmt (#1233): Felder mit festen Werten als `enum`, Texte mit `maxLength`, Listen mit `maxItems`, Zahlen mit `maximum`. Texte zählt der Server ohne Leerzeichen am Rand. Mehr ist `422` am Feld, außer das Objekt hat den Wert schon und er kommt unverändert zurück. Wo die Werte je Verein verschieden sind (Einheiten, Prüfarten, eigene Felder), bleibt es Text, die Beschreibung nennt die Liste. Wo ein Feld einer Antwort feste Werte hat, aber im Schema nur Text ist, nennt die Beschreibung sie. **Aufzählungen dürfen mit jedem Release wachsen**, auch solche mit `enum` und auch innerhalb von v1: Die App braucht für jede einen Auffangwert und zeigt einen unbekannten Wert als Text, statt die ganze Antwort zu verwerfen.
- **Dauern:** immer ganze Sekunden (`duration_seconds`), höchstens 59999 (999:59 Minuten).
- **Leere Werte:** In einer Antwort sind alle Felder immer da (im Schema `required`, #1275). Nur Modelle, die eine App auch sendet (etwa die Teile einer Projektvorlage), behalten im Schema ihre Vorgaben. Ein nicht vorhandener Wert ist `null`, nie ein leerer Text. In Anfragen gelten leere oder nur aus Leerzeichen bestehende Texte als `null`.
- **Ändern (`PATCH`):** Ein weggelassenes Feld bleibt, `null` leert es. Ein Feld, das immer einen Wert hat (im Schema ohne `null`), darf fehlen, `null` und leerer Text sind dort `422`.
- **Unbekannte Felder:** Eine Anfrage mit einem Feld, das der Server nicht kennt, ist `422` und ändert nichts. In Antworten muss die App unbekannte Felder dagegen ignorieren (siehe [Versionierung](#versionierung)). Einen Query-Parameter, den der Server nicht kennt, übergeht er ohne Fehler: Ein falsch geschriebener Filter liefert die ungefilterte Liste.
- **Texte:** Vor und nach Texten werden Leerzeichen entfernt. Meldungen des Servers sind für Menschen gedacht und kommen in der Sprache der Anfrage (siehe [Sprache](#sprache)), die App zeigt sie an, wertet sie aber nicht aus. Maßgeblich ist der Statuscode.
- **Sortierung:** Listen nennen ihre Reihenfolge beim Endpunkt. Wo Texte sortiert werden, gilt deutsche Sortierung (Umlaute wie ihre Grundbuchstaben).
- **Seiten:** Listen, die mit den Jahren wachsen, kommen seitenweise, immer in derselben Form: `items` (die Einträge), `total` (Zahl aller Treffer), `page` und `per_page`. Die Anfrage nennt `page` (ab 1, Standard 1) und `per_page` (1 bis 200, Standard 50), andere Werte sind `422`. Eine Seite hinter der letzten hat leere `items`, die App liest also, bis `page × per_page` mindestens `total` ist. Beim Endpunkt steht dann „Seiten“. Listen, die ein Objekt oder die Einrichtung des Vereins begrenzt (Stimmen eines Satzes, Rubriken, Rollen), kommen vollständig als einfache Liste. `GET /g/{slug}/accounting/audits` hat ebenfalls keine Seiten: Dort steht nur ein Eintrag je Geschäftsjahr und Prüfung. Die Offline-Abgleiche blättern stattdessen mit `since` und `cursor`.
- **Zwischenspeicher:** PDFs kommen mit `Cache-Control: private, no-cache`, Profilbilder und die persönlichen Listen ohne Offline-Abgleich (`GET …/mine/tasks`, `…/mine/blocks`, `…/organisation/mine`, `…/committee/mine/tasks`, `…/committee/mine/signatures`, `…/inventory/mine`) mit `ETag` (bedingter Abruf mit `If-None-Match` ergibt `304`).
- **Größen:** Ein Upload darf höchstens `MAX_UPLOAD_MB` (Standard 100) groß sein, nur beim Kontoimport darf ein App-Admin bis zu 4 GB schicken. Größere Anfragen bricht der Server schon beim Empfang mit `413` ab.
- **Ratenbegrenzung:** Der Server begrenzt die API je Nutzer, Standard 1200 Anfragen je Minute. Darüber antwortet er mit `429`, `Retry-After` nennt die Sekunden bis zum nächsten Versuch (siehe [Fehler](#fehler)). Betreiber schalten die Grenzen mit `RATE_LIMITS_ENABLED` ab oder ändern sie mit `RATE_LIMITS`, siehe [Konfiguration](../konfiguration.md).

## Sprache

Oberfläche und API sprechen Deutsch (`de`) und Englisch (`en`). Welche Sprachen der Server anbietet und welche er ohne Wunsch der Anfrage nimmt, steht in `languages` und `default_language` von [`GET /server`](endpunkte.md#get-apiv1server) (`DEFAULT_LANGUAGE`).

- **Anfrage:** `Accept-Language` bestimmt die Sprache (`de` oder `en`, auch mit Gewichtung wie `en;q=0.8`). Fehlt der Header oder nennt er nur andere Sprachen, gilt `default_language`. Das Cookie `tutti_language` und die Sprache am Benutzer (`language` in `GET /me`, änderbar mit `PATCH /me`) gelten nur für die Web-Oberfläche, die API ignoriert sie.
- **Antwort:** Jede Antwort trägt `Content-Language` mit der gewählten Sprache und `Vary: Accept-Language`.
- **Übersetzt:** Fehlermeldungen (`message`, `error`) und angezeigte Beschriftungen (`label`, `kind_label`, `description` und ähnliche Felder). Schlüssel, `code`-Werte (z. B. `quota_exceeded`) und Aufzählungswerte sind in jeder Sprache gleich.
- **Nicht übersetzt:** Gespeicherte Daten wie Namen, Titel, Notizen und Standardwerte wie Rollennamen bleiben, wie sie angelegt wurden.

## Schreiben ohne doppelte Einträge

Geht eine Antwort im Funkloch verloren, weiß die App nicht, ob der Server ihre Änderung gespeichert hat. Mit dem Header `Idempotency-Key` darf sie jede schreibende Anfrage (`POST`, `PUT`, `PATCH`, `DELETE`) noch einmal senden, der Server führt sie nur einmal aus (#1061, Funktion `idempotency_keys` in `GET /server`).

- **Schlüssel:** Die App erzeugt je Änderung einen eigenen zufälligen Wert (am besten eine UUID, höchstens 128 druckbare ASCII-Zeichen) und speichert ihn mit der Anfrage, bevor sie sendet. Beim Wiederholen sendet sie denselben Schlüssel mit derselben Anfrage. Der Header ist freiwillig, ohne ihn bleibt alles wie bisher.
- **Wiederholung:** Hat die erste Anfrage geklappt, kommt ihre Antwort noch einmal, mit demselben Status und `Idempotency-Replayed: true`. Der Server ändert nichts mehr. Die Antwort zeigt den Stand von damals.
- **Dauer:** Der Server merkt sich den Schlüssel 7 Tage, je Benutzer. Danach gilt die Anfrage als neu.
- **Abgelehnt:** Nach einer Antwort mit `4xx` ist der Schlüssel wieder frei, es wurde nichts gespeichert. Die App darf die berichtigte Anfrage mit demselben oder einem neuen Schlüssel senden.
- **Nach `5xx` oder ohne Antwort:** Dieselbe Anfrage mit demselben Schlüssel wiederholen.
- **Rechte:** Wer die Gruppe inzwischen verlassen hat, bekommt `404` statt der gespeicherten Antwort. Einzelne Rechte prüft der Server beim Wiederholen nicht noch einmal: Die Antwort ging schon einmal an denselben Benutzer, und ausgeführt wird nichts.

| Status | `code` | Bedeutung und was die App tut |
|---|---|---|
| `409` | `request_in_progress` | Die erste Anfrage läuft noch. `Retry-After` Sekunden warten und wiederholen |
| `409` | `request_already_done` | Die Anfrage ist angekommen, ihre Antwort gibt es nicht mehr (der Server wurde mittendrin beendet, oder sie war eine Datei oder größer als 1 MB). Nicht wiederholen, den Stand neu laden |
| `422` | `idempotency_key_reused` | Der Schlüssel gehört zu einer anderen Anfrage (Methode, Adresse oder Inhalt weichen ab). Ein Fehler der App |
| `422` | `idempotency_key_invalid` | Leerer oder zu langer Schlüssel oder andere Zeichen als druckbare ASCII-Zeichen |

Die Felder `client_id` einzelner Endpunkte (Auslagen, Kasse, Rückmeldungen) gelten weiter, beides geht zusammen.

## Fehler

Jeder Fehler (Status 400 und höher) kommt als JSON in derselben Form ([ErrorOut](modelle.md#errorout), #1111):

```json
{"detail": {"code": "already_exists", "message": "Diese Archivnummer ist in der Gruppe schon vergeben.", "errors": []}}
```

- **`code`:** Danach handelt die App. Einen unbekannten Code behandelt sie wie den Status, es können neue dazukommen.
- **`message`:** Text zum Anzeigen, in der Sprache der Anfrage. Was die Formatprüfung ablehnt (falscher Typ, fehlendes Feld), beschreibt `errors` auf Englisch, die App zeigt dafür besser einen eigenen Text am Feld.
- **`errors`:** die abgelehnten Felder der Anfrage als Liste aus `field` und `message`, leer, wenn es um kein einzelnes Feld geht. `field` ist der Name des Feldes oder Parameters, in Listen und Objekten der Weg dorthin (`entries.2.title`). Ist der Body selbst eine Liste, beginnt der Weg mit der Stelle (`1.url`):

```json
{"detail": {"code": "invalid", "message": "Die Eingabe ist ungültig.", "errors": [{"field": "title", "message": "Field required"}]}}
```

Einige Codes bringen weitere Schlüssel in `detail` mit, sie stehen unten und beim Endpunkt. Eine Eingabe, die nicht passt, ist immer `422`. Steht nicht die Anfrage, sondern der Zustand im Weg, ist es immer `409` mit einem dieser Codes, oder mit `conflict`, wenn es für die App nichts zu unterscheiden gibt:

| `code` | Status | Bedeutung |
|---|---|---|
| `version_conflict` | 409 | Jemand hat das Objekt seit dem Lesen geändert. Neu laden, beide Stände zusammenführen, noch einmal senden. Am Tagesordnungspunkt kommen `current` (Stand auf dem Server) und `submitted` (gesendete Felder) mit |
| `already_exists` | 409 | Name, Nummer oder Verknüpfung ist schon vergeben, dieselbe Datei ist schon da |
| `possible_duplicate` | 409 | Es gibt schon eine Person mit gleichem Namen und Geburtsdatum. `duplicates` nennt die Treffer (`id`, `member_number`, `name`), `confirm_duplicate` legt trotzdem an |
| `already_done` | 409 | Der Schritt ist schon geschehen (gebucht, storniert, unterschrieben, bestätigt). Beim Bestätigen eines Imports `404`, den Auftrag gibt es dann nicht mehr |
| `already_lent` | 409 | Der Gegenstand oder Notensatz ist ausgegeben, erst zurücknehmen |
| `reserved` | 409 | Ein Projekt hat das Objekt im Zeitraum vorgemerkt |
| `in_use` | 409 | Anderes hängt daran (letzter Typ, belegtes Konto, zugewiesene Rolle). Archivieren oder zuerst lösen |
| `archived` | 409 | Der gewählte Eintrag ist archiviert |
| `closed` | 409 | Abgeschlossen und nicht mehr zu ändern (gespielte Setlist, Protokoll, Geschäftsjahr, festgeschriebene Buchung, gesperrtes Konto, Beitragslauf, bearbeitete Notenanfrage) |
| `managed` | 409 | Verwaltet Tutti selbst: Standardrolle oder Mitgliedschaft aus der Mitgliederverwaltung |
| `last_owner` | 409 | Gruppe oder Konto braucht mindestens einen Besitzer |
| `running` | 409 | Ein Import, Export oder eine Inventur läuft noch. Später noch einmal |
| `failed` | 409 | Der Import ist gescheitert, sein `error` sagt warum. Nicht wiederholen, die Datei neu hochladen |
| `limit_reached` | 409 | Eine feste Obergrenze ist erreicht |
| `quota_exceeded` | 409 | Das Kontingent des Kontos ist voll: `metric` (z. B. `storage`), `limit`, `used`. Nur Platz schaffen oder ein größeres Kontingent hilft |
| `open_loans` | 409 | Das Mitglied hat noch Ausleihen: `total`, `phrase`. `confirm` entfernt es trotzdem |
| `nothing_open` | 409 | Die Person hat nichts ausgeliehen |
| `nothing_to_download` | 409 | Die Mappe hat keine Stimme für dieses Mitglied, keine der gewählten Notenanfragen hat eine PDF, oder der Beitragslauf hat keine Datei für die Bank |
| `terms_changed` | 409 | Die Leihbedingungen haben sich seit dem Lesen geändert |
| `too_many_reports` | 409 | Zu viele offene Meldungen des Mitglieds oder Fotos zu diesem Gegenstand |
| `client_id_taken` | 409 | Die `client_id` gehört zu einem anderen Eintrag |
| `ambiguous` | 409 | Mehrere Partnergruppen haben einen Gegenstand mit dieser Nummer |
| `no_year` | 409 | Die Buchhaltung hat noch kein Geschäftsjahr |
| `module_off` | 409 | Keine Gruppe des Vereins hat das nötige Modul an |
| `data_locked` | 409 | Dem Server fehlt `DATA_ENCRYPTION_KEY`, Bankdaten sind gesperrt |
| `creditor_id_changed` | 409 | Die Gläubiger-ID hat sich seit dem letzten Einzug mit einem der Mandate geändert. `confirm_creditor_id` schließt den Beitragslauf trotzdem ab |
| `collection_ahead` | 409 | Der Tag des Einzugs kommt erst noch. `confirm_refused` trägt die Rücklastschrift trotzdem ein, wenn die Bank sie abgelehnt hat |
| `collection_due` | 409 | Der Tag des Einzugs ist erreicht. `confirm_not_collected` nimmt den Beitragslauf trotzdem zurück, wenn die Bank nichts eingezogen hat |
| `file_damaged` | 409 | Eine gespeicherte Datei fehlt oder wurde verändert |
| `mail_not_configured` | 409 | Der Server verschickt keine E-Mails |
| `request_in_progress` | 409 | Dieselbe Anfrage läuft noch, siehe `Idempotency-Key` |
| `request_already_done` | 409 | Dieselbe Anfrage wurde schon ausgeführt, die Antwort lässt sich nicht wiederholen |
| `idempotency_key_reused` | 422 | Der Schlüssel gehört zu einer anderen Anfrage |
| `idempotency_key_invalid` | 422 | Der Schlüssel hat eine unzulässige Form |
| `cursor_expired` | 410 | Der Cursor eines Abgleichs ist zu alt oder unbekannt, Rechte oder Instrumente haben sich geändert, oder ein Update des Servers hat ein Feld ergänzt. Vollständig abgleichen |

Ohne eigenen Code steht der des Status da: `unauthorized` (401), `forbidden` (403), `not_found` (404), `method_not_allowed` (405), `conflict` (409), `gone` (410), `too_large` (413), `range_not_satisfiable` (416), `invalid` (422), `too_many_requests` (429), `server_error` (500), `upstream_failed` (502), `unavailable` (503), sonst `error`.

| Status | Bedeutung |
|---|---|
| `401` | Kein, ein ungültiges, abgelaufenes oder falsch adressiertes Token. Die Antwort trägt `WWW-Authenticate: Bearer`. Die App holt ein neues Token und wiederholt den Aufruf einmal |
| `403` | Die Rolle in der Gruppe reicht nicht (zum Beispiel Mitglied bei einer Notenwart-Route), oder man darf ein fremdes Objekt nicht löschen |
| `404` | Gibt es nicht **oder** darf nicht gesehen werden (fremde Gruppe, fremdes Objekt, ausgeschaltetes Modul, abgeschaltete API) |
| `409` | Der Zustand erlaubt das nicht, `code` sagt warum (Tabelle oben) |
| `410` | Nur die Abgleiche: Der Cursor gilt nicht mehr (`cursor_expired`): Er ist zu alt, unbekannt oder von einem anderen Mitglied, die eigenen Rechte oder Instrumente haben sich geändert, oder ein Update des Servers hat ein Feld ergänzt, das für alle Einträge gebraucht wird. Die App gleicht dann vollständig ab |
| `413` | Die Anfrage ist größer als `MAX_UPLOAD_MB` (Kontoimport durch einen App-Admin: 4 GB) |
| `422` | Die Eingabe ist ungültig: falscher Typ, fehlendes Feld, ein Wert gegen eine Regel, eine unlesbare Datei oder ein Zeichen, das sich nicht speichern lässt (NUL) |
| `429` | Zu viele Anfragen in kurzer Zeit (Standard 1200 je Minute und Nutzer, Uploads 300 je Stunde, Kurzlinks `/links/…` 120 je Minute, Etiketten, Leihscheine mit Rücknahmebelegen und Inventar-Export je 30 je Minute, Meldungen von Schaden oder Verlust 10 je Tag, Ausschuss-PDFs 30 je Minute, Versand an den Ausschuss 10 je Stunde). `Retry-After` nennt die Sekunden bis zum nächsten Versuch. Die App wartet so lange und wiederholt dann, sonstige Downloads sind nie begrenzt |
| `503` | Jede Route mit Bearer-Token: Der Server braucht den Identitätsanbieter, um das Token zu prüfen, und erreicht ihn gerade nicht (der Schlüssel des Tokens ist unbekannt oder älter als 24 Stunden, oder die Gruppen stehen nur im Userinfo-Endpunkt und der ist nicht erreichbar oder überlastet). `message` ist „Der Anmeldedienst ist gerade nicht erreichbar. Bitte versuche es gleich noch einmal.“, der Header `Retry-After: 30` nennt die Sekunden bis zum nächsten Versuch. Das Token ist nicht ungültig: Die App **verwirft es nicht**, meldet nicht ab und holt kein neues, sondern wartet `Retry-After` und wiederholt den Aufruf mit demselben Token. Früher kam in diesen Fällen `401` „Token ungültig.“, `401` heißt weiter, dass das Token wirklich nicht gilt. Jede Route: Die Datenbank des Servers ist kurz nicht erreichbar oder nur lesbar, etwa während sie auf ein Replikat umschaltet. `message` ist „Die Datenbank ist gerade nicht erreichbar. Bitte in ein paar Sekunden noch einmal versuchen.“, `Retry-After: 5`. Lesende Aufrufe (`GET`, `HEAD`) hat der Server dann schon einmal selbst wiederholt. Ein schreibender Aufruf kann vor dem Abbruch gespeichert worden sein: Mit `Idempotency-Key` wiederholt die App ihn einfach (siehe [Schreiben ohne doppelte Einträge](#schreiben-ohne-doppelte-einträge)). Ohne Schlüssel liest sie den Stand neu (oder sendet die Änderung nur, wenn sie doppelt keinen Schaden anrichtet), bevor sie ihn wiederholt |

`5xx` heißt, der Server hat ein Problem. Die App versucht es später wieder, ändert aber nichts an ihrem Zustand.

## Schema für erzeugte Clients

[`openapi-v1.json`](openapi-v1.json) ist dafür gemacht, daraus den Client einer App zu erzeugen:

- **Namen:** `operationId` ist `<bereich>_<funktion>` (`noten_get_setlist_detail`), eindeutig und Teil des Vertrags. Der Generator macht daraus den Namen der Methode. Hochgeladene Formulare heißen wie ihre Methode mit `_form`.
- **Dateien** stehen mit ihrem Medientyp und `format: binary` darin, Hochgeladenes mit beliebigem Typ als `*/*` (der Typ steht in `Content-Type`). Wo es `206` gibt, nimmt die Route `Range` an, wo es `304` gibt, `If-None-Match`.
- **Feste Werte** (Status, Art, Ergebnis) stehen als Aufzählung darin. Innerhalb von `v1` können Werte dazukommen, siehe „Versionierung“: Der Client braucht für jede Aufzählung einen Fall „unbekannt“ und darf an einem neuen Wert nicht scheitern.
- **Beschreibungen** nennen nach `Errors:`, wann eine Route ablehnt.
- `security: []` steht an den Routen, die ohne Token gehen (`/server`, `/demo/*`).
- `Accept-Language` gilt für jede Route und steht deshalb nicht einzeln im Schema.

## Versionierung

Der Pfad trägt die Version (`/api/v1`). **Innerhalb einer Version kommen nur Erweiterungen dazu**: neue Endpunkte, neue optionale Anfragefelder, neue Felder in Antworten, neue Werte in Aufzählungen. Die App muss deshalb unbekannte Felder in Antworten ignorieren und unbekannte Aufzählungswerte tolerieren.

Alles, was bestehende Clients bricht (Feld entfernen oder umbenennen, Typ ändern, ein neuer Pflichtparameter, eine geänderte Bedeutung), bekommt einen neuen Pfad `/api/v2`. `v1` bleibt dann eine Übergangszeit bestehen.

**Festgeschrieben seit dem 25.12.2026 (#1207), zuerst veröffentlicht mit dem nächsten Release danach.** Vorher änderte die Alpha-Phase auch Bestehendes, diese Änderungen stehen als „Brechende Änderung“ in [endpunkte.md](endpunkte.md). Ein Test vergleicht das Schema mit dem festgeschriebenen Stand ([`openapi-v1-released.json`](openapi-v1-released.json), ohne Beschreibungen; `make api-freeze` erneuert ihn vor jedem Release) und schlägt fehl, wenn eine Änderung eine installierte App bricht:

- eine Route, ein Parameter, ein Feld, ein Wert einer Aufzählung (auch in Antworten), ein Medientyp oder eine Erfolgsantwort fällt weg
- ein Typ, ein Modellname, eine `operationId` oder ein Standardwert ändert sich
- eine Angabe wird Pflicht, oder eine Grenze der Eingabe wird enger
- ein Feld einer Antwort kann neu fehlen oder `null` sein
- die Anmeldung ändert sich, oder ein Fehler enthält weniger als bisher

Was nicht im Schema steht, erkennt der Test nicht: eine geänderte Bedeutung, ein anderer `code` eines Fehlers, Header wie `Retry-After` und `ETag`. Dafür gilt die Regel genauso.

**Vorläufige Routen.** Neue Routen können veröffentlicht sein, bevor sie festgeschrieben werden. Sie dürfen sich bis dahin auch innerhalb von `v1` ändern, in [endpunkte.md](endpunkte.md) steht bei ihnen „Vorläufig“. Zurzeit sind es die fehlenden Noten (#1467): `GET /api/v1/g/{slug}/part-requests`, `POST /api/v1/g/{slug}/part-requests`, `POST /api/v1/g/{slug}/part-requests/status`, `GET /api/v1/g/{slug}/part-requests/print.pdf`, `DELETE /api/v1/g/{slug}/part-requests/{request_id}`, `GET /api/v1/g/{slug}/part-requests/mine`, `POST /api/v1/g/{slug}/part-requests/mine`, `DELETE /api/v1/g/{slug}/part-requests/mine/{request_id}`.

## Für die Pflege dieser Dokumentation

Wer die API ändert, ändert im selben Schritt:

1. Code und `make api-schema` (erzeugt `openapi-v1.json`), dann `uv run pytest -q tests/test_api_contract.py`: Bricht die Änderung eine installierte App?
2. [endpunkte.md](endpunkte.md): jeder Endpunkt als Abschnitt `### METHODE /pfad`
3. [modelle.md](modelle.md): jedes Modell als Abschnitt mit allen Feldern
4. [ablaeufe.md](ablaeufe.md), wenn sich ein Ablauf ändert

Der Test `tests/test_api_docs.py` schlägt fehl, wenn ein Endpunkt, ein Modell oder ein Feld in der Dokumentation fehlt.
