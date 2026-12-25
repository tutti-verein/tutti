# Rechte und Mandanten

Wie Rechte, Rollen und Mandantentrennung im Code zusammenspielen.

- **`access.py` ist die einzige Stelle für Rechte.** Routen unter `/g/{slug}` nutzen `GroupAccess` oder einen
  Zugang mit Berechtigung (`GroupAdminAccess`, `WriteAccess`, `ImportAccess`; Regeln über mehrere Rechte mit `RequireRight`/`RequireApiRight`, #666: `InstrumentsAccess` folgt `noten.schreiben`, `GroupStatsAccess` jedem Schreibrecht eines Moduls, siehe `modules.write_permissions`), Routen unter `/admin`
  `AdminUser`. Routen und Templates fragen nur `ctx.can("…")`, nie eine Rolle.
- **Berechtigungen und Rollen** (`permissions.py`, `ModuleSpec.permissions`, Tabellen `roles`,
  `role_permissions`, `membership_roles`): Rollen bündeln Berechtigungen, die eines Mitglieds addieren sich.
  Standardrollen legt `groups/roles.py` an (`create_standard_roles`): „Mitglied“ (`member`, liest, dazu `organisation.eigene` zum Abhaken eigener Aufgaben, #441), „Vorstand“
  (`board`, alle Kernrechte wie `gruppe.verwalten` und `gruppe.rollen`, dazu alle Rechte jedes Moduls (`all_permissions()`),
  auch später hinzukommender: Der Vorstand darf alles, Entscheidung vom 26.11.2026), „Ausschuss“ (`committee`,
  `all_permissions()` ohne `CORE_PERMISSIONS` und ohne Rechte mit `for_committee=False` (so hält der Ausschuss in der Mitgliederverwaltung nur `mitglieder.lesen`, #708, und in der Buchhaltung nur `buchhaltung.auslagen`, #691, also auch nicht `buchhaltung.freigeben`, #699, und in der Organisation keine Kassen, #698): alle übrigen Modulrechte, auch künftiger Module, aber nichts von `gruppe.*`, #658) und je Modul eine oder mehrere Rollen mit Rechten
  des Moduls (`ModuleSpec.roles`, `ModuleRole`, `module_roles()` in `modules/__init__.py`; ohne Angabe alle, `without` nimmt welche heraus, `only` nennt nur diese): „Notenwart“ (`editor`,
  Noten, Ausleihe, Import) „Inventarwart“ (`inventar`), „Organisation“ (`organisation`) und „Mitgliederwart“ (`mitglieder`, ohne `mitglieder.beitraege` über `ModuleRole.without`, #708). „Kassier“ (`kassier`, dazu `mitglieder.lesen` und `mitglieder.beitraege`) und „Kassenprüfer“ (`kassenpruefer`) kommen aus der Buchhaltung (#691). Module können sich eine Rolle teilen (Noten und Import
  teilen `editor`, die Buchhaltung gibt `organisation` das Recht `buchhaltung.budget`). Zuordnen mit `set_standard_role` (setzt nur die Stufe Mitglied/Notenwart, `LEVEL_KEYS`, andere
  Rollen bleiben; nie `membership.roles` von Hand). `sync_standard_roles` gleicht bei jedem Start mit dem Katalog
  ab (auch die Rechte des Ausschusses), entzieht dem Notenwart Verwaltungs- und Inventarrechte, legt fehlende Standardrollen in bestehenden Gruppen
  an (bei Namenskollision mit einer eigenen Rolle als „<Name> (Standard)“) und vergibt „Vorstand“ nie. Der
  Kontoimport (`account_import.py`) gibt Besitzern Vorstand und Notenwart. `Membership.role` ist nur eine Zusammenfassung für
  die API.
- **Eigene Rollen** gehen immer durch `groups/role_admin.py` (Web `admin/role_routes.py`, API `api/groups.py`):
  Standardrollen schreibgeschützt, Namen je Gruppe eindeutig, Rolle in Benutzung nicht löschbar, mindestens ein
  Besitzer (`gruppe.rollen`, `owner_count_after`), jede Änderung in
  `role_audit_log`.
- **Trennung:** Objekte aus dem Pfad lädt eine Dependency, die nach der Gruppe filtert, eine fremde ID scheitert
  so mit 404 vor dem Route-Body. Nicht-Mitglieder bekommen 404. Ausnahme ist der App-Admin
  (`OIDC_ADMIN_GROUPS`, `User.is_admin`): Er hat alle Rechte in jeder Gruppe und sieht alle (Startseite,
  `/admin/groups`, `/api/v1/me`). Ohne Mitgliedschaft baut `load_group_context` eine nicht gespeicherte
  Stellvertreter-Mitgliedschaft (`GroupContext.is_member=False`); Profil, eigene Instrumente, Spalten-Einstellung
  und Austreten (`MemberAccess`, `get_member_context`) antworten dann mit 404. Objekte fremder Gruppen bleiben
  auch für ihn 404 im Pfad der eigenen Gruppe. Gespeichert wird `is_admin` nur vom Web-Login; ein Token (API, MCP)
  entscheidet mit `User.decide_admin` für seine Anfrage, weil ihm die Gruppen fehlen können (#1081). Nennt es die
  Gruppen und keine Admin-Gruppe, setzt `apply_claims` auch den gespeicherten Wert zurück, denn das Kalender-Abo und
  andere Leser ohne Token sehen nur ihn. Wirkt ein Recht erst nach der Anfrage (wer einen Zugangslink erzeugt, zählt
  beim Einlösen), fragt `may_in_group(…, later=True)` schon vorher so, wie es später gilt (#1263).
- **Routen-Sweep:** `tests/test_tenant_isolation.py` und `tests/test_api_isolation.py` prüfen alle Routen. Neue
  Pfadparameter brauchen ein Beispiel in `tests/isolation_samples.py`, Routen außerhalb von `/g/{slug}` einen
  Eintrag in `ROUTES_OUTSIDE_GROUPS` bzw. `API_ROUTES_OUTSIDE_GROUPS`. Beide Sweeps prüfen mit
  `test_app_admin_reaches_every_route_of_a_group_without_membership` auch den App-Admin ohne Mitgliedschaft:
  Mitgliedschaftsrouten (404, auch die eigene Ausrüstung `/g/{slug}/inventory/mine/{item_id}`, ihre Bestätigung `…/mine/confirm` und der Gesamtschein `…/mine/statement.pdf`, API `…/mine/statement`) stehen in `MEMBERSHIP_ROUTES` (`test_tenant_isolation.py`), Routen, die ohne Daten
  nichts liefern, in `ROUTES_WITHOUT_DATA` (beide Dateien).
- **Mitgliedschaft:** Der IdP vergibt weder Mitgliedschaften noch Rollen, der Login gleicht nichts ab (kein
  `sync_oidc_memberships`, kein `OIDC_GROUP_PREFIX`/`MEMBERSHIP_SOURCE`, keine Spalten `from_oidc`/`role_from_oidc`). Vom IdP kommt nur `User.is_admin`
  und die Zulassung (`OIDC_REQUIRED_GROUPS`). Mitglieder und Rollen nur in der App
  (`groups/membership.py`): Der Benutzer entsteht beim ersten Login ohne Gruppe (nie Mitglied durch bloßes
  Anmelden). `users_without_membership` liefert Mitglieder anderer Gruppen desselben Kontos (fremde Konten nie) und Angemeldete ohne jede Gruppe, diese bei mehreren Konten nur für den App-Admin oder zur genauen E-Mail-Adresse (#1125, `find_newcomer` prüft dasselbe beim Aufnehmen), Vorstand (`gruppe.verwalten`)
  und App-Admin nehmen sie per `POST /g/{slug}/admin/members` auf (`add_member`, Audit `member.add`,
  Mitgliederlimit, read_only sperrt). Rollen wählen nur Besitzer (`gruppe.rollen`), sonst „Mitglied“: Aufnehmen ohne Rollenwahl auf der Seite (das Formularfeld `role` gilt weiter, nur für Besitzer; sie landen danach auf der Rollenseite), Rollen je Person auf `/g/{slug}/admin/members/{membership_id}/roles` (`groups/role_choices.py`: `role_groups`, `role_summary`), je Rolle auf ihrer Seite (`role_admin.add_role_member`, `remove_role_member`, `role_members`). Mitgliederliste mit Suche `q` und Filter `role`. Austritt
  `/g/{slug}/leave`. Einladungslinks und Beitrittsanfragen gibt es nicht (Migration 0039).
- **Konten** (`models/account.py`, `groups/accounts.py`): Ein Konto besitzt Gruppen (`groups.account_id`
  Pflicht, in Tests `make_group(account=…)`), Besitzer in `account_owners` (mindestens einer, App-Admin bleibt
  der Notausgang). Mit nur einem Konto blendet die
  Oberfläche Konten aus (`accounts_visible`). Der Zustand wirkt zentral in `load_group_context`: `read_only` gibt
  403 auf alles außer GET/HEAD/OPTIONS (außer `/leave`), `deletion` 404. Endgültiges Löschen (`groups/account_deletion.py`: `check_deletable`, `delete_account`, `remove_files`, Route `POST /admin/accounts/{account_id}/delete` in `admin/account_routes.py`): nur im Zustand `deletion`, nie das letzte Konto, nicht bei laufendem Import oder wartendem bzw. laufendem Kontoexport. Sperrt alle Konten und die Gruppen, löscht mit Core-Statements erst Setlist-Einträge und Gegenstände (ihre Verweise innerhalb der Gruppe haben kein Cascade), dann die Gruppen (der Rest per `ON DELETE CASCADE`), `usage_daily` der Gruppen (ohne Fremdschlüssel), leert `import_jobs.suggested_piece_id` fremder Aufträge auf Stücke des Kontos, dann Stücke und Konto. Dateien (Präfix je Gruppe und `accounts/<id>`) erst nach dem Commit. Benutzer bleiben. Export und Import
  (`account_export.py`, `account_import.py`) tauschen ein ZIP mit `export.json` (Mitglieder nur mit Namen und
  Rollen), der Import misstraut dem Archiv
  (nur Einträge unter `files/`, Prüfsumme, Größe, eigene Dateinamen). Ein Modul nimmt über
  `ModuleSpec.account_transfer` (`AccountTransfer` in `groups/transfer_kinds.py`: `export_group`, `import_group`,
  optional `import_account`, `after_history` (wenn das Modul im übernommenen Verlauf etwas leeren muss), `csv` als `CsvTable`, `export_files` und `import_files` für Dateien unter `files/<gruppe>/<modul>/` über `ArchiveWriter` und `ArchiveReader`) teil, sein Teil steht je Gruppe unter `modules.<modulschlüssel>`
  (Inventar: `modules/inventar/transfer.py`, `ACCOUNT_TRANSFER`). Notensätze und Setlists sind älter als die Module: Der Export schreibt sie direkt in die Gruppe, `noten` hat deshalb kein `export_group` und bekommt beim Import die ganze Gruppe (`modules/noten/transfer.py`). Der Import prüft jeden Eintrag wie ein Formular,
  Unpassendes wird Notiz und übersprungen (Savepoint je Eintrag), bei Dateien auch eine falsche Prüfsumme oder Größe. Die Anhänge des Inventars reisen so mit (Titelbild, Kaufbeleg, Reihenfolge und Wartungszuordnung bleiben).
- **Katalog je Konto:** `pieces.account_id`, leer heißt Referenzkatalog (`/admin/catalog`). Laden mit
  `piece_for_group`, suchen mit `suggest_pieces(db, query, account_id)` oder `visible_to(account_id)`, anlegen mit
  `new_piece(group)`, ändern nur über `piece_for_editing` (Copy-on-Write). Kein Stück ohne `account_id`.
- **Synonyme je Konto:** `instrument_synonyms.account_id`, leer heißt Standardsynonym. Die Erkennung nutzt
  `load_candidates(db, account_id)`, nie `Instrument.synonyms`. Instrumente bleiben global; Notenwarte legen sie
  nur bei einem einzigen Konto an.
