# Endpunkte

Alle Pfade beginnen mit `/api/v1`. Grundlagen (Anmeldung, Fehler, Rechte, Konventionen) stehen in der [README](README.md), die Felder der Modelle in [modelle.md](modelle.md). `{slug}` ist der Kurzname der Gruppe aus `GET /me` (`groups[].slug`).

Zu jedem Endpunkt stehen **Rolle** (wer ihn aufrufen darf) und **Modul** (ohne eingeschaltetes Modul der Gruppe antwortet er mit `404`). Die Fehler, die für jeden Aufruf gelten, stehen nicht jedes Mal dabei: `401` ohne gültiges Token, `404` für fremde Gruppen (außer für App-Admins, die in jeder Gruppe alle Rechte haben) und Objekte, `403` bei zu niedriger Rolle, `422` bei Schema-Verstößen, `503` mit `Retry-After`, wenn der Anmeldedienst für das Token gebraucht wird und nicht erreichbar ist oder die Datenbank kurz ausfällt (siehe [README](README.md#fehler)).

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
| `GET /me/avatar` | angemeldet | Kern |
| `PUT /me/onboarding` | angemeldet | Kern |
| `GET /g/{slug}/ping` | Mitglied | Kern |
| `GET /accounts` | Konto-Besitzer | Kern |
| `GET /accounts/{account_id}/exports` | Konto-Besitzer | Kern |
| `POST /accounts/{account_id}/exports` | Konto-Besitzer | Kern |
| `GET /accounts/{account_id}/exports/{export_id}/download` | Konto-Besitzer | Kern |
| `GET /g/{slug}/usage` | Gruppenverwalter | Kern |
| `GET /g/{slug}/stats` | Gruppenverwalter | Kern |
| `GET /accounts/{account_id}/stats` | Konto-Besitzer | Kern |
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
| `GET /g/{slug}/loans/{loan_id}/slip` | Mitglied mit Ausleihrecht der Art | Kern |
| `GET /g/{slug}/loans/{loan_id}/receipt` | Mitglied mit Ausleihrecht der Art | Kern |
| `GET /g/{slug}/loan-terms` | Mitglied | Kern |
| `PUT /g/{slug}/loan-terms/{scope}` | Mitglied mit Schreibrecht des Bereichs | Kern |
| `GET /g/{slug}/shops` | Mitglied | Kern |
| `PUT /g/{slug}/shops` | Mitglied mit Schreibrecht eines Moduls mit Kaufdaten | Kern |
| `GET /g/{slug}/slip-settings` | Mitglied | Kern |
| `PUT /g/{slug}/slip-settings` | Gruppenverwalter | Kern |
| `GET /g/{slug}/permissions` | Besitzer | Kern |
| `GET /g/{slug}/roles` | Besitzer | Kern |
| `POST /g/{slug}/roles` | Besitzer | Kern |
| `PUT /g/{slug}/roles/{role_id}` | Besitzer | Kern |
| `DELETE /g/{slug}/roles/{role_id}` | Besitzer | Kern |
| `GET /g/{slug}/roles/log` | Besitzer | Kern |
| `GET /g/{slug}/members` | Besitzer | Kern |
| `PUT /g/{slug}/members/{membership_id}/roles` | Besitzer | Kern |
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
| `GET /g/{slug}/setlists` | Mitglied | noten |
| `POST /g/{slug}/setlists` | Notenwart | noten |
| `GET /g/{slug}/setlists/{setlist_id}` | Mitglied | noten |
| `PUT /g/{slug}/setlists/{setlist_id}` | Notenwart | noten |
| `DELETE /g/{slug}/setlists/{setlist_id}` | Notenwart | noten |
| `POST /g/{slug}/setlists/{setlist_id}/played` | Notenwart | noten |
| `POST /g/{slug}/setlists/{setlist_id}/reopen` | Notenwart | noten |
| `GET /g/{slug}/setlists/{setlist_id}/gema.csv` | Notenwart | noten |
| `GET /g/{slug}/setlists/{setlist_id}/toc` | Mitglied | noten |
| `GET /g/{slug}/folder/{setlist_id}` | Mitglied | noten |
| `GET /g/{slug}/folder/{setlist_id}/parts` | `noten.schreiben` | noten |
| `GET /g/{slug}/folder/{setlist_id}/download` | Mitglied | noten |
| `GET /g/{slug}/folder/{setlist_id}/forscore` | Mitglied | noten |
| `GET /g/{slug}/folder/{setlist_id}/exports/{export_id}` | Mitglied (Auftraggeber) | noten |
| `GET /g/{slug}/folder/{setlist_id}/exports/{export_id}/file` | Mitglied (Auftraggeber) | noten |
| `POST /g/{slug}/stock-import` | Notenwart | noten |
| `POST /g/{slug}/forscore-sync/read` | Notenwart | noten |
| `POST /g/{slug}/forscore-sync` | Notenwart | noten |
| `GET /g/{slug}/changes` | Mitglied | noten |
| `GET /g/{slug}/imports` | Notenwart | import |
| `POST /g/{slug}/imports` | Notenwart | import |
| `GET /g/{slug}/imports/{job_id}` | Notenwart | import |
| `DELETE /g/{slug}/imports/{job_id}` | Notenwart | import |
| `GET /g/{slug}/imports/{job_id}/review` | Notenwart | import |
| `GET /g/{slug}/imports/{job_id}/pages/{page}/preview.png` | Notenwart | import |
| `POST /g/{slug}/imports/{job_id}/confirm` | Notenwart | import |
| `GET /g/{slug}/inventory/items` | Mitglied mit `inventar.lesen` | inventar |
| `GET /g/{slug}/inventory/items/by-number/{inventory_number}` | Mitglied mit `inventar.lesen` | inventar |
| `GET /g/{slug}/inventory/export` | Mitglied mit `inventar.lesen` | inventar |
| `GET /g/{slug}/inventory/sizes` | Mitglied mit `inventar.lesen` | inventar |
| `GET /g/{slug}/inventory/items/{item_id}` | Mitglied mit `inventar.lesen` | inventar |
| `POST /g/{slug}/inventory/items` | Mitglied mit `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/labels` | Mitglied mit `inventar.schreiben` | inventar |
| `PATCH /g/{slug}/inventory/items/{item_id}` | Mitglied mit `inventar.schreiben` | inventar |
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
| `POST /g/{slug}/inventory/loans/batch` | Mitglied mit `inventar.ausgeben` | inventar |
| `POST /g/{slug}/inventory/loans/{item_loan_id}/return` | Mitglied mit `inventar.ausgeben` | inventar |
| `POST /g/{slug}/inventory/loans/{item_loan_id}/write-off` | Mitglied mit `inventar.ausgeben` und `inventar.schreiben` am Gegenstand | inventar |
| `POST /g/{slug}/inventory/loans/{item_loan_id}/extend` | Mitglied mit `inventar.ausgeben` | inventar |
| `GET /g/{slug}/inventory/mine` | Mitglied mit `inventar.eigene` (ohne `inventar.lesen`) | inventar |
| `GET /g/{slug}/inventory/mine/statement` | Mitglied mit `inventar.eigene` (ohne `inventar.lesen`) | inventar |
| `POST /g/{slug}/inventory/mine/confirm` | Mitglied mit `inventar.eigene` (ohne `inventar.lesen`) | inventar |
| `POST /g/{slug}/inventory/mine/{item_id}/reports` | Mitglied mit `inventar.eigene` (ohne `inventar.lesen`) | inventar |
| `GET /g/{slug}/inventory/changes` | Mitglied mit `inventar.lesen` | inventar |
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
| `GET /g/{slug}/inventory/counts` | Mitglied mit `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/counts` | Mitglied mit `inventar.schreiben` | inventar |
| `GET /g/{slug}/inventory/counts/{count_id}` | Mitglied mit `inventar.schreiben` | inventar |
| `DELETE /g/{slug}/inventory/counts/{count_id}` | Mitglied mit `inventar.schreiben` | inventar |
| `PATCH /g/{slug}/inventory/counts/{count_id}/entries/{count_entry_id}` | Mitglied mit `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/counts/{count_id}/scan` | Mitglied mit `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/counts/{count_id}/finish` | Mitglied mit `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/counts/{count_id}/retire` | Mitglied mit `inventar.schreiben` | inventar |

---

## Kern

### GET /api/v1/server

Beschreibt die Installation für die Anmeldung der App. Braucht **kein** Token: Die App ruft den Endpunkt auf, nachdem der Benutzer die Adresse seines Servers eingegeben oder per QR-Code gescannt hat, und meldet sich mit den Angaben daraus an (siehe [Server hinzufügen und anmelden](ablaeufe.md#server-hinzufügen-und-anmelden)).

- **Antwort `200`:** [`ServerInfo`](modelle.md#serverinfo). Enthält keine Geheimnisse und nichts über Benutzer oder Gruppen. Das Feld `mcp` ([`McpInfo`](modelle.md#mcpinfo)) ist `null`, solange `MCP_OIDC_CLIENT_ID` und `MCP_GATEWAY_URL` leer sind, sonst nennt es die Adresse zum Eintragen (hinter einem Gateway dessen Adresse und keine Client-ID), die Client-ID und die Assistenten, damit die App Mitgliedern dieselbe Anleitung wie die Profilseite zeigen kann, wie sie einen KI-Assistenten verbinden. `app_redirect_uri` ist konstant `tutti://oauth`, der Betreiber registriert sie beim Identitätsanbieter.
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

- **Antwort `200`:** `image/svg+xml` oder `image/png`. Zählt **nicht** als Aufruf in der Statistik.
- **Fehler:** `404`, `403`, `429` wie oben, `422` bei `format` oder `size` außerhalb des Bereichs

### GET /api/v1/labels/layouts

Listet die Etikettenformate für `POST /g/{slug}/scores/labels`. Enthält nichts über Gruppen, nur ein Token ist nötig.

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
- `accent` ist die Akzentfarbe des Benutzers aus der festen Palette (`petrol`, `red`, `orange`, `yellow`, `blue`, `purple`). Hat er keine gewählt, gilt die der Installation, unbekannte Werte werden zu `petrol`.
- `score_columns` sind die Felder, die der Benutzer in der Notenliste neben dem Titel sieht: eine Liste aus `composer`, `arranger`, `publisher`, `genre`, `difficulty`, `gema_work_number`, `duration`, `status`, `archive_number`, `storage_location`. `null` heißt Standard (Komponist und Status), eine leere Liste heißt „nur der Titel“.
- `show_recordings` sagt, ob „Meine Mappe“ zu jedem Stück den Link zur Aufnahme zeigt (#530). Der Benutzer wählt das auf der Mappenseite im Web, die Wahl gilt auf allen Geräten.
- `avatar_url` ist ein Pfad (`/api/v1/me/avatar?v=<Prüfsumme>`), den die App mit demselben Token abruft. Die Prüfsumme ändert sich mit dem Bild, so kann die App es zwischenspeichern.
- `onboarding` sagt, ob die App einen neuen Benutzer zu seinem Profil führen soll (#534): Bei `pending` `true` zeigt sie den Hinweis, bei `state` `welcome` als Willkommen mit „Profil einrichten“, „Später“ und „Überspringen“, bei `open` dezent. Der Stand gilt für Web und Apps gemeinsam.
- **Fehler:** `401`, `404` (API abgeschaltet)

### GET /api/v1/me/avatar

Das eigene Profilbild.

- **Antwort `200`:** das Bild (`image/png`, `image/jpeg` oder `image/webp`) mit `ETag`. Mit `If-None-Match` antwortet der Server `304` ohne Inhalt.
- **Fehler:** `404` ohne Profilbild (dann zeigt die App Initialen)

### PUT /api/v1/me/onboarding

Speichert eine Wahl im Onboarding (#534): später, eingerichtet oder übersprungen. Web und Apps teilen den Stand, ein in der App weggeklickter Hinweis erscheint auch im Web nicht mehr.

- **Rolle:** angemeldet. **Modul:** Kern.
- **Body:** [`OnboardingInput`](modelle.md#onboardinginput)
- **Antwort `200`:** [`OnboardingInfo`](modelle.md#onboardinginfo). `open` holt ein beendetes Onboarding (`done`, `skipped`) nicht zurück, die Antwort zeigt dann den unveränderten Stand. Fügt der Benutzer im Web ein Instrument hinzu, endet das Onboarding von selbst mit `done`.
- **Fehler:** `401`, `404` (API abgeschaltet), `422` bei einem anderen Wert als `open`, `done` oder `skipped`

### GET /api/v1/g/{slug}/ping

Prüft, ob der Benutzer Zugriff auf die Gruppe hat, und nennt seine Rolle.

- **Antwort `200`:** `{"slug": "<slug>", "role": "member" | "editor"}`
- **Fehler:** `404` (keine Mitgliedschaft und kein App-Admin). Ein App-Admin ohne Mitgliedschaft bekommt `200` mit `role` `editor`, wie in `GET /me`. Für Rechte zählt `permissions` aus `GET /me`.

### Konten

Ein **Konto** ist der Kunde, meist ein Verein, und besitzt eine oder mehrere Gruppen. Konten legt der App-Admin im Web an (nicht über die API). Die Endpunkte dieses Abschnitts sind für die **Besitzer** eines Kontos: Wer kein Besitzer ist, bekommt `404`, als gäbe es das Konto nicht. In einem Konto mit dem Zustand `read_only` antwortet jede schreibende Anfrage in seinen Gruppen mit `403` (`GET /me` zeigt es je Gruppe als `read_only`), Lesen und Export gehen weiter. Ein Konto im Zustand `deletion` blendet seine Gruppen aus (`404`).

### GET /api/v1/accounts

Listet die Konten, deren Besitzer der Benutzer ist.

- **Rolle:** Konto-Besitzer. **Modul:** Kern.
- **Antwort `200`:** Liste von [`AccountOut`](modelle.md#accountout), nach Name. `usage` nennt alle Zähler des Kontos mit Grenze und Füllstand.

### GET /api/v1/accounts/{account_id}/exports

Listet die Exporte eines Kontos, den neuesten zuerst.

- **Rolle:** Konto-Besitzer. **Modul:** Kern.
- **Antwort `200`:** Liste von [`ExportOut`](modelle.md#exportout)
- **Fehler:** `404`

### POST /api/v1/accounts/{account_id}/exports

Startet den Export aller Daten des Kontos im Hintergrund: ein ZIP mit allen PDFs unter lesbaren Namen und den Metadaten als CSV und JSON. Mitglieder stehen nur mit Namen und Rollen darin, nie mit Daten des Anmeldedienstes. Der Ablauf steht in [ablaeufe.md](ablaeufe.md#export-eines-kontos).

- **Rolle:** Konto-Besitzer. **Modul:** Kern.
- **Antwort `202`:** [`ExportOut`](modelle.md#exportout) mit `state` = `queued`
- **Fehler:** `404`, `409`, wenn für das Konto schon ein Export wartet oder läuft (es gibt höchstens einen zugleich)

### GET /api/v1/accounts/{account_id}/exports/{export_id}/download

Lädt den fertigen Export herunter.

- **Rolle:** Konto-Besitzer. **Modul:** Kern.
- **Antwort `200`:** das ZIP (`application/zip`), `Cache-Control: no-store`
- **Fehler:** `404` bei einem Export eines anderen Kontos, einem unfertigen, fehlgeschlagenen oder abgelaufenen (die Datei liegt sieben Tage bereit)

### Ausleihen

Module können Objekte verleihen lassen, derzeit `noten` (Art `noten.score_set`, ein Notensatz) und `inventar` (Art `inventar.item`, ein Gegenstand; ein Bestand mit `quantity` über 1 geht in Teilen aus, siehe [Inventar: Ausgabe](#inventar-ausgabe)). Die Routen sind Kern und gelten für alle Module der Gruppe, die etwas verleihen. Die **Berechtigung** kommt aus der Art des Objekts, für `noten.score_set` ist es `noten.ausleihen` (Standardrolle Notenwart), für `inventar.item` `inventar.ausgeben`. Für Gegenstände gibt es zusätzlich Routen mit Pfaden des Moduls, siehe [Inventar: Ausgabe](#inventar-ausgabe). Eine Art kann die Ausgabe mit `422` ablehnen (für `inventar.item`: Gegenstand ausgesondert, Menge über 1 bei einem Einzelstück oder über den freien Einheiten, Freigabe der Stufe `read`). Ereignisse der Ausleihe eines freigegebenen Gegenstands stehen im Protokoll der primären Gruppe. Verleiht kein eingeschaltetes Modul der Gruppe etwas, antworten alle Routen mit `404`. Wer keine Art ausleihen darf, bekommt `403`. Ein Objekt oder eine Ausleihe einer fremden Gruppe ergibt `404`. Ein Einzelstück kann höchstens einmal zugleich ausgeliehen sein, ein Bestand an mehrere Empfänger zugleich, solange Einheiten frei sind. Jede Ausgabe, Verlängerung, Rückgabe und Ausbuchung steht im Protokoll des Objekts (bei Notensätzen `GET …/events`, Ereignisse `loaned`, `extended`, `returned`, bei ausgebuchten Einheiten `written_off`) und erhöht bei Notensätzen und bei Gegenständen die Änderungsnummer (`change_seq`) für den [Offline-Abgleich](#get-apiv1gslugchanges).

**Empfänger:** Passt der Name in `recipient` genau auf ein Mitglied der Gruppe (Anzeigename, Groß- und Kleinschreibung egal), ist `recipient_kind` = `member` und `recipient_membership_id` gesetzt. Sonst ist es `text`, eine Person ohne Konto, optional mit `contact`.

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
| `limit` | Zahl | Einträge je Seite, 1 bis 200, Standard 50 |
| `offset` | Zahl | zu überspringende Einträge, ab 0, Standard 0 |

- **Antwort `200`:** [`LoanPage`](modelle.md#loanpage)
- **Fehler:** `404`, wenn kein Modul der Gruppe etwas verleiht, `403` ohne Ausleihrecht, `422` bei Werten außerhalb des Bereichs

### POST /api/v1/g/{slug}/loans

Gibt ein Objekt aus. Bei einem Bestand gibt `quantity` die Einheiten an (Standard 1).

- **Rolle:** Mitglied mit der Berechtigung der Art (für Noten `noten.ausleihen`). **Modul:** Kern.
- **Body:** [`LoanInput`](modelle.md#loaninput)
- **Antwort `201`:** [`LoanOut`](modelle.md#loanout)
- **Fehler:** `404` (Art unbekannt, Modul ausgeschaltet oder Objekt einer fremden Gruppe), `403` ohne Recht, `409`, wenn das Einzelstück schon ausgeliehen ist oder kein Einheit eines Bestands mehr frei ist (`detail` ist ein deutscher Text, bei Beständen „Alle Einheiten sind schon ausgegeben.“), `422` bei falschen Werten (kein Empfänger, Rückgabetermin vor der Ausgabe, `quantity` über 1 für ein Einzelstück, `quantity` über den freien Einheiten: „Es sind nur noch N <Einheit> frei.“, ein leerer Bestand mit Menge 0: „Der Bestand ist leer. Trag erst wieder eine Menge ein.“), einem unbekannten `condition` (nur Werte von [`Condition`](modelle.md#condition) oder ihre deutsche Bedeutung) oder Schema-Verstößen

### POST /api/v1/g/{slug}/loans/batch

Gibt mehrere Objekte einer Art an denselben Empfänger aus, zum Beispiel Gegenstände oder Notensätze. Jedes Objekt bekommt eine eigene Ausleihe mit eigenem Zustand (`condition`), alle zusammen bilden eine Übergabe und damit einen Schein. Objekte, die nicht ausgegeben werden können, werden übersprungen und in `skipped` genannt, die übrigen gehen trotzdem. Anders als `POST /g/{slug}/inventory/loans/batch` (alles oder nichts, nur Inventar) gilt das für jede ausleihbare Art.

- **Rolle:** Mitglied mit der Berechtigung der Art (`inventar.ausgeben` für `inventar.item`, `noten.ausleihen` für Notensätze). **Modul:** Kern, das Modul der Art muss eingeschaltet sein.
- **Body:** [`LoanManyInput`](modelle.md#loanmanyinput). `items` hat 1 bis 200 Einträge. Empfänger ist `recipient` (Name) oder `membership_id`, eines von beiden ist Pflicht; mit `membership_id` wird `recipient` ignoriert.
- **`with_parts: true`:** Die Teile von Sätzen gehen mit ihrem Hauptobjekt aus (`parts` in der Antwort). Steht ein Teil auch selbst in `items`, geht es nur einmal aus, mit seinem eigenen Zustand. Nicht ausgebbare Teile stehen mit Grund in `skipped`.
- **Übersprungen:** schon ausgegeben, ausgesondert und Ähnliches, jeweils mit deutschem Grund. Eine unbekannte ID und die ID eines Objekts einer fremden Gruppe antworten gleich: `reason` „Nicht gefunden.“, `label` „Unbekanntes Objekt“.
- **Antwort `201`:** [`LoanManyOut`](modelle.md#loanmanyout). Mindestens ein Objekt ist ausgegeben, `skipped` kann trotzdem Einträge haben.
- **Fehler:** `404` für ein Nicht-Mitglied und wenn kein eingeschaltetes Modul der Gruppe die Art verleiht, `403` ohne Ausleihrecht der Art. `422` mit deutschem Text in `detail` bei falschen gemeinsamen Daten (Empfänger fehlt oder ist leer, Rückgabetermin vor der Ausgabe, `membership_id` unbekannt oder einer fremden Gruppe). `422` mit `detail` = `{"message": "…", "skipped": [{"object_id", "label", "reason"}]}`, wenn kein Objekt ausgegeben werden konnte. In beiden Fällen wird nichts gespeichert. `422` im üblichen Format der Validierung (`detail` ist eine Liste) bei keinem oder mehr als 200 Einträgen, einem unbekannten `condition` (nur Werte von [`Condition`](modelle.md#condition) oder ihre deutsche Bedeutung) und wenn weder `recipient` noch `membership_id` gesendet wird.

### GET /api/v1/g/{slug}/loans/people

Listet alle Personen mit offenen Ausleihen der Gruppe, nach Name, mit Zählern. Es zählen nur Arten, die der Benutzer ausleihen darf (Noten nur mit `noten.ausleihen`, Inventar nur mit `inventar.ausgeben`). Partnergruppen sehen nur ihre eigenen Ausleihen.

- **Rolle:** Mitglied mit der Berechtigung mindestens einer Art. **Modul:** Kern.
- **Query:**

| Parameter | Typ | Bedeutung |
|---|---|---|
| `q` | Text | nur Personen, deren Name diesen Text enthält (höchstens 200 Zeichen) |
| `overdue` | Wahrheitswert | nur Personen mit einer überfälligen Ausleihe, Standard `false` |
| `limit` | Zahl | Einträge je Seite, 1 bis 200, Standard 50 |
| `offset` | Zahl | zu überspringende Einträge, ab 0, Standard 0 |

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
- **Fehler:** `404` (kein Modul verleiht, Aufrufer kein Mitglied, Mitgliedschaft unbekannt oder einer fremden Gruppe), `403` ohne jedes Ausleihrecht, `409` ohne offene Ausleihe in den erlaubten Arten (`detail` ist ein deutscher Text), `429` über der Grenze `slips` (mit Ausgabeschein und Rücknahmebeleg geteilt, 30 je 60 Sekunden und Benutzer)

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
- **Fehler:** `404`, `403`, `422`, wenn die Ausleihe schon zurückgegeben ist oder der Termin vor der Ausgabe liegt

### POST /api/v1/g/{slug}/loans/{loan_id}/return

Nimmt das Objekt zurück. Bei einem Bestand nimmt `quantity` nur einen Teil zurück: Der Rest bleibt als offene Ausleihe unter der Id aus dem Pfad, die Antwort ist die neue, geschlossene Ausleihe mit den zurückgekommenen Einheiten (eigene Id, `quantity` = zurückgenommene Menge). Ohne `quantity` kommen alle Einheiten der Ausleihe zurück.

- **Rolle:** Mitglied mit der Berechtigung der Art. **Modul:** Kern.
- **Body:** [`ReturnInput`](modelle.md#returninput)
- **Antwort `200`:** [`LoanOut`](modelle.md#loanout)
- **Fehler:** `404`, `403`, `422`, wenn die Ausleihe schon zurückgegeben ist, `returned_on` vor der Ausgabe liegt oder `quantity` die ausgegebenen Einheiten der Ausleihe übersteigt („Es sind nur N Einheiten ausgegeben.“) oder bei einem unbekannten `condition` (nur Werte von [`Condition`](modelle.md#condition) oder ihre deutsche Bedeutung)

### POST /api/v1/g/{slug}/loans/{loan_id}/write-off

Bucht verlorene Einheiten eines Bestands aus (Ereignis `written_off`): Die Einheiten gelten als zurückgegeben (`written_off` = `true`), die Menge des Gegenstands sinkt um sie. Nur für Bestände.

- **Rolle:** Mitglied mit der Berechtigung der Art, wie bei der Rücknahme, und nur die Gruppe, die ausgegeben hat. **Modul:** Kern.
- **Body:** [`WriteOffInput`](modelle.md#writeoffinput). Ohne `quantity` sind es alle Einheiten der Ausleihe, bei weniger bleibt der Rest als offene Ausleihe unter der Id aus dem Pfad.
- **Antwort `200`:** [`LoanOut`](modelle.md#loanout) der ausgebuchten, geschlossenen Ausleihe (bei einem Teil die neue Ausleihe)
- **Fehler:** `404` (Ausleihe unbekannt oder einer fremden Gruppe, Modul aus), `403` ohne Ausleihrecht der Art oder ohne das Recht, das Objekt zu ändern (Inventar: `inventar.schreiben` am Gegenstand, bei einem freigegebenen Stufe `write`), `422` für eine schon abgeschlossene Ausleihe, ein Einzelstück („Nur Bestände lassen sich als verloren ausbuchen.“), `quantity` über den ausgegebenen Einheiten der Ausleihe oder mehr Einheiten, als der Bestand hat. Der Bestand darf dabei auf 0 sinken

### GET /api/v1/g/{slug}/loans/{loan_id}/slip

Zeichnet den Leihschein bzw. Ausgabeschein für den Empfänger. Er listet alle offenen Ausleihen derselben Art, die am selben Tag von derselben Person an denselben Empfänger gingen (Teile eines Satzes, Ausgabe per Scan), mit Gruppe (Logo nur PNG, JPEG oder WebP), Empfänger, Kontakt, Ausgabedatum, Ausgebendem, der Liste (Bezeichnung, Zustand bei Ausgabe, Rückgabe; bei Gegenständen des Inventars darunter klein Hersteller und Modell, Seriennummer bzw. Größe, soweit eingetragen, nie Kaufdaten), Notizen, den Leihbedingungen der beteiligten Bereiche (siehe [Leihbedingungen](#leihbedingungen), klein gesetzt, bei Bedarf auf weiteren Seiten, nie gekürzt), bei eingeschalteten Unterschriftszeilen einer Empfangsbestätigung mit Zeilen zum Unterschreiben (siehe [Unterschriften auf dem Schein](#unterschriften-auf-dem-schein)) und einem QR-Code mit der Adresse der Rücknahme im Web (`<BASE_URL>/g/<slug>/loans/<loan_id>/handover`). Der Schein wird bei jedem Aufruf neu gezeichnet und nie gespeichert.

- **Rolle:** Mitglied mit der Berechtigung der Art (für Noten `noten.ausleihen`, für Gegenstände `inventar.ausgeben`). **Modul:** Kern.
- **Antwort `200`:** das PDF (`application/pdf`), `Content-Disposition: inline`, `Cache-Control: private, no-store`
- **Fehler:** `404` (Ausleihe unbekannt oder einer fremden Gruppe, Aufrufer kein Mitglied), `403` ohne Recht der Art, `409` bei einer bereits zurückgenommenen Ausleihe (`detail` ist ein deutscher Text), `429` über der Grenze `slips` (30 je 60 Sekunden und Benutzer)

### GET /api/v1/g/{slug}/loans/{loan_id}/receipt

Zeichnet den Rücknahmebeleg einer zurückgenommenen Ausleihe. Er listet alle Ausleihen derselben Übergabe (wie beim Schein: dieselbe Art, derselbe Tag, derselbe Empfänger, dieselbe ausgebende Person), die am selben Tag von derselben Person zurückgenommen wurden, die angefragte zuerst. Darauf stehen Gruppe (Logo nur PNG, JPEG oder WebP), Empfänger, Kontakt, Ausgabe- und Rückgabedatum, wer zurückgenommen hat, ob alles zurück ist, die Liste mit Zustand bei Ausgabe und bei Rückgabe (bei Gegenständen des Inventars darunter klein Hersteller und Modell, Seriennummer bzw. Größe, nie Kaufdaten), unter „Noch nicht zurück“ die Gegenstände derselben Übergabe, die noch offen sind (mit geplanter Rückgabe, Stand beim Abruf), und die Notizen. Sind die Unterschriftszeilen der Gruppe eingeschaltet (siehe [Unterschriften auf dem Schein](#unterschriften-auf-dem-schein)), folgt eine Rückgabebestätigung mit Zeilen für „Ort, Datum“, „Unterschrift Rückgebender“ und „Unterschrift Zurücknehmender“, ohne Zeile für Erziehungsberechtigte. Leihbedingungen und QR-Code stehen nicht darauf. Der Beleg wird bei jedem Aufruf neu gezeichnet und nie gespeichert.

- **Rolle:** Mitglied mit der Berechtigung der Art (für Noten `noten.ausleihen`, für Gegenstände `inventar.ausgeben`). **Modul:** Kern.
- **Antwort `200`:** das PDF (`application/pdf`), `Content-Disposition: inline` mit dem Dateinamen `Rücknahmebeleg-<Rückgabedatum>.pdf` (als `filename*`), `Cache-Control: private, no-store`
- **Fehler:** `404` (Ausleihe unbekannt oder einer fremden Gruppe, auch einer Partnergruppe, Aufrufer kein Mitglied), `403` ohne Recht der Art, `409` bei einer noch offenen Ausleihe (`detail` ist ein deutscher Text), `429` über der Grenze `slips` (mit den Scheinen geteilt, 30 je 60 Sekunden und Benutzer)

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
- **Fehler:** `404` für einen unbekannten Bereich oder einen Bereich eines ausgeschalteten Moduls, `403` ohne das Recht des Bereichs (auch bei zu langem Text, das Recht wird zuerst geprüft), `422`, wenn der Text nach dem Kürzen länger als 20.000 Zeichen oder schon gesendet länger als 80.000 Zeichen ist (`detail` ist ein deutscher Text)

### GET /api/v1/g/{slug}/shops

Liest die Shop-Liste der Gruppe (#490). Der Shop in den Kaufdaten eines Notensatzes und eines Gegenstands wird aus dieser einen Liste gewählt, sie gilt für alle Module. Die Liste ist geschlossen: Ein Shop, der nicht darin steht, wird abgelehnt (`422` bei `purchase.purchase_shop`), außer er ist der Shop, den das Objekt schon hatte (alte Werte bleiben, bis jemand sie ändert). Importe (Excel, Bestandsimport der Noten, Kontoimport) lehnen nie ab, sie tragen unbekannte Shops in die Liste ein. Wer einen Shop aus der Liste entfernt, ändert damit kein Objekt.

- **Rolle:** Mitglied. **Modul:** Kern.
- **Antwort `200`:** [`ShopsOut`](modelle.md#shopsout), die Shops in ihrer Reihenfolge, leer ohne Liste

### PUT /api/v1/g/{slug}/shops

Ersetzt die Shop-Liste. Leerzeichen am Rand fallen weg, mehrfache Leerzeichen werden eins, ein Wert, der sich nur in der Groß- und Kleinschreibung unterscheidet, zählt einmal (die erste Schreibweise gilt). Eine leere Liste löscht die Liste. Ein schreibgeschütztes Konto lehnt mit `403` ab.

- **Rolle:** Mitglied mit `noten.schreiben` oder `inventar.schreiben`, je nachdem, welche Module die Gruppe eingeschaltet hat. **Modul:** Kern.
- **Body:** [`ShopsIn`](modelle.md#shopsin)
- **Antwort `200`:** [`ShopsOut`](modelle.md#shopsout) mit der gespeicherten Liste
- **Fehler:** `403` ohne das Recht, `422` bei einem Wert über 200 Zeichen oder mehr als 200 Shops (`detail` ist ein deutscher Text)

### Unterschriften auf dem Schein

Eine Gruppe kann ihren Leih- und Ausgabeschein mit Zeilen zum Unterschreiben drucken lassen (#420), Standard ist aus. Dann steht nach den Leihbedingungen eine Empfangsbestätigung: „Mit meiner Unterschrift bestätige ich, die oben aufgeführten Gegenstände (bzw. Notensätze) erhalten zu haben.“, mit Leihbedingungen auf dem Schein „… erhalten und die Leihbedingungen zur Kenntnis genommen zu haben.“ Darunter Zeilen für „Ort, Datum“, „Unterschrift Empfänger“ und „Unterschrift Ausgebender“, mit `guardian_line` zusätzlich „Unterschrift Erziehungsberechtigte/r (bei Minderjährigen)“. Tutti speichert kein Geburtsdatum, diese Zeile steht deshalb auf jedem Schein, solange sie eingeschaltet ist, und nur zusammen mit den anderen Zeilen. Der Block steht immer ganz auf einer Seite. Der unterschriebene Schein wird nicht in Tutti gespeichert.

### GET /api/v1/g/{slug}/slip-settings

Liest, ob der Schein der Gruppe Unterschriftszeilen druckt.

- **Rolle:** Mitglied. **Modul:** Kern.
- **Antwort `200`:** [`SlipSettingsOut`](modelle.md#slipsettingsout)
- **Fehler:** `404`, wenn der Aufrufer kein Mitglied ist

### PUT /api/v1/g/{slug}/slip-settings

Setzt beide Schalter. `guardian_line` wird gespeichert wie gesendet, auch wenn `signatures` aus ist; gedruckt wird die Zeile erst, wenn auch `signatures` an ist (`guardian_line_printed`). Ein schreibgeschütztes Konto lehnt mit `403` ab.

- **Rolle:** Gruppenverwalter (Berechtigung `gruppe.verwalten`, Vorstand). **Modul:** Kern.
- **Body:** [`SlipSettingsIn`](modelle.md#slipsettingsin)
- **Antwort `200`:** [`SlipSettingsOut`](modelle.md#slipsettingsout) mit den gespeicherten Werten
- **Fehler:** `404`, wenn der Aufrufer kein Mitglied ist, `403` ohne die Berechtigung oder im schreibgeschützten Konto, `422`, wenn ein Feld fehlt oder kein Wahrheitswert ist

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

- **Rolle:** Gruppenverwalter (Berechtigung `gruppe.verwalten`). **Modul:** Kern.
- **Antwort `200`:** [`StatsOut`](modelle.md#statsout). Vor der ersten Nacht ist `snapshot_day` `null` und die Werte sind leer. `modules` enthält Kennzahlen der eingeschalteten Module, die welche anmelden (derzeit melden `noten` und `inventar` welche an, siehe [Kennzahlen des Moduls noten](#kennzahlen-des-moduls-noten) und [Kennzahlen des Moduls inventar](#kennzahlen-des-moduls-inventar)); `current` und `last_30_days` bleiben die Kernkennzahlen.
- **Fehler:** `403` ohne die Berechtigung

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

### GET /api/v1/accounts/{account_id}/stats

Die Statistik aller Gruppen eines Kontos und der Verlauf der letzten 90 Tage gegen das Kontingent.

- **Rolle:** Konto-Besitzer. **Modul:** Kern.
- **Antwort `200`:** [`AccountStatsOut`](modelle.md#accountstatsout). Die eingebettete Statistik je Gruppe enthält wie oben `modules`.
- **Fehler:** `404` für ein Konto, dessen Besitzer man nicht ist

### Rollen und Rechte der Gruppe

Die Endpunkte dieses Abschnitts braucht, wer die Rollen der Gruppe pflegt: Sie verlangen die Berechtigung `gruppe.rollen` („Besitzer“). Wer sie nicht hat, bekommt `403`. Die Berechtigungen des Benutzers stehen in `GET /me` (`groups[].permissions`). Die Standardrollen `member`, `board`, `editor` und `inventar` verwaltet die App, sie lassen sich weder ändern noch löschen (`409`). Die Gruppe behält immer mindestens einen Besitzer: Eine Änderung, nach der niemand mehr `gruppe.rollen` hätte, lehnt der Server mit `409` ab. Jede Änderung steht im Änderungsprotokoll.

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
- **Fehler:** `400` bei leerem oder zu langem Namen oder unbekannter Berechtigung, `409`, wenn es den Namen in der Gruppe schon gibt

### PUT /api/v1/g/{slug}/roles/{role_id}

Benennt eine eigene Rolle um und ersetzt ihre Berechtigungen.

- **Rolle:** Besitzer. **Modul:** Kern.
- **Body:** [`RoleInput`](modelle.md#roleinput)
- **Antwort `200`:** [`RoleOut`](modelle.md#roleout)
- **Fehler:** `400` wie beim Anlegen, `404` bei einer Rolle einer fremden Gruppe, `409` bei einer Standardrolle, bei doppeltem Namen oder wenn die Gruppe danach keinen Besitzer mehr hätte

### DELETE /api/v1/g/{slug}/roles/{role_id}

Löscht eine eigene Rolle, die kein Mitglied trägt.

- **Rolle:** Besitzer. **Modul:** Kern.
- **Antwort `204`** ohne Inhalt
- **Fehler:** `404`, `409` bei einer Standardrolle oder einer Rolle, die noch Mitgliedern zugewiesen ist

### GET /api/v1/g/{slug}/roles/log

Das Änderungsprotokoll: wer wann welche Rolle oder Zuweisung geändert hat.

- **Rolle:** Besitzer. **Modul:** Kern.
- **Parameter:** `limit` (Zahl, Standard 100, zwischen 1 und 500, sonst `422`)
- **Antwort `200`:** Liste von [`RoleLogEntry`](modelle.md#rolelogentry), der neueste Eintrag zuerst

### GET /api/v1/g/{slug}/members

Listet die Mitglieder der Gruppe mit ihren Rollen, nach Name (deutsche Sortierung).

- **Rolle:** Besitzer. **Modul:** Kern.
- **Antwort `200`:** Liste von [`MemberOut`](modelle.md#memberout)

Mitglieder entfernen und aus einer Gruppe austreten geht nur in der Weboberfläche, die API hat dafür keine Route. Die Weboberfläche fragt dabei nach, wenn das Mitglied noch Notensätze oder Gegenstände der Gruppe hat. Diese offenen Ausleihen liefert [`GET /api/v1/g/{slug}/loans`](#get-apiv1gslugloans), zu erkennen an `recipient_membership_id` (nur die Arten, die der Aufrufer ausleihen darf).

### PUT /api/v1/g/{slug}/members/{membership_id}/roles

Legt fest, welche Rollen ein Mitglied trägt. Die Berechtigungen aller Rollen addieren sich.

- **Rolle:** Besitzer. **Modul:** Kern.
- **Body:** [`MemberRolesInput`](modelle.md#memberrolesinput)
- **Antwort `200`:** [`MemberOut`](modelle.md#memberout)
- **Fehler:** `400` ohne Rolle, `404` bei einem Mitglied oder einer Rolle einer fremden Gruppe, `409`, wenn die Gruppe danach keinen Besitzer mehr hätte

---

## Noten: Notensätze

Ein **Notensatz** gehört einer Gruppe und hat ein **Stück** (Titel, Komponist …), das sich mehrere Gruppen teilen können, sowie **Stimmen** (PDF-Dateien) und **Kommentare**.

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
| `page` | Zahl ab 1 | Seite, Standard 1. Hinter dem Ende kommt eine leere Liste |
| `per_page` | Zahl | Einträge je Seite: 10, 25, 50 oder 100, jeder andere Wert gibt 25 |

- **Reihenfolge:** mit `q` die besten Treffer zuerst, sonst nach `sort` (Titel mit deutscher Sortierung).
- **Antwort `200`:** [`ScoreSetPage`](modelle.md#scoresetpage). `total` ist die Zahl aller Treffer über alle Seiten. `items[].loan` zeigt die offene Ausleihe, Empfänger und Id nur mit `noten.ausleihen`.
- **Fehler:** `422` bei ungültigem `status`, `loan` oder `sort` oder `page` unter 1.

### POST /api/v1/g/{slug}/scores

Legt einen Notensatz an, mit neuem Stück oder einem vorhandenen.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Body:** [`ScoreSetInput`](modelle.md#scoresetinput). Mit `piece_id` wird das vorhandene Stück verwendet und alle Stückfelder (`title`, `composer` …) werden ignoriert. Ohne `piece_id` ist `title` Pflicht. `purchase` (Kaufdaten) ist optional, ebenso `tempo_bpm`, `time_signature` und `musical_key` (nur Code) sowie die Links `publisher_url` und `recording_url` (#530).
- **Antwort `201`:** [`ScoreSetDetail`](modelle.md#scoresetdetail)
- **Fehler:** `404` (`piece_id` gibt es nicht), `422` (kein Titel, falsche Kaufdaten, ein `purchase.purchase_shop` außerhalb der Shop-Liste der Gruppe (#490), Tempo außerhalb 1 bis 400, unbekannter Tonartcode oder ein Link, der keine `http`- oder `https`-Adresse ist), `409` (Archivnummer in der Gruppe vergeben)

### POST /api/v1/g/{slug}/scores/labels

Zeichnet Etiketten mit QR-Code (Kurzlink), Archivnummer und Titel für eine Auswahl von Notensätzen und liefert sie als PDF. Legt fehlende Kurzlinks an.

- **Rolle:** Notenwart (Berechtigung `noten.schreiben`). **Modul:** `noten`.
- **Body:** [`LabelInput`](modelle.md#labelinput). Die Auswahl besteht aus `score_set_ids`; sind keine angegeben, gelten die Filter der Notenliste (`query`, `composer`, `genre`, `status`, `loan`), eingegrenzt durch `archive_from` und `archive_to` (beide inklusive, nur zusammen mit den Filtern). Die Etiketten kommen in natürlicher Reihenfolge der Archivnummern (`A-9` vor `A-10`).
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
- **Body:** [`ScoreSetInput`](modelle.md#scoresetinput), `title` ist Pflicht, `piece_id` wird ignoriert. Eine Ausnahme vom Ersetzen ist `purchase`: Weggelassen (oder `null`) bleiben die gespeicherten Kaufdaten unverändert, gegeben ersetzt es alle vier Felder. Der Beleg bleibt immer (siehe `PUT …/receipt`). Eine zweite Ausnahme sind `tempo_bpm`, `time_signature`, `musical_key`, `publisher_url` und `recording_url` (#530): Sie ändern sich nur, wenn sie im Body stehen (`null` löscht sie), fehlen sie, bleibt der alte Wert.
- **Antwort `200`:** [`ScoreSetDetail`](modelle.md#scoresetdetail)
- **Status:** Hat der Notensatz eine Besetzung (`lineup` nicht leer), wird `status` **ignoriert**: Der Status folgt dann aus den Stimmen (siehe `PUT …/lineup`). So darf die App ein gelesenes `ScoreSetDetail` unverändert zurückschicken.
- **Fehler:** `404`, `422` (kein Titel, falsche Kaufdaten, Tempo außerhalb 1 bis 400, unbekannter Tonartcode oder ein Link, der keine `http`- oder `https`-Adresse ist), `409` (Archivnummer vergeben)
- **Achtung:** Das Stück kann auch anderen Gruppen gehören, eine Änderung gilt für alle, die es verwenden.

### DELETE /api/v1/g/{slug}/scores/{score_set_id}

Löscht den Notensatz samt Stimmen und Kommentaren. Das Stück bleibt im Katalog, solange eine andere Gruppe es nutzt, sonst wird es mit gelöscht.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Antwort `204`**
- **Fehler:** `409`, wenn der Notensatz noch auf einer Setlist steht (`detail` nennt die Setlists, erst dort entfernen) oder wenn er ausgeliehen ist (erst zurücknehmen).

### GET /api/v1/g/{slug}/scores/{score_set_id}/events

Das Protokoll des Notensatzes: wer wann was geändert hat. Einträge sind unveränderlich, ein Irrtum wird mit einer Korrektur als neuem Eintrag richtiggestellt.

- **Rolle:** Notenwart (`noten.schreiben`). **Modul:** `noten`.
- **Query:** `event` (Text, nur dieses Ereignis), `page` (Zahl ab 1, Standard 1, hinter dem Ende kommt die letzte Seite). 25 Einträge je Seite, neueste zuerst.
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
| `part_number` | nein | Stimmnummer 1 bis 99, nur für ältere Clients. Ist `part` gesetzt, hat `part` Vorrang |

Die `role` ergibt sich aus dem Instrument (`score` für die Partitur, sonst `part`). Der Server prüft Inhalt (kein Dateiname) und Größe und vergibt den Namen selbst.
- **Antwort `201`:** [`ScoreFileOut`](modelle.md#scorefileout)
- **Fehler:** `400` (kein gültiges PDF, verschlüsselt, zu groß oder dieselbe Datei ist in diesem Notensatz schon vorhanden), `404` (Instrument unbekannt), `409` mit Fehlercode `quota_exceeded` (Speicher des Kontos voll), `413`, `422` (`part_number` außerhalb 1 bis 99, `part` oder `tuning` zu lang)

### GET /api/v1/g/{slug}/scores/{score_set_id}/files/{file_id}

Lädt eine Stimme herunter.

- **Rolle:** Mitglied (jedes Mitglied darf jede Stimme der Gruppe laden). **Modul:** `noten`.
- **Antwort `200`:** `application/pdf` als Anhang. Der Name steht in `Content-Disposition` (`filename*=utf-8''…`) und entsteht erst beim Ausliefern aus Archivnummer, Titel und Stimme: `<Archivnr>_<Titel>_<Stimme>.pdf`. Ohne Archivnummer entfällt der erste Teil. Dieselbe Angabe steht in `ScoreFileOut.filename`.
- **Query:** `metadata` (Wahrheitswert, Standard `false`, neu, #345). Ohne Angabe liefert der Server die gespeicherten Bytes unverändert: `sha256` und `size_bytes` aus `SyncFile` (bzw. `size_bytes` aus `ScoreFileOut`) beschreiben genau diese Datei, die App darf die Prüfsumme des Downloads damit vergleichen.
- **Metadaten (`metadata=true`):** Der Server liefert eine Kopie des PDFs, in deren Info-Dictionary die Daten des Notensatzes stehen: `Title` = Titel des Stücks, `Author` = Komponist und Arrangeur (kommagetrennt), `Subject` = Genre, `Keywords` = Stimmbezeichnung (Instrument, Stimmung, Stimme), die Tags des Stücks und, wenn eine Dauer gesetzt ist, `duration:<Sekunden>` (der Sonderschlüssel von forScore). Kommas innerhalb eines Werts werden zu Leerzeichen. Die gespeicherte Datei bleibt unverändert. Die Kopie hat eine andere Prüfsumme und meist eine andere Größe als die gespeicherte Datei: `Content-Length` kann von `size_bytes` abweichen (größer durch das angehängte Update, bei einer reparierten Datei, die der Server ganz neu schreibt, auch gleich oder kleiner) und `sha256` gilt nicht für die Kopie. Kann der Server die Metadaten nicht schreiben (Passwortschutz, nicht lesbare Datei), liefert er die gespeicherte Datei unverändert. Der `ETag` ist ein stabiler Schlüssel der Kopie, er ändert sich nur, wenn sich Datei oder Metadaten ändern, eine unterbrochene Ladung lässt sich mit `If-Range` fortsetzen.
- **Range:** `Range: bytes=<start>-` funktioniert (Antwort `206`), bezogen auf die gelieferten Bytes, also mit `metadata=true` auf die Kopie.
- **Fehler:** `404` (unbekannt, die Datei fehlt im Speicher des Servers, fremde Gruppe oder das Modul `noten` ist für die Gruppe ausgeschaltet)

### PUT /api/v1/g/{slug}/scores/{score_set_id}/lineup

Setzt die Besetzung des Notensatzes, also welche Instrumente mit wie vielen Stimmen ein vollständiger Notensatz hat (Trompete in B mit 3 erwartet die Stimmen 1 bis 3). Ein Instrument darf mehrmals vorkommen, aber nur einmal je Stimmung (Klarinette in B und Klarinette in Es). Die Stimmen einer Zeile nennt `parts` (auch `Solo` oder `1+2`), ältere Clients senden `part_count`, dann gilt `parts` = `1` bis `part_count`; sind beide gesetzt, gewinnt `parts`. Ersetzt die bisherige Besetzung vollständig.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Body:** [`LineupInputBody`](modelle.md#lineupinputbody), `lines` als vollständige Liste. Eine leere Liste entfernt die Besetzung, der Status bleibt dann wie er ist und wird wieder von Hand gesetzt.
- **Antwort `200`:** [`ScoreSetDetail`](modelle.md#scoresetdetail) mit `lineup` und dem neu berechneten `status`
- **Berechnung:** `complete`, wenn jede Zeile der Besetzung erfüllt ist. `missing`, wenn keine Datei eines Instruments der Besetzung existiert. Sonst `incomplete`. Eine Zeile mit einer Stimme ist erfüllt, sobald es eine Datei des Instruments gibt, gleich mit welcher Nummer. Bei mehreren Stimmen muss jede Bezeichnung aus `parts` vorhanden sein, eine Datei ohne Stimmbezeichnung gilt für alle Stimmen ihres Instruments in derselben Stimmung. Was fehlt, steht in `missing_parts` (und, soweit es Zahlen sind, in `missing`). Die Partitur zählt immer als eine Stimme. Der Status wird bei jeder Änderung neu berechnet: Besetzung setzen, Datei hochladen oder löschen, Import bestätigen.
- **Fehler:** `422`, wenn ein Instrument unbekannt ist oder mit derselben Stimmung zweimal vorkommt (`detail` auf Deutsch); `part_count` außerhalb von 1 bis 99 meldet die Eingabeprüfung ebenfalls mit `422`. `404` für einen fremden Notensatz

### POST /api/v1/g/{slug}/scores/{score_set_id}/lineup/from-files

Macht die vorhandenen Stimmen zur Besetzung: je Instrument die höchste Stimmnummer (1 ohne Nummer und bei der Partitur), Dateien ohne Instrument bleiben außen vor. Ersetzt eine vorhandene Besetzung.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Antwort `200`:** [`ScoreSetDetail`](modelle.md#scoresetdetail)

### PATCH /api/v1/g/{slug}/scores/{score_set_id}/files/{file_id}

Ändert Instrument, Stimmung oder Stimme einer vorhandenen Datei, etwa um einen falschen Import zu korrigieren. Das PDF bleibt unberührt.

- **Rolle:** Notenwart (`noten.schreiben`). **Modul:** `noten`.
- **Body:** [`ScoreFilePatch`](modelle.md#scorefilepatch). Nur gesendete Felder ändern sich, ein nicht gesendetes Feld bleibt wie es ist.
- **Regeln:** Die `role` folgt dem Instrument (`score`, `part`, oder `other` bei `instrument_id` = `null`, „Sonstiges“). Partitur und Sonstiges verlieren Stimmung und Stimme. Hat der Notensatz eine Besetzung, wird der `status` neu berechnet. Protokoll und Offline-Abgleich (`GET /changes`) enthalten die Änderung.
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

- **Rolle:** Mitglied mit der Berechtigung, die das Feld verlangt. Für die Felder des Moduls `noten` ist das `noten.schreiben`, nur `noten.loan_recipient` verlangt `noten.ausleihen`. **Modul:** das Modul des Feldes.
- **Pfad:** `field` ist `<modul>.<feld>`. Derzeit: `noten.composer`, `noten.arranger`, `noten.publisher`, `noten.genre`, `noten.storage_location` und `noten.loan_recipient` (Mitglieder der Gruppe und frühere Freitext-Empfänger). Der Shop hat keine Vorschläge mehr, er wird aus der Shop-Liste gewählt (`GET /g/{slug}/shops`, #490). Im Modul `inventar` unter anderem `inventar.maintenance_provider` (Firmen früherer Wartungen und Reparaturen, Berechtigung `inventar.schreiben`).
- **Query:** `q` (Text, optional, höchstens 200 Zeichen), die Eingabe bis jetzt.
- **Antwort `200`:** Liste von [`SuggestionOut`](modelle.md#suggestionout), höchstens 10. Reihenfolge: Treffer, die mit `q` beginnen, zuerst, dann ähnliche Schreibweisen, dann häufigere. Ohne `q` kommen die meistgenutzten Werte. Komponist, Arrangeur, Verlag und Genre stammen aus den Stücken des eigenen Kontos und des Referenzkatalogs, der Lagerort aus den Notensätzen der Gruppe.
- **Fehler:**
  - `404` bei unbekanntem Feld, ausgeschaltetem Modul oder fehlendem Leserecht des Moduls (das Feld wird nur unter den nutzbaren Modulen gesucht)
  - `403` ohne die Berechtigung des Feldes
  - `422` bei einem `q` über 200 Zeichen
  - `429` bei Überschreiten des Limits „suggest“ (600 je Minute und Nutzer, über `RATE_LIMITS` einstellbar)

---

## Noten: Setlists

Eine **Mappe** (`kind` = `repertoire`) ist eine Setlist für das aktuelle Repertoire: ohne Datum und Ort, sie wird nie gespielt, jeder Notensatz steht nur einmal darin, und ihre Art lässt sich nach dem Anlegen nicht ändern. Mit `sort_mode` = `alphabetical` hält der Server die Stücke zwischen zwei Überschriften nach Titel sortiert. Der Sync (`GET /changes`) liefert Mappen im selben Modell wie Setlists.

Eine **Setlist** ist die geordnete Liste der Stücke für einen Auftritt, mit Zwischenüberschriften. Sie ist **geplant** (`planned`) oder **gespielt** (`played`). Eine gespielte Setlist zeigt den Stand von damals (Snapshot) und ist schreibgeschützt, bis ein Notenwart sie wieder öffnet.

### GET /api/v1/g/{slug}/setlists

Listet alle Setlists und Mappen der Gruppe, ohne Zeilen.

- **Rolle:** Mitglied. **Modul:** `noten`.
- **Parameter:** `kind` (optional, [`SetlistKind`](modelle.md#setlistkind)): nur diese Art, z. B. `repertoire` für die Mappen. Weggelassen: alle.
- **Reihenfolge:** das jüngste Datum der Veranstaltung zuerst, Setlists ohne Datum zuletzt, bei gleichem Datum die zuletzt angelegte zuerst.
- **Antwort `200`:** Liste von [`SetlistSummary`](modelle.md#setlistsummary)

### POST /api/v1/g/{slug}/setlists

Legt eine Setlist an, wahlweise gleich mit Einträgen.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Body:** [`SetlistInput`](modelle.md#setlistinput). Mit `entries` entstehen die Einträge in der angegebenen Reihenfolge, ohne bleibt die Setlist leer.
- **Antwort `201`:** [`SetlistDetail`](modelle.md#setlistdetail)
- **Fehler:** `400` bei ungültigen Einträgen (Überschrift ohne Text, Stück ohne `score_set_id`, Notensatz gehört nicht zur Gruppe oder gibt es nicht). Dann wird **nichts** angelegt. Bei einer Mappe zusätzlich `400`, wenn ein Notensatz mehrfach vorkommt. `422` (kein Name).

### GET /api/v1/g/{slug}/setlists/{setlist_id}

Eine Setlist mit allen Zeilen.

- **Rolle:** Mitglied. **Modul:** `noten`.
- **Antwort `200`:** [`SetlistDetail`](modelle.md#setlistdetail). Geplante Setlists zeigen den aktuellen Stand (Titel und Angaben der Stücke können sich ändern), gespielte den eingefrorenen: dort ist `RowOut.score_set_id` immer `null`, und `tempo_bpm`, `time_signature` und `musical_key` sind bei Snapshots von vor diesen Feldern `null`. Nur Stücke sind nummeriert (`number` ab 1), Überschriften haben `number` = `null`. `total_duration_seconds` zählt Stücke ohne Dauer als 0, `missing_durations` sagt, wie viele das sind.
- **Fehler:** `404`

### PUT /api/v1/g/{slug}/setlists/{setlist_id}

Speichert Angaben und, wenn mitgeschickt, **alle** Einträge in einem Schritt.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Body:** [`SetlistInput`](modelle.md#setlistinput). `entries` weggelassen (oder `null`) lässt die Einträge unverändert, eine leere Liste entfernt alle, eine Liste ersetzt alle (Reihenfolge = Reihenfolge der Liste). Alles wird ganz oder gar nicht gespeichert.
- **Antwort `200`:** [`SetlistDetail`](modelle.md#setlistdetail)
- **Fehler:** `400` (ungültiger Eintrag, nichts wird geändert), `409` (die Setlist ist gespielt, erst `reopen`), `422` (kein Name, oder die Setlist würde zur Mappe bzw. eine Mappe zur Setlist: `kind` ist fest). Bei einer Mappe `400` auch bei Dubletten (ein Notensatz doppelt in `entries`)

### DELETE /api/v1/g/{slug}/setlists/{setlist_id}

Löscht die Setlist mit allen Einträgen, auch eine gespielte.

- **Rolle:** Notenwart. **Modul:** `noten`.
- **Antwort `204`**

### POST /api/v1/g/{slug}/setlists/{setlist_id}/played

Markiert die Setlist als gespielt und friert ihre Zeilen ein.

- **Rolle:** Notenwart. **Modul:** `noten`. **Body:** keiner.
- **Antwort `200`:** [`SetlistDetail`](modelle.md#setlistdetail) mit `status` = `played`, `played_at` und dem Snapshot in `rows`
- **Fehler:** `409`, wenn sie schon gespielt ist oder eine Mappe ist (Mappen werden nie gespielt)

### POST /api/v1/g/{slug}/setlists/{setlist_id}/reopen

Macht eine gespielte Setlist wieder bearbeitbar. Der Snapshot wird beim nächsten „gespielt“ durch den dann aktuellen Stand ersetzt.

- **Rolle:** Notenwart. **Modul:** `noten`. **Body:** keiner.
- **Antwort `200`:** [`SetlistDetail`](modelle.md#setlistdetail) mit `status` = `planned`. Bei einer ohnehin geplanten Setlist ändert sich nichts.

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

### GET /api/v1/g/{slug}/changes

Was sich in der Gruppe seit dem letzten Abgleich geändert hat: neue und geänderte Notensätze (mit allen Dateien und deren Prüfsummen) und Setlists, dazu gelöschte. Die Grundlage der Offline-Mappe der App, siehe [Offline-Abgleich](ablaeufe.md#offline-abgleich).

- **Rolle:** Mitglied. **Modul:** `noten`.
- **Query:** `since` = Cursor aus der vorigen Antwort (weggelassen: vollständiger Abgleich), `limit` = Einträge je Seite, 1 bis 1000, Standard 200 (Notensätze, Setlists und Löschungen zusammen).
- **Antwort `200`:** [`ChangesOut`](modelle.md#changesout). Die Einträge kommen in der Reihenfolge ihrer Änderung, ein Objekt höchstens einmal je Seite mit seinem aktuellen Stand. Ein Notensatz zählt als geändert, wenn sich er selbst, eine seiner Dateien, sein Stück oder seine Ausleihe (Ausgabe, Verlängerung, Rückgabe) ändert, eine Setlist, wenn sich sie selbst, ein Eintrag oder das Stück eines Eintrags ändert. `has_more` wahr heißt: sofort mit `cursor` weiter abfragen.
- **Fehler:** `410` mit `detail` = `{"code": "cursor_expired", "message": "…"}`, wenn der Cursor zu alt ist (Löschungen werden 90 Tage aufbewahrt), nicht zu dieser Gruppe passt oder unlesbar ist. Die App macht dann einen vollständigen Abgleich ohne `since`. `422` für ein `limit` außerhalb des Bereichs.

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
- **Fehler:** `409` (keine Stimme der eigenen Instrumente, nichts zu laden, oder die Stimmen sind zusammen größer als 500 MB und damit auch für den Worker zu groß, `detail` ist ein deutscher Text), `404` (unbekannt, eine Datei fehlt im Speicher oder `part` unbekannt), `403` (`part` ohne `noten.schreiben`), `422` (unbekanntes `format` oder `since` ist kein Datum)

### GET /api/v1/g/{slug}/folder/{setlist_id}/forscore

Die Mappe als forScore-Setlist (`.4ss`) zum Öffnen in forScore (neu, #392).

- **Rolle:** Mitglied (für die eigenen Instrumente), mit `part` zusätzlich `noten.schreiben`. **Modul:** `noten`.
- **Query:** `pdfs` (Wahrheitswert, Standard `true`): Mit `true` enthält die Datei die PDFs, mehrere Dateien einer Stimme sind zusammengefügt. Das zählt als Download und unterliegt dem Rate-Limit `forscore` (10 Aufrufe je 60 Sekunden und Benutzer, danach `429`). Mit `false` enthält sie nur die Zeilen, forScore verbindet sie über gleiche Dateinamen mit PDFs, die schon auf dem Gerät liegen.
- **Query:** `part` (optional): wie bei `GET …/folder/{setlist_id}`, nur mit `noten.schreiben`.
- **Query:** `since` (Datum `YYYY-MM-DD`, optional, neu, #408): wie bei `GET …/folder/{setlist_id}`. Die forScore-Setlist heißt dann „<Setlist> – neu seit TT.MM.JJJJ“ (`….4ss`) und ist in forScore eine eigene Setlist neben der ganzen Mappe. Überschriften ohne neue Stücke entfallen, bei Repertoire-Mappen bleibt das Inhaltsverzeichnis der ganzen Mappe der erste Eintrag.
- **Query:** `background` (Wahrheitswert, Standard `false`, neu, #408): wie bei `GET …/download`, wirkt nur mit `pdfs=true`. Ein großer Export, der noch nicht gebaut ist, antwortet mit `202` und [`FolderExportOut`](modelle.md#folderexportout) samt `Location`. Das Rate-Limit `forscore` gilt auch für diesen Aufruf.
- **Antwort `200`:** `application/octet-stream` als Anhang, `Content-Disposition` mit dem Namen der Setlist (`<Setlist>.4ss`, mit `part` `<Setlist> – <Stimme>.4ss`). Jede Stimme ist eine Zeile „<Stück> – <Stimme>“ mit Titel, Komponist, Genre, Stichwörtern, Schwierigkeit, Dauer, Tempo, Taktart, Tonart, Label (Instrument) und Bibliothek (Gruppe). Ein Stück ohne Stimme und jede Überschrift der Setlist stehen als Trenner darin. Bei gespielten Setlists kommen Titel und Angaben aus dem Snapshot.
- **Inhaltsverzeichnis (#408):** Bei Repertoire-Mappen (`kind` = `repertoire`) ist es der erste Eintrag der forScore-Setlist, andere Setlists bleiben unverändert.
- **Fehler:** `409` (keine Stimme, oder die PDFs sind zusammen größer als 100 MB, mit `background=true` erst über 500 MB, `detail` ist ein deutscher Text), `404` (Datei fehlt im Speicher, Nicht-Mitglied, fremde Gruppe oder Setlist, Modul aus, unbekannte `part`), `403` (`part` ohne `noten.schreiben`), `422` (`since` ist kein Datum), `429` (Rate-Limit, nur mit `pdfs=true`)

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
- **Fehler:** `400` (Datei nicht lesbar, leer oder zu groß, `mapping` kein JSON-Objekt oder mit unbekanntem Feld oder unbekannter Spalte, Pflichtfeld `title` nicht zugeordnet, Grenzen überschritten), `409` (eine Archivnummer wurde während des Anlegens vergeben, nichts wurde angelegt), `413`, `429` bei zu vielen Uploads desselben Nutzers (Begrenzung „upload“, gemeinsam mit den übrigen Uploads, `Retry-After` nennt die Sekunden)

## Noten: forScore-Abgleich

Gleicht ein forScore-Backup (`.4sb`) oder einen Setlist-Export (`.4ss`) mit dem Bestand der Gruppe ab (#391). Es entstehen **keine Notensätze**: Werke ohne Notensatz werden nur gemeldet. Geschrieben werden leere Felder vorhandener Stücke und, auf Wunsch, Setlists als Entwurf. Ablauf für die App: [forScore-Backup mit dem Bestand abgleichen](ablaeufe.md#forscore-backup-mit-dem-bestand-abgleichen).

Allgemeine Regeln für beide Endpunkte:

- **Rechte:** Berechtigung `noten.schreiben` (Notenwart). Ohne sie `403`, für Nicht-Mitglieder `404`. Ist das Modul `noten` in der Gruppe ausgeschaltet, antworten beide mit `404`. In einem nur lesbaren Konto (`read_only`) ist Schreiben gesperrt.
- **Begrenzung:** beide zählen zur Begrenzung „upload“ (gemeinsam mit den übrigen Uploads), bei Überschreitung `429` mit `Retry-After`.
- **Fehlerformat:** `400` mit deutschem `detail`, den die App anzeigen kann. Ungültige Typen (falsche UUID, Pflichtfeld fehlt) beantwortet `422`.

### POST /api/v1/g/{slug}/forscore-sync/read

Liest die forScore-Datei in JSON. Die Datei wird nicht gespeichert, PDFs eines Exports werden verworfen.

- **Rolle:** Notenwart (`noten.schreiben`). **Modul:** `noten`.
- **Body:** `multipart/form-data` mit dem Feld `file` (`.4sb` oder `.4ss`).
- **Antwort `200`:** [`SourceRead`](modelle.md#sourceread). `source` wird unverändert an `POST /forscore-sync` zurückgegeben. `library` und `setlists` sind Vorschläge: die Bibliothek, die wie die Gruppe heißt, sonst die größte; bei einem Setlist-Export dessen Setlist, bei einem Backup keine.
- **Fehler:** `400`, wenn die Datei keine forScore-Datei oder zu groß ist, `429` beim Limit. Ein Backup mit PDFs ist hier kein Fehler, anders als bei `POST /g/{slug}/imports`, das Backups mit `400` ablehnt.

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
| `dry_run` | nein | `true` (Standard) berichtet nur, `false` schreibt |

- **Entscheidung je Werk** ([`WorkDecision`](modelle.md#workdecision)): `score_set_id` weggelassen behält die automatische Zuordnung, `null` ordnet das Werk keinem Notensatz zu, eine UUID wählt einen Notensatz der Gruppe. `take` nennt die Feldnamen, deren forScore-Wert einen abweichenden Wert in Tutti ersetzt. Leere Felder werden immer gefüllt, abweichende bleiben sonst unberührt.
- **Schreiben (`dry_run: false`):** Alles in einer Transaktion. Die gewählten Setlists entstehen als **Entwurf** (Status `geplant`, Typ Konzert), Zeilen zu Werken mit Notensatz verweisen darauf, die übrigen werden Hinweiszeilen (Überschriften): „Nicht zugeordnet: <Titel>“ für ein unsicheres Werk (Kandidaten, aber keine Wahl), „Nicht im Bestand: <Titel>“ für ein Werk ohne Kandidaten. Werke ohne Notensatz bleiben unberührt.
- **Antwort `200`:** [`SyncResultOut`](modelle.md#syncresultout). Mit `dry_run` sind `pieces_changed` = 0 und `created_setlist_ids` leer, der Bericht zeigt, was geschehen würde.
- **Fehler:** `400` bei kaputtem `source`, unbekannter Bibliothek, einer Setlist, die es in der Datei oder der gewählten Bibliothek nicht gibt, oder einem Notensatz einer anderen Gruppe (auch in `decisions`) oder einer Quelle über den Grenzen (höchstens 5000 Dateien, 500 Setlists, 1000 Zeilen je Setlist und 20000 Zeilen über alle Setlists zusammen). `429` beim Limit.

---

## Import-Assistent

Der Import-Assistent zerlegt PDFs (einzelne Stimmen oder ein Gesamt-PDF) in Stimmen. Das Hochladen erzeugt einen **Auftrag**, der im Hintergrund läuft: Text der Seitenköpfe lesen (Textebene oder OCR), Seiten Stimmen zuordnen, Titel, Komponist und Arrangeur vorschlagen. Danach prüft ein Notenwart das Ergebnis und bestätigt es. Erst die Bestätigung speichert Notensätze und Stimmen. Ablauf: [ablaeufe.md](ablaeufe.md#import-assistent).

### GET /api/v1/g/{slug}/imports

Listet die Aufträge der Gruppe, den neuesten zuerst.

- **Rolle:** Notenwart. **Modul:** `import`.
- **Antwort `200`:** Liste von [`ImportJobOut`](modelle.md#importjobout)

### POST /api/v1/g/{slug}/imports

Lädt ein oder mehrere PDFs oder forScore-Setlist-Exporte hoch, je PDF entsteht ein Auftrag in der Warteschlange.

- **Rolle:** Notenwart. **Modul:** `import`.
- **Body:** `multipart/form-data` mit dem Feld `files` (mehrfach für mehrere Dateien). Jede Datei muss ein gültiges, nicht verschlüsseltes PDF oder ein forScore-Setlist-Export sein (siehe unten). Optional das Feld `target_score_set_id` (UUID eines Notensatzes der Gruppe): Alle Aufträge dieses Aufrufs merken sich den Notensatz als Ziel, `ImportJobOut.target_score_set_id` nennt ihn und `target_score_sets` der Prüfung bietet ihn zuerst an. Für die PDFs eines forScore-Exports gilt `target_score_set_id` nicht.
- **forScore-Setlist-Export (`.4ss`, #390):** Erkannt wird er an der Endung `.4ss` oder an gzip-Daten. Je `.4ss` entsteht eine **geplante Setlist** (Typ Konzert, Name = Dateiname ohne `.4ss`): Trenner werden Überschriften, jedes Stück zunächst eine Hinweiszeile „Noch nicht importiert: <Titel>“, Zeilen ohne PDF im Export heißen „Ohne PDF im Export: <Titel>“. Je PDF im Export entsteht ein Auftrag mit `source` = `forscore` und `setlist_id` der Setlist. Die Aufträge stehen in der Antwortliste. Wer einen Export hochlädt, braucht zusätzlich die Berechtigung `noten.schreiben`.
- **Antwort `201`:** Liste von [`ImportJobOut`](modelle.md#importjobout) mit `status` = `queued`, in der Reihenfolge der Dateien (bei einem Export die Aufträge seiner PDFs an der Stelle der Datei)
- **Fehler:** `400`, wenn eine Datei kein gültiges PDF oder zu groß ist (`detail` nennt den Dateinamen). Dateien davor bleiben angenommen, ab der fehlerhaften wird nichts mehr verarbeitet. `404`, wenn `target_score_set_id` kein Notensatz der Gruppe ist (dann wird nichts angenommen). `400` auch für ein forScore-Backup (`.4sb`, wird nicht angenommen, nur Setlist-Exporte `.4ss`; der Text verweist auf den [forScore-Abgleich](#noten-forscore-abgleich)), für einen kaputten `.4ss`-Export und für einen Export mit mehr als 200 PDFs (dann entsteht keine Setlist). `403`, wenn ein Setlist-Export ohne `noten.schreiben` hochgeladen wird (aus dem Export wird nichts angelegt, Dateien davor bleiben angenommen). `409` mit Fehlercode `quota_exceeded`, wenn der Speicher oder die Importseiten des Monats aufgebraucht sind (Dateien davor bleiben angenommen; ist das Kontingent schon vor einem Export voll, entsteht keine Setlist, läuft es mitten im Export aus, bleiben die Setlist und die bis dahin angelegten Aufträge bestehen). `413` bei zu großer Gesamtanfrage.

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
- **Antwort `201`:** [`Confirmed`](modelle.md#confirmed). Der Auftrag und das hochgeladene PDF sind danach gelöscht, weitere Aufrufe zu ihm ergeben `404`.
- **Fehler:** `400` mit deutschem `detail` bei ungültiger Eingabe, fremdem Zielnotensatz oder vergebener Archivnummer. Dann wird **nichts** gespeichert und der Auftrag bleibt für einen neuen Versuch erhalten. `409`, solange der Auftrag nicht `done` ist.

---

## Inventar: Gegenstände und Kategorien

Das Inventar einer Gruppe hat feste **Bereiche** (`instrument`, `clothing`, `office`, `technology`, `event`, `other`, siehe [`AreaOut`](modelle.md#areaout)), jeder mit eigenen Zusatzfeldern, die im Feld `details` eines Gegenstands stehen. Innerhalb eines Bereichs ordnen **Kategorien** die Gegenstände. Die API benutzt dieselben Dienste wie die Weboberfläche.

**Brechende Änderung (03.12.2026, #466):** Der Bereich `sheet_music` („Noten & Zubehör“, Pfad `sheet-music`, Zusatzfelder `kind`, `title`, `publisher`) heißt jetzt `office` („Büromaterial“, Pfad `office-supplies`, einziges Zusatzfeld `kind` „Art“, Standardkategorie „Büromaterial“ mit Präfix `BM`). Das gilt überall, wo ein Bereich vorkommt: `area` in Gegenständen und Filtern, Importrolle `area:office`, Zählungen, Export, Statistikschlüssel `inventar.items_office` und `inventar.value_office` sowie der Leihbedingungs-Bereich `inventar.office`. Tutti ist in der Alpha, die Änderung geschah mit ausdrücklicher Erlaubnis ausnahmsweise innerhalb von `/api/v1`. Die Migration hat vorhandene Gegenstände umgezogen (Titel und Verlag stehen jetzt in der Bemerkung) und erzwingt einen vollständigen Offline-Abgleich. Ältere Kontoexporte lassen sich weiter importieren, der frühere Schlüssel wird auf `office` abgebildet.

**Brechende Änderung (03.12.2026, #494):** Der Bereich `uniform` („Uniformen“, Pfad `uniforms`) heißt jetzt `clothing` („Bekleidung“, Pfad `clothing`), weil Polos, Shirts, Hosen und Helme dazukommen. Zusatzfelder (`size`, `colour`, `cut`), Kürzel `U` und Standardkategorie „Uniform“ bleiben. Das gilt überall, wo ein Bereich vorkommt: `area` in Gegenständen, Kategorien und Filtern (auch der Standard von `GET …/inventory/sizes`), Importrolle `area:clothing`, Zählungen, Export, Etiketten, Statistikschlüssel `inventar.items_clothing` und `inventar.value_clothing` sowie der Leihbedingungs-Bereich `inventar.clothing`. Der alte Schlüssel `uniform` wird in der API nicht mehr angenommen (`422` bzw. `404` wie jeder unbekannte Bereich). Tutti ist in der Alpha, die Änderung geschah mit ausdrücklicher Erlaubnis ausnahmsweise innerhalb von `/api/v1`. Die Migration 0064 hat alle gespeicherten Schlüssel umgezogen und erzwingt einen vollständigen Offline-Abgleich. Ältere Kontoexporte und Inventarlisten lassen sich weiter importieren, `uniform` wird auf `clothing` abgebildet. Alte Adressen der Weboberfläche unter `/g/{slug}/inventory/uniforms…` leiten mit `308` auf `…/clothing…` weiter.

**Brechende Änderung (03.12.2026, #490):** Hersteller, Modell und Standort eines Gegenstands und der Shop in den Kaufdaten von Gegenständen und Notensätzen sind kein Freitext mehr. Sie werden nur noch aus Listen gewählt, die die Gruppe pflegt (`GET` und `PUT /g/{slug}/inventory/value-lists`, `GET` und `PUT /g/{slug}/shops`). Wer beim Anlegen oder Ändern einen Wert außerhalb der Liste sendet, bekommt `422` (`POST` und `PATCH …/inventory/items`, `POST` und `PUT …/scores`); ein Wert, den das Objekt schon hatte, bleibt erlaubt, bis jemand ihn ändert. Ein Modell braucht einen Hersteller aus der Liste und muss in dessen Modellliste stehen. Importe lehnen nie ab, sie tragen unbekannte Werte in die Listen ein. Die Vorschlagsfelder `inventar.manufacturer`, `inventar.model`, `inventar.location`, `inventar.purchase_shop` und `noten.purchase_shop` von `GET /g/{slug}/suggest/{field}` entfallen (`404`). Die Migration 0065 füllt die Listen aus den vorhandenen Werten (höchstens 200 je Liste, die häufigsten), sodass nach dem Update niemand ausgesperrt ist. Kontoexporte tragen die Listen unter `value_lists`, ältere Exporte lassen sich weiter importieren. Tutti ist in der Alpha, die Änderung geschah mit ausdrücklicher Erlaubnis ausnahmsweise innerhalb von `/api/v1`.

**Brechende Änderung (04.12.2026, #512):** Kategorien haben kein Feld `size_label` („Größenangabe“) mehr. Es fehlt in den Antworten von `GET …/inventory/sizes` und den Kategorien unter `…/inventory/items`; in Eingaben wird es ignoriert. Größen heißen überall „Größe“. Die Migration 0067 verwirft die gespeicherten Werte, ältere Kontoexporte lassen sich weiter importieren. Tutti ist in der Alpha, die Änderung geschah mit ausdrücklicher Erlaubnis ausnahmsweise innerhalb von `/api/v1`.

**Brechende Änderung (05.12.2026, #527):** Die Einheit eines Gegenstands (`unit`) ist kein Freitext mehr, sondern eine geschlossene Liste je Kategorie (`value_options.unit`). „Stück“ (oder leer) ist immer erlaubt. Eine andere Einheit gibt beim Anlegen und Ändern (`POST` und `PATCH …/inventory/items`) `422` am Feld `unit`, außer die Kategorie nennt `unit` in `free_fields` („Andere Einheiten erlauben“) oder der Gegenstand hatte genau diese Einheit schon. Ohne Kategorie ist nur „Stück“ möglich. Der Server speichert die Einheit in der Schreibweise der Liste (`paar` wird `Paar`). Kontoexporte tragen die Liste mit, ältere Exporte lassen sich weiter importieren. Tutti ist in der Alpha, die Änderung geschah mit ausdrücklicher Erlaubnis ausnahmsweise innerhalb von `/api/v1`.

Allgemeine Regeln für alle Endpunkte dieses Abschnitts:

- **Rechte:** Lesen braucht `inventar.lesen`, Schreiben `inventar.schreiben`. Fehlt die Berechtigung, antwortet der Server mit `403`. Ist das Modul `inventar` in der Gruppe ausgeschaltet, antworten alle Endpunkte mit `404`. Ein Nicht-Mitglied bekommt `404`. In einem nur lesbaren Konto (`read_only`) sind alle schreibenden Aufrufe `403`.
- **Eigene und freigegebene Gegenstände:** Die Gruppe sieht ihre eigenen Gegenstände und die, die andere Gruppen des Kontos ihr freigeben (siehe [Freigaben](#inventar-freigaben)). Freigegebene tragen `shared: true`, `owner_name` und `share_level`. Ein Gegenstand, den die Gruppe nicht sieht, auch ein Gegenstand einer fremden Gruppe, antwortet mit `404`. Was ein Mitglied mit einem freigegebenen Gegenstand tun darf, steht in `permissions` des Gegenstands (Stufe der Freigabe und eigene Rechte). Ändern, Aussondern und Wieder aufnehmen eines freigegebenen Gegenstands brauchen die Stufe `write` und `inventar.schreiben`, sonst `403`. Löschen kann nur die primäre Gruppe.
- **Kaufdaten:** `purchase` steht in der Ausgabe nur, wenn das Mitglied den Gegenstand ändern darf (`inventar.schreiben` in `permissions`), sonst ist es `null`.
- **Fehlerformat:** `detail` ist bei `403`, `409` und den vom Dienst abgelehnten Werten ein deutscher Text, den die App anzeigen kann. Ungültige Typen und Formate (Pflichtfeld fehlt, falsche UUID) beantwortet `422` mit der Liste der Validierungsfehler (siehe README). `409` heißt: Wert schon vergeben oder Zustand passt nicht.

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
| `origin` | `own`, `shared` | Nur eigene bzw. von anderen Gruppen freigegebene. Leer oder weggelassen beide |
| `status` | `retired`, `all`, `issued`, `available`, `repair` | Leer oder weggelassen nur Gegenstände in Benutzung, `retired` nur ausgesonderte, `all` beide, `issued` nur Gegenstände in Benutzung mit offener Ausgabe, `available` nur solche ohne offene Ausgabe (jeweils egal, welche Gruppe ausgegeben hat), `repair` nur Gegenstände in Benutzung mit offener oder laufender Reparatur (`ItemOut.in_repair`) |
| `size` | Text | Nur Gegenstände mit dieser Größe (Zusatzfeld `size`, z. B. bei Bekleidung). Genauer Vergleich, Groß- und Kleinschreibung und Leerzeichen am Rand zählen nicht. Leer oder weggelassen alle Größen |
| `cut` | Text | Nur Gegenstände mit diesem Schnitt (Zusatzfeld `cut`, bei Bekleidung, z. B. `Herren`, #493). Vergleich wie bei `size`. Leer oder weggelassen alle Schnitte |
| `name` | Text | Nur Gegenstände mit genau dieser Bezeichnung (`SizeRowOut.name`). Groß- und Kleinschreibung und mehrfache Leerzeichen zählen nicht. Anders als `q` kein Teilstring. Leer oder weggelassen alle |
| `sort` | `number`, `name`, `category`, `condition`, `location`, `checked` | Reihenfolge, Standard `number` |
| `page` | Zahl ab 1 | Seite, Standard 1, höchstens 100000 |
| `per_page` | Zahl | Einträge je Seite: 10, 25, 50 oder 100, Standard 25 |

- **Antwort `200`:** [`ItemPage`](modelle.md#itempage). `total` ist die Zahl aller Treffer über alle Seiten.
- **Fehler:** `422` bei unbekanntem `area`, `origin`, `status` oder `sort`, bei einem `per_page`, der nicht 10, 25, 50 oder 100 ist, bei ungültigem `condition` oder `category_id` und bei `page` unter 1 oder über 100000.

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
- **Spalten:** zuerst die Spalten, die der Excel-Import wiedererkennt, sodass die Datei unverändert wieder importiert werden kann: Inventarnummer, Bereich, Kategorie, Bezeichnung, Hersteller, Modell, Seriennummer, Anzahl, Einheit, Zustand, Standort, Letzte Prüfung, Wiederbeschaffungswert, Anschaffungsdatum, Anschaffungswert, Händler, Rechnungsnummer, Zugeordnet an, Ausgabedatum, Geplante Rückgabe, Bemerkungen. Danach die Zusatzfelder des Bereichs (ohne `area` die Zusatzfelder aller Bereiche, jedes einmal), zuletzt Status (`Verfügbar`, `Teilweise ausgegeben`, `Ausgegeben`, `In Reparatur`, `Leer` für einen Bestand mit Menge 0, `Ausgesondert`), Ausgesondert am, Grund der Aussonderung und Gehört zu (Gruppe, der ein freigegebener Gegenstand gehört).
- **Rechte im Inhalt:** Die Datei enthält nur, was auch die Liste zeigt. Anschaffungsdatum, Anschaffungswert, Händler und Rechnungsnummer sind nur mit Schreibrecht am Gegenstand gefüllt (bei freigegebenen Gegenständen zählt die Freigabestufe). „Zugeordnet an“, Ausgabedatum und Geplante Rückgabe nur mit Ausgaberecht und nur, wenn die eigene Gruppe den Gegenstand ausgegeben hat. Sonst sind die Zellen leer.
- **Fehler:** `403` ohne `inventar.lesen`, `404` für ein Nicht-Mitglied oder bei ausgeschaltetem Modul, `422` bei unbekanntem `format`, `area`, `category`, `condition`, `origin`, `status` oder `sort` (anders als die Weboberfläche, die unbekannte Werte ignoriert), bei ungültiger `id` und bei mehr als 20000 Gegenständen (`detail` nennt die Grenze, dann filtern), `429` über der Begrenzung „export“ (30 je 60 Sekunden und Nutzer, gemeinsam mit dem Export der Weboberfläche, `Retry-After` nennt die Sekunden).

### GET /api/v1/g/{slug}/inventory/sizes

Zählt den Bestand je Kategorie, Bezeichnung und Größe, zum Beispiel für die Frage „Welche Uniformjacken sind in Größe 52 frei?“. Die Weboberfläche hat dafür keine eigene Seite, sie filtert die Liste der Bekleidung nach Größe und Status.

- **Rolle:** Mitglied mit `inventar.lesen`. **Modul:** `inventar` (ausgeschaltet: `404`).
- **Query:**

| Parameter | Typ | Bedeutung |
|---|---|---|
| `area` | Text | Bereich mit Größen, höchstens 32 Zeichen, Standard `clothing`. Bisher hat nur `clothing` Größen |

- **Antwort `200`:** [`SizesOut`](modelle.md#sizesout). Gezählt werden die Gegenstände in Benutzung, die die Gruppe sieht (eigene und freigegebene), ein Bestand mit seiner Menge. `free` ist, was verfügbar ist: weder ausgegeben noch in Reparatur und eigen oder mit Stufe `issue` oder `write` freigegeben (nur lesend freigegebene Stücke zählen nur in `total`). Ein Bestand (z. B. zehn Krawatten) zählt mit seiner Menge als frei, bis Einheiten ausgegeben sind. Die Zahlen hängen von den Rechten ab: `free` und `issued` sind ohne `inventar.ausgeben` `null`, `in_repair` ist ohne `inventar.ausgeben` und ohne `inventar.schreiben` `null`. `total` sieht jeder Leser.
- **Fehler:** `403` ohne `inventar.lesen`, `404` für ein Nicht-Mitglied. `422` für einen Bereich ohne Größen (auch unbekannt), `detail` „In diesem Bereich gibt es keine Größen.“

### GET /api/v1/g/{slug}/inventory/items/by-number/{inventory_number}

Findet einen Gegenstand über die Inventarnummer auf seinem Etikett, zum Beispiel wenn ein Etikett keinen lesbaren QR-Code hat. Groß- und Kleinschreibung zählen nicht, Leerzeichen am Rand werden ignoriert.

- **Rolle:** Mitglied mit `inventar.lesen`. **Modul:** `inventar`.
- **Pfad:** `inventory_number` darf Schrägstriche enthalten (`A/12` ist ein gültiger Wert und steht unverändert im Pfad, Sonderzeichen sonst URL-kodiert). Inventarnummern haben höchstens 32 Zeichen, ein längerer Wert findet nichts und antwortet mit `404`.
- **Reihenfolge:** Passt ein eigener Gegenstand, kommt er zuerst und gewinnt, auch wenn andere Gruppen einen Gegenstand mit derselben Nummer freigeben. Nummern sind nur innerhalb einer Gruppe eindeutig.
- **Antwort `200`:** [`ItemOut`](modelle.md#itemout). Gesucht wird auch unter ausgesonderten Gegenständen, `retired_on` zeigt es.
- **Fehler:** `404`, wenn die Gruppe keinen Gegenstand mit der Nummer sieht (auch bei mehr als 32 Zeichen). `409`, wenn die Gruppe keinen eigenen Gegenstand mit der Nummer hat, aber freigegebene mehrerer Gruppen passen, die App soll dann in der Liste suchen (`q`).

### POST /api/v1/g/{slug}/inventory/labels

Zeichnet Etiketten mit QR-Code (Kurzlink), Inventarnummer und Name für eine Auswahl eigener Gegenstände und liefert sie als PDF. Legt fehlende Kurzlinks an. Formate wie bei `GET /labels/layouts`.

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
- **Fehler:** `422` auch für `manufacturer`, `model`, `location` oder `purchase.purchase_shop` außerhalb der Listen der Gruppe (siehe `GET …/inventory/value-lists`, #490). `409`, wenn die Inventarnummer in der Gruppe schon vergeben ist (Groß- und Kleinschreibung zählen nicht). `422` bei unbekanntem `area`, einer Kategorie, die nicht zum Bereich oder zur Gruppe passt, einem Zusatzfeld, das der Bereich nicht kennt, einer letzten Prüfung oder einem Kaufdatum in der Zukunft, einem Instrument, das es nicht gibt (nur Bereich `instrument`), einer Größe (`details.size`) außerhalb der `size_options`, einer Farbe (`details.colour`) oder einem Schnitt (`details.cut`, #493) außerhalb von `value_options.colour` bzw. `value_options.cut` der Kategorie, solange das Feld nicht in `free_fields` der Kategorie steht (ohne Kategorie ist kein Wert möglich), einer Prüfart (`check_kind`) außerhalb der `check_kinds` oder einem Prüfintervall (`check_interval_months`) außerhalb der `check_intervals` der Kategorie (ohne Kategorie ist keines möglich), einer Einheit (`unit`) außer „Stück“, die nicht in `value_options.unit` der Kategorie steht, solange `unit` nicht in `free_fields` steht (ohne Kategorie nur „Stück“, #527), oder zu langen oder ungültigen Werten. Werte einer Werteliste und Prüfarten speichert der Server in der Schreibweise der Liste (Groß- und Kleinschreibung).

### PATCH /api/v1/g/{slug}/inventory/items/{item_id}

Ändert einen Gegenstand. Nur die gesendeten Felder ändern sich, was fehlt, bleibt.

- **Rolle:** Mitglied mit `inventar.schreiben`, bei einem freigegebenen Gegenstand zusätzlich Stufe `write` der Freigabe. **Modul:** `inventar`.
- **Body:** [`ItemPatch`](modelle.md#itempatch). Regeln:
  - Ein Feld, das fehlt, bleibt unverändert. Ein Feld mit `null` wird geleert. Das gilt nicht für `name` und `quantity`: Dort ist `null` ein Fehler (`422`).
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
  - `409` bei einer Inventarnummer, die in der Gruppe des Gegenstands schon vergeben ist, und wenn der Gegenstand schon zu einem anderen Satz gehört (erst mit `parent_id: null` herausnehmen, dann den neuen Hauptgegenstand setzen).
  - `422` am Feld `quantity` bei einer Menge unter den ausgegebenen Einheiten eines Bestands („N Stück sind ausgegeben, die Menge kann nicht darunter liegen. …“),
  - `422` bei `name` oder `quantity` mit `null`, einer Kategorie, in die die Gruppe den Gegenstand nicht verschieben darf („In diese Kategorie kann deine Gruppe den Gegenstand nicht verschieben.“), einer letzten Prüfung oder einem Kaufdatum in der Zukunft, bei `parent_id` eines Hauptgegenstands, den es in der Gruppe nicht gibt (auch einer fremden Gruppe), des Gegenstands selbst, eines Hauptgegenstands, der selbst Teil oder ausgesondert ist, eines Gegenstands, der selbst Teile hat, ausgesondert oder kein Einzelstück ist, bei `quantity` über 1 für einen Gegenstand eines Satzes, einer neuen Größe (`details.size`), Farbe (`details.colour`) oder einem neuen Schnitt (`details.cut`) außerhalb der Liste der Kategorie, solange das Feld nicht in `free_fields` steht (ohne Kategorie ist kein neuer Wert möglich; der unveränderte bisherige Wert des Gegenstands bleibt erlaubt), einer neuen Einheit (`unit`) außer „Stück“ außerhalb von `value_options.unit` unter derselben Bedingung (#527) und sonst ungültigen Werten. Werte einer Werteliste speichert der Server in der Schreibweise der Liste.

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
- **Ausleihen:** Die Ausleihen des Gegenstands (offene und zurückgegebene) werden mit gelöscht, ebenso die Freitext-Namen der Empfänger.
- **Anhänge:** Fotos und Dokumente des Gegenstands werden mit gelöscht, samt Dateien und Vorschauen. Der Speicher des Kontos wird wieder frei.
- **Antwort `204`** ohne Inhalt
- **Fehler:** `403` bei einem Gegenstand, den eine andere Gruppe freigibt, auch bei Stufe `write` (Meldung „Nur die Gruppe, der der Gegenstand gehört, kann ihn löschen.“). `404` für einen Gegenstand, den die Gruppe nicht sieht.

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
  - `422` mit deutschem `detail` bei einer leeren, beschädigten oder nicht erlaubten Datei (anderes Format, nicht lesbares PDF, zu viele Pixel, größer als `MAX_UPLOAD_MB`), einem PDF als Foto, `purchase_receipt` bei einem Foto, einem zu langen Titel und bei mehr als 50 Anhängen am Gegenstand.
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
- **Antwort `200`:** `image/jpeg` mit `Cache-Control: private, max-age=86400`, antwortet ebenfalls auf `Range`. `preview_url` in `AttachmentOut` ist nur gesetzt, wenn es eine Vorschau gibt.
- **Fehler:** `404` ohne Vorschau, sonst wie bei der Datei.

### GET /api/v1/g/{slug}/inventory/changes

Was sich im Inventar der Gruppe seit dem letzten Abgleich geändert hat: neue und geänderte Gegenstände (eigene und freigegebene, auch ausgesonderte) und Kategorien, dazu Einträge, die für die Gruppe weg sind. Die Grundlage des Offline-Inventars der App, siehe [Inventar offline abgleichen](ablaeufe.md#inventar-offline-abgleichen). Nur Lesen, Schreiben bleibt online mit den Routen oben.

- **Rolle:** Mitglied mit `inventar.lesen`. **Modul:** `inventar`. Ist das Modul in der Gruppe ausgeschaltet, antwortet der Server mit `404`.
- **Query:** `since` = Cursor aus der vorigen Antwort (weggelassen oder leer: vollständiger Abgleich), `limit` = Einträge je Seite, 1 bis 1000, Standard 200 (Gegenstände, Kategorien und Löschungen zusammen).
- **Antwort `200`:** [`InventoryChangesOut`](modelle.md#inventorychangesout). `items` sind [`ItemOut`](modelle.md#itemout) wie bei `GET …/inventory/items`, also mit `permissions` und `purchase` nach den Rechten des Mitglieds (Kaufdaten nur mit `inventar.schreiben`). `categories` sind [`CategoryOut`](modelle.md#categoryout), nur die eigenen Kategorien der Gruppe, nie die einer Partnergruppe. Ein Objekt steht höchstens einmal je Seite mit seinem aktuellen Stand. `has_more` wahr heißt: sofort mit `cursor` weiter abfragen.
  - **Vollabgleich** (ohne `since`): erst alle Kategorien, dann alle Gegenstände nach `id`, `full` ist auf allen Seiten wahr.
  - **Delta** (mit `since`): Einträge in der Reihenfolge ihrer Änderung. Ein Gegenstand kommt wieder, wenn er geändert wird, ausgegeben oder zurückgenommen wird, Wartung oder einen Kurzlink (`short_code`) bekommt, ein Teil in seinen Satz kommt oder geht, sich Nummer, Kategorie oder Gruppe eines Teils oder des Hauptgegenstands ändern oder seine Kategorie umbenannt wird oder ein anderes Prüfintervall bekommt, und wenn ein Foto oder Dokument des Gegenstands hinzukommt, sich ändert oder entfällt. `ItemOut.attachments` im Delta zeigt nur, was das Mitglied sehen darf (Dokumente nur mit `inventar.schreiben`). `deleted` nennt Einträge, die für diese Gruppe weg sind: gelöscht, in eine andere Gruppe umgebucht oder nicht mehr freigegeben, bei Kategorien gelöscht.
- **Fehler:** `410` mit `detail` = `{"code": "cursor_expired", "message": "…"}`, wenn der Cursor unlesbar ist, aus der Zukunft stammt oder älter ist als der Stand, ab dem die Gruppe Änderungen noch kennt. Das ist der Fall, wenn gelöschte Einträge nach 90 Tagen entfernt wurden, wenn sich eine Freigabe, ein Modulschalter, ein Kontowechsel oder der Name einer Partnergruppe geändert hat, oder wenn sich die Rechte der Gruppe geändert haben (`rights_version`). Die App macht dann einen vollständigen Abgleich ohne `since`. `422` für ein `limit` außerhalb des Bereichs. `401` ohne gültiges Token, `403` ohne `inventar.lesen`, `404` für ein Nicht-Mitglied und bei ausgeschaltetem Modul.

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
- **Fehler:** `400` mit `detail` „Diese Gruppe gibt es in diesem Konto nicht.“, wenn `recipient_group_id` die Gruppe selbst ist, zu einem anderen Konto gehört oder nicht existiert. Die Meldung ist in allen Fällen gleich, damit nichts verrät, ob es eine Gruppe in einem fremden Konto gibt. `404` mit `detail` „Diese Kategorie gibt es nicht.“, wenn `category_id` keine Kategorie dieser Gruppe ist.

### DELETE /api/v1/g/{slug}/inventory/shares/{share_id}

Nimmt eine Freigabe zurück. Die empfangende Gruppe sieht die Gegenstände, die sie abdeckte, danach nicht mehr, außer eine andere Freigabe deckt sie weiter ab.

- **Rolle:** Mitglied mit `inventar.freigeben`. **Modul:** `inventar`.
- **Antwort `204`** ohne Inhalt
- **Fehler:** `404` für eine Freigabe, die die Gruppe nicht selbst erteilt hat, auch für eine empfangene: Zurücknehmen kann nur die primäre Gruppe.
  `409`, solange die empfangende Gruppe Gegenstände dieser Freigabe ausgegeben hat (`detail` ist ein deutscher Text), die Ausgaben müssen erst zurückgenommen werden.

---

## Inventar: Ausgabe

Gegenstände lassen sich an ein Mitglied oder eine Person ohne Konto ausgeben (Art `inventar.item` der [Ausleihen](#ausleihen), `LoanOut`). Die Routen hier haben Pfade des Moduls, die Kernrouten `/g/{slug}/loans` gelten für diese Art ebenfalls. Regeln:

- **Rechte:** Alle vier Routen verlangen `inventar.ausgeben` (Standardrolle Inventarwart), sonst `403`. Ausgeben eines freigegebenen Gegenstands braucht zusätzlich eine Freigabe der Stufe `issue` oder `write` (`403` mit deutschem `detail`, wenn die Stufe nur `read` ist). Ist das Modul `inventar` ausgeschaltet, antworten alle mit `404`, ebenso für Nicht-Mitglieder.
- **Bestände:** Ein Gegenstand mit `quantity` ungleich 1 (zum Beispiel Krawatten; 0 ist ein leerer Bestand) geht in Teilen an mehrere Empfänger zugleich aus, je Ausgabe eine Ausleihe mit `quantity`. Höchstens die freien Einheiten über alle Gruppen (`ItemOut.free_quantity`), geprüft unter einer Zeilensperre, damit zwei gleichzeitige Ausgaben nicht mehr als den Bestand vergeben. Mehr ist `422` („Es sind nur noch N <Einheit> frei.“), keine freie Einheit `409` („Alle Einheiten sind schon ausgegeben.“). Ein Einzelstück nimmt nur Menge 1. Bestände sind nie Teil eines Satzes. Zurücknehmen geht ganz oder in Teilen (`quantity`), verlorene Einheiten bucht `…/write-off` aus und senkt die Menge des Gegenstands. Ausgesonderte Gegenstände lassen sich nicht ausgeben (`422`). Ablauf: [Bestand teilweise ausgeben](ablaeufe.md#bestand-teilweise-ausgeben).
- **Wem die Ausgabe gehört:** Eine Ausgabe gehört der Gruppe, die sie vorgenommen hat. Nur diese Gruppe listet sie und nimmt den Gegenstand zurück oder verlängert. Eine Gruppe, der der Gegenstand freigegeben ist, sieht an `ItemOut` nur `issued` und `issued_until`, aber kein `loan`. Eine fremde Ausgabe oder eine Ausleihe einer anderen Art (zum Beispiel ein Notensatz) ergibt `404`.
- **Protokoll:** Ausgabe, Verlängerung und Rückgabe stehen im Verlauf der primären Gruppe, auch wenn eine andere Gruppe ausgegeben hat.
- **Empfänger:** wie bei den [Ausleihen](#ausleihen) (`member` bei genauem Treffer auf einen Anzeigenamen, sonst `text`).

### GET /api/v1/g/{slug}/inventory/loans

Listet die offenen (oder zurückgegebenen) Ausgaben von Gegenständen, die die Gruppe ausgegeben hat.

- **Rolle:** Mitglied mit `inventar.ausgeben`. **Modul:** `inventar`.
- **Query:** `recipient` (Text, höchstens 200 Zeichen, Teil des Empfängernamens), `overdue` (Wahrheitswert, nur überfällige, Standard `false`, wirkungslos mit `returned`), `returned` (Wahrheitswert, zurückgegebene statt offene, neueste zuerst, Standard `false`), `limit` (1 bis 200, Standard 50), `offset` (ab 0, Standard 0).
- **Antwort `200`:** [`LoanPage`](modelle.md#loanpage)
- **Fehler:** `403` ohne `inventar.ausgeben`, `404` (Modul aus, Nicht-Mitglied), `422` bei Werten außerhalb des Bereichs

### POST /api/v1/g/{slug}/inventory/items/{item_id}/loans

Gibt einen Gegenstand aus, den die Gruppe sieht (eigen oder freigegeben).

- **Rolle:** Mitglied mit `inventar.ausgeben`, bei einem freigegebenen Gegenstand zusätzlich Stufe `issue` oder `write`. **Modul:** `inventar`.
- **Body:** [`IssueInput`](modelle.md#issueinput). Mit `with_parts: true` gehen die Teile eines Satzes mit: Jedes Teil bekommt eine eigene Ausleihe mit Empfänger, Ausgabe und Termin der Hauptausleihe und lässt sich einzeln zurücknehmen. Teile, die die Gruppe nicht sieht, und ausgesonderte Teile gehen ohne Meldung nicht mit. Schon ausgegebene Teile (auch von einer anderen Gruppe) und Teile ohne Stufe `issue` oder `write` der Freigabe stehen mit Grund in `skipped`. Die übrigen gehen trotzdem.
- **Antwort `201`:** [`ItemLoanOut`](modelle.md#itemloanout) mit `kind` = `inventar.item`, `parts` und `skipped` sind ohne `with_parts` leer
- **Fehler:** `403` ohne Recht oder ohne ausreichende Freigabe, `404` für einen Gegenstand, den die Gruppe nicht sieht (auch fremde Gruppe, vor dem Lesen des Bodys), `409`, wenn der Gegenstand schon ausgegeben ist (auch von einer anderen Gruppe, `detail` „Das ist schon ausgegeben.“, bei Noten „… ausgeliehen.“, bei einem Bestand ohne freie Einheit „Alle Einheiten sind schon ausgegeben.“), `422` für einen ausgesonderten Gegenstand, eine Menge über 1 bei einem Einzelstück oder über den freien Einheiten eines Bestands, einen leeren Bestand (Menge 0, alle Einheiten als verloren ausgebucht), einen Rückgabetermin vor der Ausgabe, einem unbekannten `condition` (nur Werte von [`Condition`](modelle.md#condition) oder ihre deutsche Bedeutung) oder Schema-Verstöße

### POST /api/v1/g/{slug}/inventory/loans/{item_loan_id}/return

Nimmt einen ausgegebenen Gegenstand zurück. Bei einem Bestand nimmt `quantity` nur Einheiten zurück: Der Rest bleibt als offene Ausleihe unter der Id aus dem Pfad, die Antwort ist die neue, geschlossene Ausleihe mit den zurückgekommenen Einheiten.

- **Rolle:** Mitglied mit `inventar.ausgeben`. **Modul:** `inventar`.
- **Body:** [`ItemReturnInput`](modelle.md#itemreturninput). Mit `with_parts: true` nimmt der Server auch die offenen Ausleihen der Teile des Satzes zurück, die an denselben Empfänger gingen, am selben Tag wie das Hauptstück. Ein Teil, das erst nach diesem Tag ausgegeben wurde, bleibt draußen.
- **Antwort `200`:** [`ItemLoanOut`](modelle.md#itemloanout), `parts` nennt die mit zurückgenommenen Teile, `skipped` ist leer
- **Fehler:** `404` (Ausleihe unbekannt, einer anderen Gruppe oder einer anderen Art, noch vor der Rechteprüfung), `403` ohne `inventar.ausgeben` bei der Ausleihe eines Gegenstands, `422`, wenn die Ausleihe schon zurückgegeben ist, `returned_on` vor der Ausgabe liegt oder `quantity` die ausgegebenen Einheiten übersteigt oder bei einem unbekannten `condition` (nur Werte von [`Condition`](modelle.md#condition) oder ihre deutsche Bedeutung)

### POST /api/v1/g/{slug}/inventory/loans/{item_loan_id}/write-off

Bucht verlorene Einheiten eines ausgegebenen Bestands aus (Ereignis `written_off`): Die Ausleihe (oder der Teil) wird mit `written_off` = `true` geschlossen, die Menge des Gegenstands sinkt um die verlorenen Einheiten. Nur für Bestände und nur für Ausgaben dieser Gruppe.

- **Rolle:** Mitglied mit `inventar.ausgeben` und `inventar.schreiben` am Gegenstand (bei einem freigegebenen Gegenstand Stufe `write`), weil das Ausbuchen die Menge des Gegenstands ändert. **Modul:** `inventar`.
- **Body:** [`WriteOffInput`](modelle.md#writeoffinput). Ohne `quantity` alle Einheiten der Ausleihe, bei weniger bleibt der Rest als offene Ausleihe unter der Id aus dem Pfad.
- **Antwort `200`:** [`LoanOut`](modelle.md#loanout) der ausgebuchten, geschlossenen Ausleihe
- **Fehler:** `404` (wie bei der Rücknahme, vor der Rechteprüfung), `403` ohne `inventar.ausgeben` oder ohne `inventar.schreiben` am Gegenstand (auch bei Stufe `issue` oder entzogener Freigabe), `422` für eine schon abgeschlossene Ausleihe, ein Einzelstück, `quantity` über den ausgegebenen Einheiten oder mehr Einheiten, als der Bestand hat. Der Bestand darf dabei auf 0 sinken

### POST /api/v1/g/{slug}/inventory/loans/{item_loan_id}/extend

Ändert den geplanten Rückgabetermin einer offenen Ausgabe.

- **Rolle:** Mitglied mit `inventar.ausgeben`. **Modul:** `inventar`.
- **Body:** [`ExtendInput`](modelle.md#extendinput)
- **Antwort `200`:** [`LoanOut`](modelle.md#loanout)
- **Fehler:** `404` (wie oben, vor der Rechteprüfung), `403` ohne `inventar.ausgeben`, `422`, wenn die Ausleihe schon zurückgegeben ist oder der Termin vor der Ausgabe liegt

### POST /api/v1/g/{slug}/inventory/loans/batch

Gibt mehrere Gegenstände an denselben Empfänger aus oder nimmt mehrere Gegenstände zurück, zum Beispiel nach dem Scannen der Etiketten (siehe [Ausgabe per Scan](ablaeufe.md#ausgabe-per-scan)). Alles oder nichts: Geht auch nur ein Gegenstand nicht, wird nichts gespeichert.

- **Rolle:** Mitglied mit `inventar.ausgeben`. **Modul:** `inventar`.
- **Body:** [`LoanBatchInput`](modelle.md#loanbatchinput). `items` hat 1 bis 200 Einträge, eine doppelte `item_id` zählt einmal.
- **Ausgabe (`action` = `issue`):** `recipient` ist Pflicht. Jeder Gegenstand bekommt eine eigene Ausleihe an denselben Empfänger mit denselben Daten (`issued_on`, `due_on`, `condition`, `note`). Die Regeln sind die einer einzelnen Ausgabe: bei einem Bestand höchstens die freien Einheiten (`quantity` je Zeile, Standard 1), nicht ausgesondert, nicht schon ausgegeben (auch nicht von einer anderen Gruppe), ein freigegebener Gegenstand nur mit Stufe `issue` oder `write`.
- **Rücknahme (`action` = `return`):** Es kommen nur Gegenstände zurück, die diese Gruppe ausgegeben hat. Bei einem Bestand nimmt `quantity` je Zeile Einheiten zurück (ohne `quantity` alle), und nur, solange die Gruppe genau eine offene Ausleihe davon hat. `returned_on` gilt für alle. `condition` und `note` je Eintrag von `items` gelten für diesen Gegenstand: Der Zustand ist ein Wert von [`Condition`](modelle.md#condition) oder seine deutsche Bedeutung und wird als Wert an der Ausleihe gespeichert (seit #492, vorher das deutsche Label). Hat der Nutzer zusätzlich `inventar.schreiben` und bei einem freigegebenen Gegenstand die Stufe `write`, wird er auch der Zustand des Gegenstands (`ItemOut.condition`), sonst nur der der Ausleihe.
- **`with_parts: true`:** Die Teile von Sätzen gehen mit aus bzw. kommen mit zurück. Ein Teil, dessen Hauptgegenstand ebenfalls in der Liste steht, wird nicht doppelt ausgegeben. Bei der Rücknahme kommen erst alle gesendeten Gegenstände mit ihrem eigenen Zustand zurück, danach die Teile, die noch beim selben Empfänger sind. Nicht ausgebbare Teile stehen bei der Ausgabe mit Grund in `skipped`, die übrigen gehen trotzdem.
- **Antwort `201`:** [`LoanBatchOut`](modelle.md#loanbatchout)
- **Fehler:** `403` ohne `inventar.ausgeben`, `404` für ein Nicht-Mitglied und bei ausgeschaltetem Modul. `422` mit `detail` = `{"message": "…", "problems": [{"item_id", "label", "error"}]}`, wenn mindestens ein Gegenstand nicht geht, `problems` nennt alle: unbekannt oder für die Gruppe nicht sichtbar (`label` leer), schon ausgegeben, ausgesondert, Menge über den freien Einheiten (bei Einzelstücken über 1), keine Ausgabe-Freigabe, beim Zurücknehmen nicht von dieser Gruppe ausgegeben, falsche Daten (Rückgabetermin vor der Ausgabe oder Rückgabe vor der Ausgabe). `422` im üblichen Format der Validierung (`detail` ist eine Liste) bei fehlendem `recipient` für `issue`, keinem oder mehr als 200 Einträgen, unbekanntem `action` oder `condition` (bei Ausgabe und Rücknahme) und anderen Schema-Verstößen.

### GET /api/v1/g/{slug}/inventory/mine

Listet die Gegenstände, die die Gruppe an das anfragende Mitglied ausgegeben und noch nicht zurückgenommen hat („Meine Ausrüstung“, dieselben Angaben wie die Seite der Weboberfläche).

- **Rolle:** Mitglied mit `inventar.eigene`. **Modul:** `inventar`. Die Berechtigung braucht **nicht** `inventar.lesen`: Wer sie hat, sieht nur, was an ihn selbst ausgegeben wurde, nicht den Bestand. Standardmäßig hat sie die Rolle Inventarwart und der Vorstand, die Rolle Mitglied nicht. Eine Gruppe, deren Mitglieder die App nutzen, gibt sie der Rolle Mitglied selbst. Sie steht in `GET /g/{slug}/permissions` und in `permissions` von `GET /me`, sobald die Gruppe das Modul eingeschaltet hat.
- **Auswahl:** Offene Ausgaben dieser Gruppe an die eigene Mitgliedschaft des Anfragenden (Empfänger `member`). Ausgaben an Freitext-Empfänger, an andere Mitglieder, zurückgenommene Ausgaben und Ausgaben anderer Gruppen erscheinen nie, auch nicht für einen Gegenstand, den eine andere Gruppe freigegeben hat.
- **Sortierung:** nächste Rückgabe (`due_on`) zuerst, Ausgaben ohne Rückgabedatum zuletzt, bei gleichem Datum nach `name` (ohne Groß/Klein).
- **Nicht enthalten:** Kaufdaten, Notizen, Standort und Ersatzwert. Dafür gibt es keine Felder.
- **Meldungen:** `reports` listet die Meldungen von Schaden oder Verlust, die das Mitglied zu diesem Gegenstand gemacht hat, mit Stand, nie mit Kosten, Firma oder Notizen (`POST …/inventory/mine/{item_id}/reports`).
- **Bestätigung:** Jeder Eintrag trägt den Stand der Empfangsbestätigung (`confirmed_at`, `confirmed_terms`) und die Leihbedingungen, die jetzt für den Bereich gelten (`terms`, mit `terms_digest`). Die App zeigt sie und bestätigt mit `POST …/inventory/mine/confirm`. Die Felder sind neu, bestehende Clients können sie übergehen.
- **Antwort `200`:** Liste von [`MyItemOut`](modelle.md#myitemout), leer ohne Ausgaben. Ein App-Admin ohne Mitgliedschaft in der Gruppe bekommt eine leere Liste, weil ihm nichts ausgegeben sein kann.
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
- **Fehler:** `403` ohne `inventar.eigene` und bei schreibgeschütztem Konto (`read_only`). `404` für ein Nicht-Mitglied, bei ausgeschaltetem Modul und für jeden Gegenstand, der nicht offen an die eigene Mitgliedschaft dieser Gruppe ausgegeben ist (fremde Ausgabe, zurückgenommen, Freitext-Empfänger, andere Gruppe; auch für einen App-Admin ohne Mitgliedschaft). `409` mit `detail` = `{"code": "terms_changed", "message": "…"}`, wenn sich die Leihbedingungen seit dem Lesen geändert haben: Die App liest `GET …/inventory/mine` neu, zeigt den Text und sendet erneut. `422` bei ungültigem Body (leere oder zu lange Liste, `terms_digest` keine 64 Hex-Zeichen).

### POST /api/v1/g/{slug}/inventory/mine/{item_id}/reports

Das Mitglied meldet Schaden oder Verlust eines Gegenstands, der an es ausgegeben ist. Die Meldung wird ein offener Wartungseintrag der Art `repair` in der Gruppe, der der Gegenstand gehört, auch wenn eine Partnergruppe ihn ausgegeben hat. Wer das Inventar betreut, sieht sie auf der Seite „Wartung“, am Gegenstand und in `MaintenanceOut` (`report`, `reported_by`, `report_text`). Der Text des Mitglieds bleibt unverändert in `report_text`, die Arbeit (`description`) kann der Inventarwart ergänzen, das Mitglied sieht nur seinen Text. Wie jede offene Reparatur setzt sie den Gegenstand auf `in_repair`.

- **Rolle:** Mitglied mit `inventar.eigene` (ohne `inventar.lesen`). **Modul:** `inventar`. Melden darf nur das Mitglied, an das der Gegenstand gerade offen ausgegeben ist.
- **Body:** `multipart/form-data` mit `kind` ([`ReportKind`](modelle.md#reportkind), Pflicht), `description` (1 bis 500 Zeichen, Pflicht) und optional `photo` (ein Foto, gleiche Formate und Grenzen wie bei Anhängen, `MAX_UPLOAD_MB`). Das Foto wird ein Foto des Gegenstands ohne EXIF-Daten, mit dem Eintrag verknüpft und nie Titelbild, auch nicht, wenn das Titelbild gelöscht wird (`PATCH …/attachments/{attachment_id}` mit `is_cover` antwortet dafür `422`). Es zählt zum Speicher des Kontos.
- **Protokoll:** Am Gegenstand entsteht das Ereignis `damage_reported` („Schaden gemeldet“), `data` mit `report` („Schaden“ oder „Verlust“), `description`, `status` und `reported_by` (Name des Mitglieds). Hat eine Partnergruppe ausgegeben, steht statt des Namens `lending_group` (Name dieser Gruppe).
- **Antwort `201`:** [`MyReportOut`](modelle.md#myreportout). Die Meldung steht danach auch in `MyItemOut.reports`.
- **Fehler:** `403` ohne `inventar.eigene` und bei schreibgeschütztem Konto (`read_only`). `404` für ein Nicht-Mitglied, bei ausgeschaltetem Modul und für jeden Gegenstand, der nicht offen an die eigene Mitgliedschaft dieser Gruppe ausgegeben ist (fremde Ausgabe, zurückgenommen, andere Gruppe; auch für einen App-Admin ohne Mitgliedschaft). `409` mit Fehlercode `quota_exceeded` (Speicher des Kontos voll, nur mit Foto). `409` mit Fehlercode `too_many_reports` (`detail` = `{"code": "too_many_reports", "message": "…"}`), wenn das Mitglied zu diesem Gegenstand schon 3 offene Meldungen hat oder der Gegenstand schon 10 Fotos aus Meldungen trägt (dann ohne Foto erneut melden). `422` bei unbekanntem `kind`, leerem oder zu langem `description` und bei einem Foto, das kein Bild ist, kaputt ist oder eines zu viel für den Gegenstand. `429` bei zu vielen Meldungen (Grenze `reports`, 10 je Tag und Nutzer).

## Inventar: Inventur

Eine **Inventur** prüft die Gegenstände eines Bereichs und/oder Orts der Gruppe und schreibt das Ergebnis beim Abschließen in die Gegenstände. Die API benutzt dieselben Dienste wie die Weboberfläche. Regeln:

- **Rechte:** Alle Routen verlangen `inventar.schreiben`, sonst `403`. Ist das Modul `inventar` ausgeschaltet, antworten alle mit `404`, ebenso für Nicht-Mitglieder. Eine Inventur einer fremden Gruppe oder ein Eintrag einer anderen Inventur antwortet mit `404`.
- **Umfang:** Gezählt werden nur eigene Gegenstände der primären Gruppe, die in Benutzung sind. Freigegebene Gegenstände werden nie gezählt. Die Liste der Einträge wird beim Start festgeschrieben (Inventarnummer, Bezeichnung und Soll-Menge zu diesem Zeitpunkt).
- **Zustand:** Eine offene Inventur nimmt Ergebnisse an. Jede Änderung an einer abgeschlossenen Inventur (Eintrag ändern, Scan, Abschließen, Löschen) antwortet mit `409`, ebenso das Aussondern bei einer noch offenen Inventur. Andere abgelehnte Werte antworten mit `422` und deutschem `detail`.

### GET /api/v1/g/{slug}/inventory/counts

Listet die Inventuren der Gruppe, offene zuerst, dann die neuesten.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Antwort `200`:** Liste von [`CountOut`](modelle.md#countout) (ohne Einträge)
- **Fehler:** `403`, `404` (Modul aus, Nicht-Mitglied)

### POST /api/v1/g/{slug}/inventory/counts

Startet eine Inventur mit den eigenen Gegenständen in Benutzung eines Bereichs und/oder Orts.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Body:** [`CountInput`](modelle.md#countinput), alle Felder optional (ohne `area` und `location` der ganze Bestand)
- **Antwort `201`:** [`CountDetailOut`](modelle.md#countdetailout)
- **Fehler:** `403`, `404`, `422` bei unbekanntem `area` oder wenn nichts zu zählen ist

### GET /api/v1/g/{slug}/inventory/counts/{count_id}

Liest eine Inventur mit ihren Einträgen, sortiert nach Inventarnummer.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Antwort `200`:** [`CountDetailOut`](modelle.md#countdetailout)
- **Fehler:** `403`, `404` (auch für eine Inventur einer fremden Gruppe)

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

Schließt die Inventur ab und schreibt das Ergebnis in die Gegenstände: `last_checked_on` (nur vorwärts, höchstens heute; nur bei gefundenen Gegenständen ohne Prüfintervall, am Gegenstand oder an der Kategorie, denn eine Inventur ersetzt keine Sicherheitsprüfung), den gesehenen Zustand (bei allen gefundenen Gegenständen) und mit `adopt_quantities` die gezählte Menge bei Beständen. Jeder geprüfte Gegenstand bekommt im Verlauf das Ereignis `counted` („Inventur“).

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Body:** [`CountFinishInput`](modelle.md#countfinishinput), optional (leer gelten die Voreinstellungen)
- **Antwort `200`:** [`CountDetailOut`](modelle.md#countdetailout) mit `finished_at`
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
- **Fehler `422`:** `description` leer, `reported_on` in der Zukunft, `status` = `done` ohne `done_on`, `done_on` bei einem anderen Status, `done_on` vor `reported_on`, `cost` außerhalb von 0 bis 99999999,99 oder mit mehr als zwei Nachkommastellen, eine Prüfart (`check_kind`), die die Kategorie des Gegenstands nicht listet (ein unverändert gesendeter Wert eines Eintrags bleibt), zu lange Texte. `detail` ist bei vom Dienst abgelehnten Werten ein deutscher Text, sonst die Liste der Validierungsfehler.

### GET /api/v1/g/{slug}/inventory/maintenance

Listet die eigenen Gegenstände, deren Prüfung überfällig oder in den nächsten 30 Tagen fällig ist, danach die, die nur in Reparatur sind. Freigegebene Gegenstände fehlen.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Antwort `200`:** [`DueListOut`](modelle.md#duelistout). Reihenfolge: überfällig, fällig, nur in Reparatur.
- **Fehler:** `403` ohne `inventar.schreiben`.

### GET /api/v1/g/{slug}/inventory/items/{item_id}/maintenance

Listet die Einträge eines Gegenstands, offene zuerst, dann die neuesten.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Antwort `200`:** Liste von [`MaintenanceOut`](modelle.md#maintenanceout)
- **Fehler:** `404` für einen unbekannten Gegenstand, einen freigegebenen oder einen einer fremden Gruppe. `403` ohne `inventar.schreiben`.

### POST /api/v1/g/{slug}/inventory/items/{item_id}/maintenance

Trägt eine Wartung, Reparatur oder Prüfung ein.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Body:** [`MaintenanceInput`](modelle.md#maintenanceinput). Ohne `reported_on` gilt heute.
- **Antwort `201`:** [`MaintenanceOut`](modelle.md#maintenanceout)
- **Fehler:** `404` und `403` wie oben. `422` bei den Werten oben und bei einem ausgesonderten Gegenstand.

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
- **Query:** `event` (Text, höchstens 32 Zeichen, nur dieses Ereignis), `page` (Zahl 1 bis 10000, Standard 1, hinter dem Ende kommt die letzte Seite). 25 Einträge je Seite. Einen Parameter `per_page` gibt es in der API nicht, er gehört nur zur Oberfläche.
- **Antwort `200`:** [`EventPageOut`](modelle.md#eventpageout). Ereignisse (`event`) für `inventar.item`: `created`, `updated` (`data.changes` = `{Feld: [alt, neu]}`, Feldnamen siehe [`EventOut`](modelle.md#eventout)), `retired` (`data.on`, `data.reason`), `restored` (`data.on` = Tag der früheren Aussonderung), `moved` (`data.from`, `data.to` = Namen der Gruppen), `loaned` (`label` „Ausgegeben“), `extended`, `returned` (auch von Ausgaben anderer Gruppen, denen der Gegenstand freigegeben ist; bei eigenen Ausgaben stehen Empfänger, Kontakt, Zustand und `note` nur mit `inventar.ausgeben` im Eintrag, sonst nur die Daten `issued_on`, `due_on`, `returned_on`. Bei Ausgaben einer anderen Gruppe fehlen `recipient_name`, `recipient_kind`, `recipient_contact` und `note` immer, dafür nennt `data.lending_group` den Namen der ausgebenden Gruppe), `deleted`, `correction`.
- **Fehler:** `404` (fremder, freigegebener oder unbekannter Gegenstand, Modul aus), `403` ohne `inventar.schreiben`

### POST /api/v1/g/{slug}/inventory/items/{item_id}/events

Fügt dem Verlauf eine Korrektur hinzu (`event` = `correction`). Frühere Einträge bleiben unverändert.

- **Rolle:** Mitglied mit `inventar.schreiben`. **Modul:** `inventar`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Antwort `201`:** [`EventOut`](modelle.md#eventout)
- **Fehler:** `404` (wie oben), `403`, `422` bei leerer oder nur aus Leerraum bestehender Notiz (`detail` „Bitte eine Notiz angeben.“) oder mehr als 2000 Zeichen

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
- **Fehler:** `400` bei einer nicht lesbaren Datei oder einem fehlerhaften `plan` (kein JSON, kein Objekt, unbekanntes Blatt, unbekannte Rolle, unbekannte Spalte). `403` ohne `inventar.schreiben`. `404` bei ausgeschaltetem Modul oder fremder Gruppe. `429` beim Limit „upload“ (300 je Stunde und Nutzer, gemeinsam mit den anderen Uploads, `Retry-After` nennt die Sekunden).

### POST /api/v1/g/{slug}/inventory/import/apply

Prüft die Arbeitsmappe wie `analyze` und schreibt alles ohne Fehler in **einer Transaktion**: neue Kategorien, Gegenstände, Aussonderungen, Ausleihen und Wartungseinträge. Gegenstände, Ausleih- und Wartungszeilen mit Fehler bleiben draußen. Die Datei muss wie bei `analyze` mitgeschickt werden, der Server behält sie nicht.

- **Rolle, Body, Verhalten:** wie bei `analyze` (`file`, `plan`, `create_categories`).
- **Antwort `200`:** [`InventoryImportResult`](modelle.md#inventoryimportresult), `outcome` nennt, was geschrieben wurde.
- **Fehler:** wie bei `analyze` (auch `429`), dazu `409`, wenn sich das Inventar zwischen Prüfung und Schreiben geändert hat (etwa eine Nummer oder Kategorie wurde inzwischen angelegt). Es wurde nichts geschrieben, die App prüft neu.
