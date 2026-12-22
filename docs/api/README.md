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

Der Claim `groups` des Tokens (je nach Anbieter und Einstellung `OIDC_GROUPS_CLAIM` ein anderer Claim, bei Entra z. B. `roles`) entscheidet nur über zwei Dinge: ob der Benutzer App-Admin ist (`is_admin`, Gruppen aus `OIDC_ADMIN_GROUPS`) und ob er sich überhaupt anmelden darf (`OIDC_REQUIRED_GROUPS`, sonst `401`). **Mitgliedschaften und Rollen in Gruppen vergibt der Anbieter nicht:** Sie liegen in der App: Der Vorstand der Gruppe nimmt Mitglieder im Web auf (Verwaltung → Mitglieder, Abschnitt „Angemeldet, aber nicht in der Gruppe“) und vergibt ihre Rollen. Die API hat dafür keinen Endpunkt. Gruppen im Token wie `tutti-<slug>` oder `tutti-<slug>-editor` geben nichts. Fehlt der Claim im Token, fragt der Server den Userinfo-Endpunkt des Anbieters mit demselben Token und merkt sich die Antwort eine Minute. Fehlt er auch dort, gilt der Benutzer als „in keiner Gruppe“ (kein App-Admin, bei gesetztem `OIDC_REQUIRED_GROUPS` abgewiesen). Eine geänderte Admin-Gruppe wirkt spätestens nach Ablauf des Tokens, bei Userinfo nach einer Minute. Rechte in einer Gruppe, die ein Besitzer ändert, wirken sofort.

**Demo-Installationen:** Mit `DEMO_MODE` nennt `GET /api/v1/server` in `features` den Wert `demo`. Die App holt dann ohne Identitätsanbieter über `GET /api/v1/demo/users` und `POST /api/v1/demo/token` einen Demo-Token (HS256, Aussteller `<BASE_URL>/demo`, Audience `tutti-demo`, Subject `demo:<key>`, 12 Stunden, kein Refresh) und sendet ihn wie jedes Token als Bearer. Alle Routen nehmen ihn nur im Demo-Modus an, sonst `401`, ebenso für einen Benutzer, den es nicht gibt. Die beiden Demo-Endpunkte antworten ohne `DEMO_MODE` mit `404`. Siehe [Anmeldung in der Demo](ablaeufe.md#anmeldung-in-der-demo).

Es gibt keine Cookies, keinen CSRF-Schutz und keine eigenen Passwörter oder Tokens. Ein Sitzungs-Cookie der Weboberfläche öffnet die API nie.

Beim ersten Aufruf mit einem Token legt der Server den Benutzer an, wie bei der ersten Anmeldung im Web.

Aussteller, Client-ID und Audience sind je Installation verschieden. Die App liest sie ohne Anmeldung aus `GET /api/v1/server` (siehe [Server hinzufügen und anmelden](ablaeufe.md#server-hinzufügen-und-anmelden)), kein Wert davon steht fest in der App. Das ist neben den Demo-Endpunkten (`/demo/users`, `/demo/token`, nur mit `DEMO_MODE`) der einzige Endpunkt ohne Token.

## Rechte

Innerhalb einer Gruppe entscheiden **Berechtigungen** (zum Beispiel `noten.schreiben`). Eine Gruppe bündelt sie in Rollen, die Berechtigungen aller Rollen eines Mitglieds addieren sich. Jede Gruppe hat die Standardrollen Mitglied (`member`), Vorstand (`board`), Ausschuss (`committee`), Notenwart (`editor`), Inventarwart (`inventar`) und Organisation (`organisation`), dazu eigene Rollen, die die Besitzer der Gruppe pflegen. Welche Berechtigungen der Benutzer hat, steht in `GET /api/v1/me` (je Gruppe `permissions`, dazu `role` als Zusammenfassung und `is_admin`). Die folgende Tabelle zeigt die Standardrollen und den App-Admin.

| Stufe | Bedeutung |
|---|---|
| Mitglied (`member`) | Liest alles in seiner Gruppe, schreibt Kommentare, lädt seine Mappe, hakt eigene Aufgaben im Modul Organisation ab (`organisation.eigene`) |
| Vorstand (`board`) | Führt die Gruppe und darf alles: alle Berechtigungen des Kerns (Einstellungen, Mitglieder, Rollen) und aller Module |
| Ausschuss (`committee`) | Alle Berechtigungen aller Module, auch künftiger (in `mitglieder` nur `mitglieder.lesen`), aber keine des Kerns (`gruppe.*`): Einstellungen samt Gruppendesign, Mitglieder, Rollen, „Instrumente & Stimmen“, Statistik, Verbrauch und die Unterschriftszeilen der Leihbedingungen antworten mit `403` |
| Notenwart (`editor`) | Alle Berechtigungen der Module `noten` und `import`: Notensätze, Stimmen, Setlists, Importe verwalten, Noten ausleihen (`noten.ausleihen`), Protokoll und Kaufdaten sehen |
| Inventarwart (`inventar`) | Alle Berechtigungen des Moduls `inventar` |
| Organisation (`organisation`) | Alle Berechtigungen des Moduls `organisation` |
| Mitgliederwart (`mitglieder`) | Alle Berechtigungen des Moduls `mitglieder` außer `mitglieder.beitraege` |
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
| Kern | `/server`, `/me`, `/me/avatar`, `/ping`, `/links/{code}…` (Kurzlinks, 404 ohne Modul der Art), `/labels/layouts`, `/accounts…`, `/g/{slug}/ping`, `/g/{slug}/loans…` (Ausleihen, 404 ohne ausleihendes Modul), `/g/{slug}/permissions`, `/g/{slug}/roles…`, `/g/{slug}/members…` |
| `noten` | `/g/{slug}/scores…` (mit Etiketten `…/labels`, Protokoll `…/events` und Beleg `…/receipt`), `/g/{slug}/pieces/suggest`, `/g/{slug}/setlists…`, `/g/{slug}/folder…`, `/g/{slug}/stock-import`, `/g/{slug}/changes` |
| `import` | `/g/{slug}/imports…` |
| `inventar` | `/g/{slug}/inventory/items…` (Gegenstände), `/g/{slug}/inventory/categories…` (Bereiche und Kategorien), `/g/{slug}/inventory/shares…` (Freigaben an andere Gruppen des Kontos), `/g/{slug}/inventory/import…` (Import aus einer Arbeitsmappe), `/g/{slug}/inventory/loans…` (Ausgaben, auch `loans/batch` für mehrere Gegenstände auf einmal), `/g/{slug}/inventory/maintenance…` (Wartung, Reparaturen, Prüfungen), `/g/{slug}/inventory/mine` (Meine Ausrüstung: die an einen selbst ausgegebenen Gegenstände). Berechtigungen `inventar.lesen`, `inventar.schreiben`, `inventar.ausgeben`, `inventar.freigeben`, `inventar.eigene` (braucht nicht `inventar.lesen`, für die Rolle Mitglied standardmäßig aus; in `/g/{slug}/permissions` sichtbar, wenn die Gruppe das Modul eingeschaltet hat) |
| `organisation` | `/g/{slug}/organisation…` (Projekte und Veranstaltungen unter `…/organisation/projects…`, Arbeitspakete und Aufgaben folgen). Berechtigungen `organisation.lesen`, `organisation.schreiben`, `organisation.vorlagen`, `organisation.feedback` (Feedback zu Projekten auswerten, zusammenführen und in Vorlagen übernehmen, Rollen Organisation und Vorstand; erfassen darf, wer `organisation.lesen` hat oder im Projekt eingeteilt ist, unter `…/organisation/projects/{project_id}/feedback…` und `…/organisation/feedback…`), `organisation.schichten` (Schichtplan einrichten und Helfer einteilen, Rollen Organisation und Vorstand, unter `…/organisation/projects/{project_id}/shift-plan…`, `…/shift-days…`, `…/shift-areas…`, `…/info-sheet…`, `…/info-sheets.pdf`, `…/shifts…`, `…/shift-assignments…` und `…/shift-roles…`; Lesen braucht nur `organisation.lesen`), `organisation.helfer` (Kontakte pflegen und deren Telefon, E-Mail und Notiz sehen; deckt auch die Helferkartei und die Anfragen an Helfer unter `…/organisation/helpers…`, `…/projects/{project_id}/requests…` und `…/helper-requests…`, jede Route braucht das Recht auch zum Lesen; ändert außerdem die Mitbringliste unter `…/projects/{project_id}/bring-list`, `…/bring-categories…` und `…/bring-pledges…`, die mit `organisation.lesen` lesbar ist), `organisation.eigene` (braucht nicht `organisation.lesen`); die Rolle Mitglied hat `organisation.lesen` und `organisation.eigene` |
| `ausschuss` | `/g/{slug}/committee…` (Modulinfo, Rubriken, Vorlagen, Besetzung, Sitzungen mit Tagesordnung, Satzung und Ordnungen unter `…/committee/bylaws` und Offline-Abgleich `GET /g/{slug}/committee/sync`). Berechtigungen `ausschuss.lesen`, `ausschuss.satzung` (Satzung und Ordnungen lesen, auch für „Mitglied“), `ausschuss.schreiben`, `ausschuss.freigeben`, `ausschuss.vertraulich`, `ausschuss.vorlagen`, `ausschuss.eigene` (eigene Aufgaben aus Sitzungen, auch ohne Leserecht; ebenfalls für „Mitglied“). Keine eigene Rolle, die Standardrolle Ausschuss und der Vorstand haben alle |
| `mitglieder` | `/g/{slug}/register` (Modulinfo der Mitgliederverwaltung, Offline-Abgleich der Kartei `GET /g/{slug}/register/sync`, Übersicht `…/register/upcoming`, Listen des Vorstands `…/register/lists/{list_kind}`) |
| Modul des Feldes | `/g/{slug}/suggest/{field}` (Vorschläge, `field` = `<modul>.<feld>`) |

## Konventionen

- **Format:** Anfragen und Antworten sind JSON (`application/json`, UTF-8), Dateien gehen als `multipart/form-data` hoch und kommen als Binärdaten herunter.
- **Namen:** Felder in `snake_case`. Aufzählungen sind kleingeschriebene Zeichenketten (siehe [modelle.md](modelle.md)).
- **IDs:** UUIDs als Zeichenkette (`3fa85f64-5717-4562-b3fc-2c963f66afa6`).
- **Zeiten:** `date-time` nach ISO 8601 mit Zeitzone (UTC), `date` als `JJJJ-MM-TT`.
- **Dauern:** immer ganze Sekunden (`duration_seconds`).
- **Leere Werte:** Ein nicht vorhandener Wert ist `null`, nie ein leerer Text. In Anfragen werden leere oder nur aus Leerzeichen bestehende Texte zu `null`.
- **Texte:** Vor und nach Texten werden Leerzeichen entfernt. Meldungen des Servers sind für Menschen gedacht und kommen in der Sprache der Anfrage (siehe [Sprache](#sprache)), die App zeigt sie an, wertet sie aber nicht aus. Maßgeblich ist der Statuscode.
- **Sortierung:** Listen nennen ihre Reihenfolge beim Endpunkt. Wo Texte sortiert werden, gilt deutsche Sortierung (Umlaute wie ihre Grundbuchstaben).
- **Seiten:** Nur die Notensatz-Liste ist seitenweise (`page`, `per_page`), alle anderen Listen kommen vollständig.
- **Zwischenspeicher:** PDFs kommen mit `Cache-Control: private, no-cache`, Profilbilder mit `ETag` (bedingter Abruf mit `If-None-Match` ergibt `304`).
- **Größen:** Ein Upload darf höchstens `MAX_UPLOAD_MB` (Standard 100) groß sein. Größere Anfragen bricht der Server schon beim Empfang mit `413` ab.
- **Ratenbegrenzung:** Der Server begrenzt die API je Nutzer, Standard 1200 Anfragen je Minute. Darüber antwortet er mit `429`, `Retry-After` nennt die Sekunden bis zum nächsten Versuch (siehe [Fehler](#fehler)). Betreiber schalten die Grenzen mit `RATE_LIMITS_ENABLED` ab oder ändern sie mit `RATE_LIMITS`, siehe [Konfiguration](../konfiguration.md).

## Sprache

Oberfläche und API sprechen Deutsch (`de`) und Englisch (`en`). Welche Sprachen der Server anbietet und welche er ohne Wunsch der Anfrage nimmt, steht in `languages` und `default_language` von [`GET /server`](endpunkte.md#get-apiv1server) (`DEFAULT_LANGUAGE`).

- **Anfrage:** `Accept-Language` bestimmt die Sprache (`de` oder `en`, auch mit Gewichtung wie `en;q=0.8`). Fehlt der Header oder nennt er nur andere Sprachen, gilt `default_language`. Das Cookie `tutti_language` und die Sprache am Benutzer (`language` in `GET /me`, änderbar mit `PATCH /me`) gelten nur für die Web-Oberfläche, die API ignoriert sie.
- **Antwort:** Jede Antwort trägt `Content-Language` mit der gewählten Sprache und `Vary: Accept-Language`.
- **Übersetzt:** Fehlermeldungen (`detail`, `message`, `error`) und angezeigte Beschriftungen (`label`, `kind_label`, `description` und ähnliche Felder). Schlüssel, `code`-Werte (z. B. `quota_exceeded`) und Aufzählungswerte sind in jeder Sprache gleich.
- **Nicht übersetzt:** Gespeicherte Daten wie Namen, Titel, Notizen und Standardwerte wie Rollennamen bleiben, wie sie angelegt wurden.

## Fehler

Fehler kommen immer als JSON, mit dem passenden Statuscode:

```json
{"detail": "Diese Archivnummer ist in der Gruppe schon vergeben."}
```

Bei `422` (ungültige Eingabe, etwa ein fehlendes Pflichtfeld oder ein falscher Typ) ist `detail` eine Liste mit `loc` (Ort des Fehlers), `msg` und `type`:

```json
{"detail": [{"loc": ["body", "title"], "msg": "Field required", "type": "missing"}]}
```

Einzelne Endpunkte (Inventar) lehnen einen Wert, den der Dienst prüft, ebenfalls mit `422` ab, dann ist `detail` ein Text zum Anzeigen (in der Sprache der Anfrage) statt der Liste. Die App prüft deshalb den Typ von `detail`.

| Status | Bedeutung |
|---|---|
| `400` | Die Eingabe ist inhaltlich ungültig (kein gültiges PDF, ungültige Zuordnung, unlesbare Datei). `detail` nennt den Grund |
| `401` | Kein, ein ungültiges, abgelaufenes oder falsch adressiertes Token. Die Antwort trägt `WWW-Authenticate: Bearer`. Die App holt ein neues Token und wiederholt den Aufruf einmal |
| `403` | Die Rolle in der Gruppe reicht nicht (zum Beispiel Mitglied bei einer Notenwart-Route), oder man darf ein fremdes Objekt nicht löschen |
| `404` | Gibt es nicht **oder** darf nicht gesehen werden (fremde Gruppe, fremdes Objekt, ausgeschaltetes Modul, abgeschaltete API) |
| `409` | Der Zustand erlaubt das nicht (gespielte Setlist, Notensatz steht auf einer Setlist, Archivnummer vergeben, Import läuft oder ist nicht fertig, keine Stimmen für die Mappe, Rolle schon vergeben, letzter Besitzer, laufender Export) oder das Kontingent des Kontos ist voll. Dann ist `detail` ein Objekt statt eines Textes: `{"code": "quota_exceeded", "metric": "storage", "limit": 1000, "used": 1000, "message": "…"}`. Die App zeigt `message` und erkennt am `code`, dass nur Platz schaffen oder ein größeres Kontingent hilft. Weitere Codes: `terms_changed` (Leihbedingungen haben sich seit dem Lesen geändert) und `too_many_reports` (zu viele offene Meldungen eines Mitglieds zum Gegenstand oder zu viele Fotos aus Meldungen), jeweils mit `message` |
| `410` | Nur `GET /g/{slug}/changes`: Der Cursor ist zu alt oder unbekannt, `detail` ist `{"code": "cursor_expired", "message": "…"}`. Die App gleicht dann vollständig ab |
| `413` | Die Anfrage ist größer als `MAX_UPLOAD_MB` |
| `422` | Die Anfrage passt nicht zum Schema |
| `429` | Zu viele Anfragen in kurzer Zeit (Standard 1200 je Minute und Nutzer, Uploads 300 je Stunde, Kurzlinks `/links/…` 120 je Minute, Etiketten, Leihscheine mit Rücknahmebelegen und Inventar-Export je 30 je Minute, Meldungen von Schaden oder Verlust 10 je Tag, Ausschuss-PDFs 30 je Minute, Versand an den Ausschuss 10 je Stunde). `Retry-After` nennt die Sekunden bis zum nächsten Versuch. Die App wartet so lange und wiederholt dann, sonstige Downloads sind nie begrenzt |
| `503` | Jede Route mit Bearer-Token: Der Server braucht den Identitätsanbieter, um das Token zu prüfen, und erreicht ihn gerade nicht (der Schlüssel des Tokens ist unbekannt oder älter als 24 Stunden, oder die Gruppen stehen nur im Userinfo-Endpunkt und der ist nicht erreichbar oder überlastet). `detail` ist „Der Anmeldedienst ist gerade nicht erreichbar. Bitte versuche es gleich noch einmal.“, der Header `Retry-After: 30` nennt die Sekunden bis zum nächsten Versuch. Das Token ist nicht ungültig: Die App **verwirft es nicht**, meldet nicht ab und holt kein neues, sondern wartet `Retry-After` und wiederholt den Aufruf mit demselben Token. Früher kam in diesen Fällen `401` „Token ungültig.“, `401` heißt weiter, dass das Token wirklich nicht gilt. Jede Route: Die Datenbank des Servers ist kurz nicht erreichbar oder nur lesbar, etwa während sie auf ein Replikat umschaltet. `detail` ist „Die Datenbank ist gerade nicht erreichbar. Bitte in ein paar Sekunden noch einmal versuchen.“, `Retry-After: 5`. Lesende Aufrufe (`GET`, `HEAD`) hat der Server dann schon einmal selbst wiederholt. Ein schreibender Aufruf kann vor dem Abbruch gespeichert worden sein: Die App liest den Stand neu (oder sendet die Änderung nur, wenn sie doppelt keinen Schaden anrichtet), bevor sie ihn wiederholt |

`5xx` heißt, der Server hat ein Problem. Die App versucht es später wieder, ändert aber nichts an ihrem Zustand.

## Versionierung

Der Pfad trägt die Version (`/api/v1`). **Innerhalb einer Version kommen nur Erweiterungen dazu**: neue Endpunkte, neue optionale Anfragefelder, neue Felder in Antworten, neue Werte in Aufzählungen. Die App muss deshalb unbekannte Felder in Antworten ignorieren und unbekannte Aufzählungswerte tolerieren.

Alles, was bestehende Clients bricht (Feld entfernen oder umbenennen, Typ ändern, ein neuer Pflichtparameter, eine geänderte Bedeutung), bekommt einen neuen Pfad `/api/v2`. `v1` bleibt dann eine Übergangszeit bestehen.

Ausnahme in der Alpha-Phase, vom Betreiber des Projekts freigegeben: Seit #492 nehmen die Felder `condition` der Ausleihen nur noch Werte von [`Condition`](modelle.md#condition) oder ihre deutsche Bedeutung an (sonst `422`), `condition_out` und `condition_in` liefern den Wert statt Freitext, und die Aufzählung heißt im Schema `Condition` statt `ItemCondition` (gleiche Werte).

## Für die Pflege dieser Dokumentation

Wer die API ändert, ändert im selben Schritt:

1. Code und `make api-schema` (erzeugt `openapi-v1.json`)
2. [endpunkte.md](endpunkte.md): jeder Endpunkt als Abschnitt `### METHODE /pfad`
3. [modelle.md](modelle.md): jedes Modell als Abschnitt mit allen Feldern
4. [ablaeufe.md](ablaeufe.md), wenn sich ein Ablauf ändert

Der Test `tests/test_api_docs.py` schlägt fehl, wenn ein Endpunkt, ein Modell oder ein Feld in der Dokumentation fehlt.
