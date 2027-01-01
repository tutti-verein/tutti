# SPDX-License-Identifier: AGPL-3.0-or-later
"""The module Mitgliederverwaltung in the table export: the card index as tables (#709, #728).

Tables ``register_values`` (the value lists of the club), ``register_people`` (the master sheets),
``register_contacts``, ``register_status_periods``, ``register_area_periods``,
``register_function_periods``, ``register_instruments``, ``register_access_links`` (#713),
``register_consents`` and ``register_change_notices`` (#715), ``register_fields`` (the custom fields
of the club, #716) and the values of the custom fields in ``register_field_values`` (fields
everybody who reads the card index sees) and ``register_field_values_restricted`` (fields with the
visibility ``bearbeiten``, only in the export of a reader with the right to edit members) and
``register_relations`` (the relations between people, #716), ``register_honours`` (the catalogue of
honours of the club) with ``register_honour_conditions`` and ``register_honour_offices`` (what an
honour with several conditions asks for, #1441), ``register_own_lists`` with
``register_own_list_columns`` (the lists the club made itself, without people, #1439),
``register_person_honours`` (planned and awarded honours of the people, #717),
``register_qualifications`` (badges, courses and cards with their days) and ``register_teachers``
(what is kept about teachers, #718), ``register_fee_kinds``, ``register_person_fees``,
``register_bank_accounts`` (#719), ``register_fee_runs``, ``register_fee_charges``,
``register_fee_debits`` and ``register_fee_debit_charges`` (#720), the
last ones for readers with the right to the fees. Each schema is a constant, ``register_tables``
fills them with rows; ``docs/export.md`` documents every column (``tests/test_export_docs.py``).

The card index belongs to the club (the account), not to a group. The export of a group that has
the module on therefore holds the whole card index of its account, every person and every value;
the account export repeats it in each group folder with the module on, the same data each time.
The account export holds every column. The module export leaves out the memo for a reader
without the right to edit members (``requires=WRITE``). Rules: every row
has its ``id``; a reference is ``<x>_id`` plus the readable name beside it. Everything is read
with one query per table, so the number of queries does not grow with the data.

The files travel with the tables (#726): the portrait of a person, the certificate of an honour
and the proof of a qualification are copied into the archive below ``mitglieder/`` of the group
folder, the columns ``photo_file``, ``certificate_file`` and ``proof_file`` name them. The module
export holds them only for a reader with the right to edit members. Left out on purpose: the keys
in the file store, the hourly rate of a teacher, which belongs to the fees, and the files of the fee
runs, which hold the IBANs of the members (#720). The hash of the token
of an access link is never exported (it is a secret), only who made the link and when, until
when it works, and when and by whom it was used or revoked. The module stores no other secrets
and no identity provider data; the link to a login is only the id and name of the user.
"""

import uuid
from collections.abc import Sequence
from decimal import Decimal
from enum import Enum
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.groups.table_export import (
    ColumnKind,
    ExportColumn,
    ExportFile,
    ExportTable,
    ModuleTables,
    TableSchema,
)
from tutti.groups.table_helpers import enum_text, json_text, stored_file_path
from tutti.models import (
    FieldVisibility,
    Group,
    GroupRole,
    Instrument,
    ListColumnKind,
    RegisterAccessLink,
    RegisterAreaPeriod,
    RegisterBankAccess,
    RegisterBankAccount,
    RegisterChangeNotice,
    RegisterConsent,
    RegisterContact,
    RegisterCreditor,
    RegisterFeeCharge,
    RegisterFeeCoverage,
    RegisterFeeDebit,
    RegisterFeeDebitCharge,
    RegisterFeeKind,
    RegisterFeeRun,
    RegisterFeeRunExclusion,
    RegisterFeeRunKind,
    RegisterField,
    RegisterFieldValue,
    RegisterFunctionPeriod,
    RegisterHonour,
    RegisterImportMatch,
    RegisterInstrument,
    RegisterMandate,
    RegisterOwnList,
    RegisterPerson,
    RegisterPersonFee,
    RegisterPersonHonour,
    RegisterPersonQualification,
    RegisterRelation,
    RegisterSettings,
    RegisterStatusPeriod,
    RegisterTeacher,
    RegisterValue,
    User,
)
from tutti.modules.mitglieder.access import FEES, PROTOCOL, WRITE
from tutti.modules.mitglieder.fee_entities import entity_names
from tutti.modules.mitglieder.honours import chosen_functions

_TEXT, _INT, _BOOL, _DATE, _DATETIME, _ID = (
    ColumnKind.TEXT,
    ColumnKind.INT,
    ColumnKind.BOOL,
    ColumnKind.DATE,
    ColumnKind.DATETIME,
    ColumnKind.ID,
)

REGISTER_VALUES_SCHEMA = TableSchema(
    "register_values",
    "Wertelisten",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("kind", "Liste", _TEXT),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("meaning", "Bedeutung", _TEXT),
        ExportColumn("other_club", "Zeit in einem anderen Verein", _BOOL),
        ExportColumn("position", "Stelle", _INT),
        ExportColumn("group_id", "Gruppe (ID)", _ID),
        ExportColumn("group_name", "Gruppe", _TEXT),
        ExportColumn("role_id", "Rolle (ID)", _ID),
        ExportColumn("role_name", "Rolle", _TEXT),
        ExportColumn("archived", "Archiviert", _BOOL),
        ExportColumn("reverse_name", "Gegenname", _TEXT),
        ExportColumn("guardian", "Erziehungsberechtigt", _BOOL),
        ExportColumn("association_name", "Verbandsbezeichnung", _TEXT),
    ),
)

REGISTER_PEOPLE_SCHEMA = TableSchema(
    "register_people",
    "Personen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("member_number", "Mitgliedsnummer", _TEXT),
        ExportColumn("salutation", "Anrede", _TEXT),
        ExportColumn("first_name", "Vorname", _TEXT),
        ExportColumn("last_name", "Nachname", _TEXT),
        ExportColumn("birth_name", "Geburtsname", _TEXT),
        ExportColumn("birth_date", "Geburtsdatum", _DATE),
        ExportColumn("birth_place", "Geburtsort", _TEXT),
        ExportColumn("marital_status", "Familienstand", _TEXT),
        ExportColumn("wedding_date", "Hochzeitstag", _DATE),
        ExportColumn("occupation", "Beruf", _TEXT),
        ExportColumn("street", "Straße", _TEXT),
        ExportColumn("postal_code", "PLZ", _TEXT),
        ExportColumn("city", "Ort", _TEXT),
        ExportColumn("district", "Ortsteil", _TEXT),
        ExportColumn("country", "Land", _TEXT),
        ExportColumn("remark", "Bemerkung", _TEXT),
        # The long note is for editors only (the right to edit), as on the master sheet
        ExportColumn("memo", "Notiz", _TEXT, requires=WRITE),
        ExportColumn("gema_free", "GEMA-befreit", _BOOL),
        ExportColumn("no_honours", "Keine weiteren Ehrungen", _BOOL),
        ExportColumn("user_id", "Benutzer-ID", _ID),
        ExportColumn("user_name", "Benutzer", _TEXT),
        ExportColumn("has_photo", "Hat ein Foto", _BOOL),
        ExportColumn("photo_file", "Foto im Archiv", _TEXT, requires=WRITE),
        ExportColumn("erased_on", "Daten gelöscht am", _DATE),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

REGISTER_CONTACTS_SCHEMA = TableSchema(
    "register_contacts",
    "Kontaktdaten",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("person_id", "Person (ID)", _ID),
        ExportColumn("person_name", "Person", _TEXT),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("scope", "Bereich", _TEXT),
        ExportColumn("value", "Wert", _TEXT),
        ExportColumn("remark", "Bemerkung", _TEXT),
        ExportColumn("sharing", "Weitergabe", _TEXT),
        ExportColumn("position", "Stelle", _INT),
    ),
)

REGISTER_STATUS_PERIODS_SCHEMA = TableSchema(
    "register_status_periods",
    "Status",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("person_id", "Person (ID)", _ID),
        ExportColumn("person_name", "Person", _TEXT),
        ExportColumn("value_id", "Status (ID)", _ID),
        ExportColumn("value_name", "Status", _TEXT),
        ExportColumn("valid_from", "Von", _DATE),
        ExportColumn("valid_to", "Bis", _DATE),
        ExportColumn("remark", "Bemerkung", _TEXT),
        ExportColumn("counts_for_honours", "Zählt für Ehrungen", _BOOL),
    ),
)

REGISTER_AREA_PERIODS_SCHEMA = TableSchema(
    "register_area_periods",
    "Bereiche",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("person_id", "Person (ID)", _ID),
        ExportColumn("person_name", "Person", _TEXT),
        ExportColumn("value_id", "Bereich (ID)", _ID),
        ExportColumn("value_name", "Bereich", _TEXT),
        ExportColumn("valid_from", "Von", _DATE),
        ExportColumn("valid_to", "Bis", _DATE),
        ExportColumn("remark", "Bemerkung", _TEXT),
    ),
)

REGISTER_FUNCTION_PERIODS_SCHEMA = TableSchema(
    "register_function_periods",
    "Funktionen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("person_id", "Person (ID)", _ID),
        ExportColumn("person_name", "Person", _TEXT),
        ExportColumn("value_id", "Funktion (ID)", _ID),
        ExportColumn("value_name", "Funktion", _TEXT),
        ExportColumn("valid_from", "Von", _DATE),
        ExportColumn("valid_to", "Bis", _DATE),
        ExportColumn("remark", "Bemerkung", _TEXT),
    ),
)

REGISTER_INSTRUMENTS_SCHEMA = TableSchema(
    "register_instruments",
    "Instrumente",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("person_id", "Person (ID)", _ID),
        ExportColumn("person_name", "Person", _TEXT),
        ExportColumn("instrument_id", "Instrument-ID", _ID),
        ExportColumn("instrument_name", "Instrument", _TEXT),
        ExportColumn("rank", "Rang", _INT),
        ExportColumn("valid_from", "Von", _DATE),
        ExportColumn("valid_to", "Bis", _DATE),
        ExportColumn("remark", "Bemerkung", _TEXT),
    ),
)

REGISTER_ACCESS_LINKS_SCHEMA = TableSchema(
    "register_access_links",
    "Zugangslinks",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("person_id", "Person (ID)", _ID),
        ExportColumn("person_name", "Person", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("created_by_id", "Angelegt von (ID)", _ID),
        ExportColumn("created_by_name", "Angelegt von", _TEXT),
        ExportColumn("expires_at", "Gültig bis", _DATETIME),
        ExportColumn("used_at", "Benutzt am", _DATETIME),
        ExportColumn("used_by_id", "Benutzt von (ID)", _ID),
        ExportColumn("used_by_name", "Benutzt von", _TEXT),
        ExportColumn("revoked_at", "Widerrufen am", _DATETIME),
    ),
)

REGISTER_CONSENTS_SCHEMA = TableSchema(
    "register_consents",
    "Einwilligungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("person_id", "Person (ID)", _ID),
        ExportColumn("person_name", "Person", _TEXT),
        ExportColumn("kind", "Einwilligung", _TEXT),
        ExportColumn("granted", "Erteilt", _BOOL),
        ExportColumn("changed_at", "Geändert am", _DATETIME),
        ExportColumn("changed_by_id", "Geändert von (ID)", _ID),
        ExportColumn("changed_by_name", "Geändert von", _TEXT),
    ),
)

REGISTER_CHANGE_NOTICES_SCHEMA = TableSchema(
    "register_change_notices",
    "Geänderte Daten",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("person_id", "Person (ID)", _ID),
        ExportColumn("person_name", "Person", _TEXT),
        ExportColumn("part", "Teil", _TEXT),
        ExportColumn("changed_at", "Geändert am", _DATETIME),
        ExportColumn("changed_by_id", "Geändert von (ID)", _ID),
        ExportColumn("changed_by_name", "Geändert von", _TEXT),
        ExportColumn("done_at", "Erledigt am", _DATETIME),
        ExportColumn("done_by_id", "Erledigt von (ID)", _ID),
        ExportColumn("done_by_name", "Erledigt von", _TEXT),
    ),
)

REGISTER_FIELDS_SCHEMA = TableSchema(
    "register_fields",
    "Eigene Felder",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("choices", "Optionen", _TEXT),
        ExportColumn("visibility", "Sichtbarkeit", _TEXT),
        ExportColumn("position", "Stelle", _INT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
    ),
)

_FIELD_VALUE_COLUMNS = (
    ExportColumn("id", "ID", _ID),
    ExportColumn("person_id", "Person (ID)", _ID),
    ExportColumn("person_name", "Person", _TEXT),
    ExportColumn("field_id", "Feld (ID)", _ID),
    ExportColumn("field_name", "Feld", _TEXT),
    ExportColumn("value", "Wert", _TEXT),
)

REGISTER_FIELD_VALUES_SCHEMA = TableSchema(
    "register_field_values", "Werte eigener Felder", _FIELD_VALUE_COLUMNS
)

# The values of the fields only editors see (visibility ``bearbeiten``): a table of its own, so the
# export of a reader without the right to edit leaves exactly these rows out
REGISTER_FIELD_VALUES_RESTRICTED_SCHEMA = TableSchema(
    "register_field_values_restricted",
    "Werte eigener Felder (Bearbeiter)",
    _FIELD_VALUE_COLUMNS,
    requires=WRITE,
)

REGISTER_OWN_LISTS_SCHEMA = TableSchema(
    "register_own_lists",
    "Eigene Listen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("description", "Beschreibung", _TEXT),
        ExportColumn("query", "Suche", _TEXT),
        ExportColumn("status_id", "Status (ID)", _ID),
        ExportColumn("status_name", "Status", _TEXT),
        ExportColumn("area_id", "Bereich (ID)", _ID),
        ExportColumn("area_name", "Bereich", _TEXT),
        ExportColumn("function_id", "Funktion (ID)", _ID),
        ExportColumn("function_name", "Funktion", _TEXT),
        ExportColumn("instrument_id", "Instrument (ID)", _ID),
        ExportColumn("instrument_name", "Instrument", _TEXT),
        ExportColumn("field_id", "Eigenes Feld (ID)", _ID),
        ExportColumn("field_name", "Eigenes Feld", _TEXT),
        ExportColumn("field_value", "Wert des Feldes", _TEXT, requires=WRITE),
        ExportColumn("age_from", "Alter von", _INT),
        ExportColumn("age_to", "Alter bis", _INT),
        ExportColumn("birth_month", "Geburtsmonat", _INT),
        ExportColumn("unguarded", "Minderjährige ohne Erziehungsberechtigte", _BOOL),
        ExportColumn("incomplete", "Unvollständig", _TEXT),
        ExportColumn("former", "Auch Ausgetretene", _BOOL),
        ExportColumn("sort", "Sortierung", _TEXT),
        ExportColumn("group_by", "Gruppierung", _TEXT),
        ExportColumn("landscape", "Querformat", _BOOL),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
    ),
)

REGISTER_OWN_LIST_COLUMNS_SCHEMA = TableSchema(
    "register_own_list_columns",
    "Spalten eigener Listen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("list_id", "Liste (ID)", _ID),
        ExportColumn("list_name", "Liste", _TEXT),
        ExportColumn("position", "Stelle", _INT),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("field_id", "Eigenes Feld (ID)", _ID),
        ExportColumn("field_name", "Eigenes Feld", _TEXT),
        ExportColumn("label", "Überschrift", _TEXT),
    ),
)

REGISTER_RELATIONS_SCHEMA = TableSchema(
    "register_relations",
    "Beziehungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("person_a_id", "Person A (ID)", _ID),
        ExportColumn("person_a_name", "Person A", _TEXT),
        ExportColumn("kind_value_id", "Beziehungsart (ID)", _ID),
        ExportColumn("kind_name", "Beziehungsart", _TEXT),
        ExportColumn("person_b_id", "Person B (ID)", _ID),
        ExportColumn("person_b_name", "Person B", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("created_by_id", "Angelegt von (ID)", _ID),
        ExportColumn("created_by_name", "Angelegt von", _TEXT),
    ),
)

REGISTER_HONOURS_SCHEMA = TableSchema(
    "register_honours",
    "Ehrungskatalog",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("issuer", "Herausgeber", _TEXT),
        ExportColumn("basis", "Grundlage", _TEXT),
        ExportColumn("years", "Jahre", _INT),
        ExportColumn("function_id", "Funktion (ID)", _ID),
        ExportColumn("function_name", "Funktion", _TEXT),
        ExportColumn("min_active_years", "Mindestens aktive Jahre", _INT),
        ExportColumn("max_years_after_end", "Frist in Jahren", _INT),
        ExportColumn("own_club_only", "Nur Zeit im eigenen Verein", _BOOL),
        ExportColumn("grants_honorary", "Ist die Ehrenmitgliedschaft", _BOOL),
        ExportColumn("position", "Stelle", _INT),
        ExportColumn("archived", "Archiviert", _BOOL),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
    ),
)

REGISTER_HONOUR_CONDITIONS_SCHEMA = TableSchema(
    "register_honour_conditions",
    "Voraussetzungen der Ehrungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("honour_id", "Ehrung (ID)", _ID),
        ExportColumn("honour_name", "Ehrung", _TEXT),
        ExportColumn("position", "Stelle", _INT),
        ExportColumn("member_years", "Mitgliedsjahre", _INT),
        ExportColumn("office_years", "Amtsjahre", _INT),
    ),
)

REGISTER_HONOUR_OFFICES_SCHEMA = TableSchema(
    "register_honour_offices",
    "Funktionen der Ehrungen",
    (
        ExportColumn("honour_id", "Ehrung (ID)", _ID),
        ExportColumn("honour_name", "Ehrung", _TEXT),
        ExportColumn("function_id", "Funktion (ID)", _ID),
        ExportColumn("function_name", "Funktion", _TEXT),
    ),
)

REGISTER_PERSON_HONOURS_SCHEMA = TableSchema(
    "register_person_honours",
    "Ehrungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("person_id", "Person (ID)", _ID),
        ExportColumn("person_name", "Person", _TEXT),
        ExportColumn("honour_id", "Ehrung (ID)", _ID),
        ExportColumn("honour_name", "Ehrung", _TEXT),
        ExportColumn("state", "Stand", _TEXT),
        ExportColumn("year", "Jahr", _INT),
        ExportColumn("awarded_on", "Verliehen am", _DATE),
        ExportColumn("occasion", "Anlass", _TEXT),
        ExportColumn("remark", "Bemerkung", _TEXT),
        ExportColumn("has_certificate", "Hat eine Urkunde", _BOOL),
        ExportColumn("certificate_name", "Name der Urkunde", _TEXT),
        ExportColumn("certificate_file", "Urkunde im Archiv", _TEXT, requires=WRITE),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("created_by_id", "Angelegt von (ID)", _ID),
        ExportColumn("created_by_name", "Angelegt von", _TEXT),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

REGISTER_QUALIFICATIONS_SCHEMA = TableSchema(
    "register_qualifications",
    "Qualifikationen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("person_id", "Person (ID)", _ID),
        ExportColumn("person_name", "Person", _TEXT),
        ExportColumn("kind_value_id", "Qualifikation (ID)", _ID),
        ExportColumn("kind_name", "Qualifikation", _TEXT),
        ExportColumn("obtained_on", "Erworben am", _DATE),
        ExportColumn("valid_to", "Gültig bis", _DATE),
        ExportColumn("remark", "Bemerkung", _TEXT),
        ExportColumn("has_proof", "Hat einen Nachweis", _BOOL),
        ExportColumn("proof_name", "Name des Nachweises", _TEXT),
        ExportColumn("proof_file", "Nachweis im Archiv", _TEXT, requires=WRITE),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("created_by_id", "Angelegt von (ID)", _ID),
        ExportColumn("created_by_name", "Angelegt von", _TEXT),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

REGISTER_TEACHERS_SCHEMA = TableSchema(
    "register_teachers",
    "Ausbilder-Angaben",
    (
        ExportColumn("person_id", "Person (ID)", _ID),
        ExportColumn("person_name", "Person", _TEXT),
        ExportColumn("instruments", "Unterrichtete Instrumente", _TEXT),
        ExportColumn("students", "Schüler", _INT),
        ExportColumn("weekly_hours", "Wochenstunden", _TEXT),
        ExportColumn("remark", "Bemerkung", _TEXT),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

# Fees and bank data (#719): tables of their own that need the fees right, so the export of a reader
# without it leaves exactly these out. The IBAN never leaves the database: only its masked hint.
REGISTER_FEE_KINDS_SCHEMA = TableSchema(
    "register_fee_kinds",
    "Beitragsarten",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("books_id", "Rechtsträger (ID)", _ID),
        ExportColumn("legal_entity", "Rechtsträger", _TEXT),
        ExportColumn("amount", "Betrag in Euro", _TEXT),
        ExportColumn("rhythm", "Rhythmus", _TEXT),
        ExportColumn("due_month", "Fällig im Monat", _INT),
        ExportColumn("due_day", "Fällig am Tag", _INT),
        ExportColumn("suggest_max_age", "Vorschlag bis Alter", _INT),
        ExportColumn("suggest_status_id", "Vorschlag für Status (ID)", _ID),
        ExportColumn("suggest_status_name", "Vorschlag für Status", _TEXT),
        ExportColumn("family", "Familienbeitrag", _BOOL),
        ExportColumn("archived", "Archiviert", _BOOL),
        ExportColumn("position", "Reihenfolge", _INT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
    ),
    requires=FEES,
)

REGISTER_PERSON_FEES_SCHEMA = TableSchema(
    "register_person_fees",
    "Beiträge der Personen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("person_id", "Person (ID)", _ID),
        ExportColumn("person_name", "Person", _TEXT),
        ExportColumn("fee_kind_id", "Beitragsart (ID)", _ID),
        ExportColumn("fee_kind_name", "Beitragsart", _TEXT),
        ExportColumn("valid_from", "Gültig ab", _DATE),
        ExportColumn("valid_to", "Gültig bis", _DATE),
        ExportColumn("amount", "Eigener Betrag in Euro", _TEXT),
        ExportColumn("exempt", "Beitragsfrei", _BOOL),
        ExportColumn("payer_person_id", "Zahler (ID)", _ID),
        ExportColumn("payer_name", "Zahler", _TEXT),
        ExportColumn("remark", "Bemerkung", _TEXT),
    ),
    requires=FEES,
)

REGISTER_BANK_ACCOUNTS_SCHEMA = TableSchema(
    "register_bank_accounts",
    "Bankdaten",
    (
        ExportColumn("person_id", "Person (ID)", _ID),
        ExportColumn("person_name", "Person", _TEXT),
        ExportColumn("payment_method", "Zahlungsart", _TEXT),
        ExportColumn("has_iban", "Hat eine IBAN", _BOOL),
        ExportColumn("iban_hint", "IBAN (verkürzt)", _TEXT),
        ExportColumn("bic", "BIC", _TEXT),
        ExportColumn("holder_name", "Kontoinhaber", _TEXT),
        ExportColumn("holder_person_id", "Kontoinhaber, Person (ID)", _ID),
        ExportColumn("mandate_reference", "Mandatsreferenz", _TEXT),
        ExportColumn("mandate_date", "Mandat unterschrieben am", _DATE),
        ExportColumn("mandate_first_used", "Mandat erstmals benutzt am", _DATE),
        ExportColumn("mandate_last_used", "Mandat zuletzt benutzt am", _DATE),
        ExportColumn("mandate_outdated", "IBAN seit dem Mandat geändert", _BOOL),
        ExportColumn("last_mandate_reference", "Letztes Mandat, Referenz", _TEXT),
        ExportColumn("last_mandate_date", "Letztes Mandat, unterschrieben am", _DATE),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
    requires=FEES,
)

# Those of the club itself stand in ``register_bank_accounts``
REGISTER_MANDATES_SCHEMA = TableSchema(
    "register_mandates",
    "Mandate für weitere Rechtsträger",
    (
        ExportColumn("person_id", "Person (ID)", _ID),
        ExportColumn("person_name", "Person", _TEXT),
        ExportColumn("books_id", "Rechtsträger (ID)", _ID),
        ExportColumn("legal_entity", "Rechtsträger", _TEXT),
        ExportColumn("mandate_reference", "Mandatsreferenz", _TEXT),
        ExportColumn("mandate_date", "Mandat unterschrieben am", _DATE),
        ExportColumn("mandate_first_used", "Mandat erstmals benutzt am", _DATE),
        ExportColumn("mandate_last_used", "Mandat zuletzt benutzt am", _DATE),
        ExportColumn("mandate_outdated", "IBAN seit dem Mandat geändert", _BOOL),
        ExportColumn("last_mandate_reference", "Letztes Mandat, Referenz", _TEXT),
        ExportColumn("last_mandate_date", "Letztes Mandat, unterschrieben am", _DATE),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
    requires=FEES,
)

REGISTER_BANK_ACCESS_SCHEMA = TableSchema(
    "register_bank_access",
    "Zugriffe auf Bankdaten",
    (
        ExportColumn("at", "Zeitpunkt", _DATETIME),
        ExportColumn("action", "Aktion", _TEXT),
        ExportColumn("person_id", "Person (ID)", _ID),
        ExportColumn("member_number", "Mitgliedsnummer", _TEXT),
        ExportColumn("user_id", "Benutzer (ID)", _ID),
        ExportColumn("user_name", "Benutzer", _TEXT),
    ),
    requires=PROTOCOL,
)

REGISTER_SETTINGS_SCHEMA = TableSchema(
    "register_settings",
    "Einstellungen der Kartei",
    (
        ExportColumn("creditor_id", "Gläubiger-ID", _TEXT),
        ExportColumn("iban_hint", "IBAN des Vereins (verkürzt)", _TEXT),
        ExportColumn("account_holder", "Kontoinhaber", _TEXT),
        ExportColumn("honorary_exempt", "Ehrenmitglieder beitragsfrei", _BOOL),
        ExportColumn("joining_form", "Eigene Texte der Beitrittserklärung (JSON)", _TEXT),
    ),
    requires=FEES,
)

# That of the club itself stands in ``register_settings``
REGISTER_CREDITORS_SCHEMA = TableSchema(
    "register_creditors",
    "Einzug weiterer Rechtsträger",
    (
        ExportColumn("books_id", "Rechtsträger (ID)", _ID),
        ExportColumn("legal_entity", "Rechtsträger", _TEXT),
        ExportColumn("creditor_id", "Gläubiger-ID", _TEXT),
        ExportColumn("iban_hint", "IBAN des Rechtsträgers (verkürzt)", _TEXT),
        ExportColumn("account_holder", "Kontoinhaber", _TEXT),
        ExportColumn("honorary_exempt", "Ehrenmitglieder beitragsfrei", _BOOL),
        ExportColumn("joining_form", "Eigene Texte der Beitrittserklärung (JSON)", _TEXT),
    ),
    requires=FEES,
)

REGISTER_FEE_RUNS_SCHEMA = TableSchema(
    "register_fee_runs",
    "Beitragsläufe",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("title", "Bezeichnung", _TEXT),
        ExportColumn("books_id", "Rechtsträger (ID)", _ID),
        ExportColumn("legal_entity", "Rechtsträger", _TEXT),
        ExportColumn("group_id", "Gruppe (ID)", _ID),
        ExportColumn("group_name", "Gruppe", _TEXT),
        ExportColumn("status", "Status", _TEXT),
        ExportColumn("fee_kind_names", "Beitragsarten", _TEXT),
        ExportColumn("due_from", "Fällig ab", _DATE),
        ExportColumn("due_to", "Fällig bis", _DATE),
        ExportColumn("collect_on", "Einzug am", _DATE),
        ExportColumn("reference", "Kennung der Datei", _TEXT),
        ExportColumn("creditor_id", "Gläubiger-ID", _TEXT),
        ExportColumn("charge_count", "Forderungen", _INT),
        ExportColumn("charge_total", "Forderungen in Euro", _TEXT),
        ExportColumn("debit_count", "Lastschriften", _INT),
        ExportColumn("debit_total", "Lastschriften in Euro", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("closed_at", "Abgeschlossen am", _DATETIME),
        ExportColumn("cancelled_at", "Zurückgenommen am", _DATETIME),
    ),
    requires=FEES,
)

REGISTER_FEE_RUN_EXCLUSIONS_SCHEMA = TableSchema(
    "register_fee_run_exclusions",
    "Ausgenommene je Beitragslauf",
    (
        ExportColumn("run_id", "Beitragslauf (ID)", _ID),
        ExportColumn("person_id", "Person (ID)", _ID),
        ExportColumn("person_name", "Person", _TEXT),
    ),
    requires=FEES,
)

REGISTER_FEE_CHARGES_SCHEMA = TableSchema(
    "register_fee_charges",
    "Beitragsforderungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("run_id", "Beitragslauf (ID)", _ID),
        ExportColumn("books_id", "Rechtsträger (ID)", _ID),
        ExportColumn("legal_entity", "Rechtsträger", _TEXT),
        ExportColumn("payer_person_id", "Zahler (ID)", _ID),
        ExportColumn("payer_name", "Zahler", _TEXT),
        ExportColumn("payer_number", "Mitgliedsnummer des Zahlers", _TEXT),
        ExportColumn("person_id", "Person (ID)", _ID),
        ExportColumn("person_name", "Person", _TEXT),
        ExportColumn("person_number", "Mitgliedsnummer der Person", _TEXT),
        ExportColumn("fee_kind_id", "Beitragsart (ID)", _ID),
        ExportColumn("title", "Beitragsart", _TEXT),
        ExportColumn("period_from", "Zeitraum ab", _DATE),
        ExportColumn("period_to", "Zeitraum bis", _DATE),
        ExportColumn("due_on", "Fällig am", _DATE),
        ExportColumn("amount", "Betrag in Euro", _TEXT),
        ExportColumn("status", "Status", _TEXT),
        ExportColumn("to_collect", "Wird eingezogen", _BOOL),
        ExportColumn("paid_on", "Bezahlt am", _DATE),
        ExportColumn("paid_via", "Bezahlt per", _TEXT),
        ExportColumn("waived_on", "Erlassen am", _DATE),
        ExportColumn("waive_reason", "Grund des Erlasses", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
    ),
    requires=FEES,
)

REGISTER_FEE_COVERAGE_SCHEMA = TableSchema(
    "register_fee_coverage",
    "Berechnete Zeiträume je Person",
    (
        ExportColumn("person_id", "Person (ID)", _ID),
        ExportColumn("person_name", "Person", _TEXT),
        ExportColumn("fee_kind_id", "Beitragsart (ID)", _ID),
        ExportColumn("period_from", "Zeitraum ab", _DATE),
        ExportColumn("period_to", "Zeitraum bis", _DATE),
        ExportColumn("charge_id", "Forderung (ID)", _ID),
    ),
    requires=FEES,
)

REGISTER_FEE_DEBITS_SCHEMA = TableSchema(
    "register_fee_debits",
    "Lastschriften",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("run_id", "Beitragslauf (ID)", _ID),
        ExportColumn("payer_person_id", "Zahler (ID)", _ID),
        ExportColumn("payer_name", "Zahler", _TEXT),
        ExportColumn("payer_number", "Mitgliedsnummer des Zahlers", _TEXT),
        ExportColumn("holder_name", "Kontoinhaber", _TEXT),
        ExportColumn("mandate_reference", "Mandatsreferenz", _TEXT),
        ExportColumn("mandate_date", "Mandat unterschrieben am", _DATE),
        ExportColumn("sequence", "Art der Lastschrift", _TEXT),
        ExportColumn("amount", "Betrag in Euro", _TEXT),
        ExportColumn("end_to_end_id", "Ende-zu-Ende-Referenz", _TEXT),
        ExportColumn("purpose", "Verwendungszweck", _TEXT),
        ExportColumn("returned_on", "Rücklastschrift am", _DATE),
        ExportColumn("return_reason", "Grund der Rücklastschrift", _TEXT),
        ExportColumn("return_fee", "Gebühr der Bank in Euro", _TEXT),
    ),
    requires=FEES,
)

REGISTER_FEE_DEBIT_CHARGES_SCHEMA = TableSchema(
    "register_fee_debit_charges",
    "Forderungen je Lastschrift",
    (
        ExportColumn("debit_id", "Lastschrift (ID)", _ID),
        ExportColumn("charge_id", "Forderung (ID)", _ID),
        ExportColumn("active", "Gilt noch", _BOOL),
    ),
    requires=FEES,
)

REGISTER_RETENTION_SCHEMA = TableSchema(
    "register_retention",
    "Aufbewahrungsfristen der Kartei",
    (
        ExportColumn("left_months", "Monate nach dem Austritt", _INT),
        ExportColumn("deceased_months", "Monate nach dem Tod", _INT),
        ExportColumn("keep_chronicle", "Chronik behalten", _BOOL),
    ),
)

REGISTER_HONOUR_SETTINGS_SCHEMA = TableSchema(
    "register_honour_settings",
    "Regeln für alle Ehrungen",
    (
        ExportColumn("active_covers_supporting", "Aktive Ehrung ersetzt fördernde Stufen", _BOOL),
        ExportColumn(
            "honorary_ends_club_honours", "Ehrenmitglieder ohne weitere Vereinsehrungen", _BOOL
        ),
    ),
)

REGISTER_IMPORT_MATCHES_SCHEMA = TableSchema(
    "register_import_matches",
    "Zuordnungen des Imports",
    (
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("source", "Name in der Liste", _TEXT),
        ExportColumn("target", "Zuordnung", _TEXT),
        ExportColumn("person_id", "Person (ID)", _ID),
        ExportColumn("value_id", "Wert (ID)", _ID),
        ExportColumn("instrument_id", "Instrument (ID)", _ID),
    ),
)

TABLE_SCHEMAS = (
    REGISTER_VALUES_SCHEMA,
    REGISTER_PEOPLE_SCHEMA,
    REGISTER_CONTACTS_SCHEMA,
    REGISTER_STATUS_PERIODS_SCHEMA,
    REGISTER_AREA_PERIODS_SCHEMA,
    REGISTER_FUNCTION_PERIODS_SCHEMA,
    REGISTER_INSTRUMENTS_SCHEMA,
    REGISTER_ACCESS_LINKS_SCHEMA,
    REGISTER_CONSENTS_SCHEMA,
    REGISTER_CHANGE_NOTICES_SCHEMA,
    REGISTER_FIELDS_SCHEMA,
    REGISTER_FIELD_VALUES_SCHEMA,
    REGISTER_FIELD_VALUES_RESTRICTED_SCHEMA,
    REGISTER_OWN_LISTS_SCHEMA,
    REGISTER_OWN_LIST_COLUMNS_SCHEMA,
    REGISTER_RELATIONS_SCHEMA,
    REGISTER_HONOURS_SCHEMA,
    REGISTER_HONOUR_CONDITIONS_SCHEMA,
    REGISTER_HONOUR_OFFICES_SCHEMA,
    REGISTER_PERSON_HONOURS_SCHEMA,
    REGISTER_QUALIFICATIONS_SCHEMA,
    REGISTER_TEACHERS_SCHEMA,
    REGISTER_FEE_KINDS_SCHEMA,
    REGISTER_PERSON_FEES_SCHEMA,
    REGISTER_BANK_ACCOUNTS_SCHEMA,
    REGISTER_SETTINGS_SCHEMA,
    REGISTER_MANDATES_SCHEMA,
    REGISTER_CREDITORS_SCHEMA,
    REGISTER_FEE_RUNS_SCHEMA,
    REGISTER_FEE_RUN_EXCLUSIONS_SCHEMA,
    REGISTER_FEE_CHARGES_SCHEMA,
    REGISTER_FEE_COVERAGE_SCHEMA,
    REGISTER_FEE_DEBITS_SCHEMA,
    REGISTER_FEE_DEBIT_CHARGES_SCHEMA,
    REGISTER_RETENTION_SCHEMA,
    REGISTER_HONOUR_SETTINGS_SCHEMA,
    REGISTER_BANK_ACCESS_SCHEMA,
    REGISTER_IMPORT_MATCHES_SCHEMA,
)


def _person_name(person: RegisterPerson) -> str:
    """Writes the name of a person the way the lists show it.

    :param person: The person.
    :return: ``first last``, without the empty parts.
    """
    return " ".join(part for part in (person.first_name, person.last_name) if part)


def _period_rows(
    db: Session,
    model: Any,
    people: dict[Any, str],
    values: dict[Any, str],
    extra: tuple[str, ...],
) -> list[dict[str, Any]]:
    """Builds the rows of one table of periods of the people of the account.

    :param db: Database session.
    :param model: Period model (status, area or function).
    :param people: Display name by person id; its keys are the people of the account.
    :param values: Name of each value by id.
    :param extra: Names of the columns besides the shared ones that are copied as they are.
    :return: Rows of the matching schema, in a fixed order.
    """
    rows = db.scalars(
        select(model)
        .where(model.person_id.in_(people))
        .order_by(model.person_id, model.valid_from, model.id)
    )
    return [
        {
            "id": row.id,
            "person_id": row.person_id,
            "person_name": people[row.person_id],
            "value_id": row.value_id,
            "value_name": values.get(row.value_id, ""),
            "valid_from": row.valid_from,
            "valid_to": row.valid_to,
            "remark": row.remark,
            **{name: getattr(row, name) for name in extra},
        }
        for row in rows
    ]


def archive_name(name: str, key: str, fallback: str) -> str:
    """Names a stored file for the archive, keeping the type of the stored key.

    :param name: Name of the upload, may be empty or without a suffix.
    :param key: Key in the file store; its suffix decides the type.
    :param fallback: Name used when the upload has none.
    :return: A name that ends in the suffix of the key.
    """
    suffix = "." + key.rsplit(".", 1)[1] if "." in key.rsplit("/", 1)[-1] else ""
    base = name or fallback
    return base if not suffix or base.lower().endswith(suffix.lower()) else base + suffix


def _stored_files(
    people: Sequence[RegisterPerson],
    honours: Sequence[RegisterPersonHonour],
    qualifications: Sequence[RegisterPersonQualification],
) -> tuple[list[ExportFile], dict[tuple[str, Any], str]]:
    """Lists the files of the card index and the cell text that names each one.

    The cell holds the path below the group folder; the core replaces it by the real archive path
    (``ExportFile.table`` and ``column``). Without the right to edit members, the module export
    drops the file and empties the cell (``requires``).

    :param people: People of the club; those with a portrait are listed.
    :param honours: Honours of the people; those with a certificate are listed.
    :param qualifications: Qualifications of the people; those with a proof are listed.
    :return: The files and the cell text by kind (``photo``, ``certificate``, ``proof``) and id.
    """
    files: list[ExportFile] = []
    cells: dict[tuple[str, Any], str] = {}
    rows = (
        [("photo", "register_people", "photo_file", p.id, p.photo_key, "", "foto") for p in people]
        + [
            (
                "certificate",
                "register_person_honours",
                "certificate_file",
                e.id,
                e.certificate_key,
                e.certificate_name,
                "urkunde",
            )
            for e in honours
        ]
        + [
            (
                "proof",
                "register_qualifications",
                "proof_file",
                e.id,
                e.proof_key,
                e.proof_name,
                "nachweis",
            )
            for e in qualifications
        ]
    )
    for kind, table, column, row_id, key, name, fallback in rows:
        if not key:
            continue
        path = stored_file_path("mitglieder", f"{kind}s", row_id, archive_name(name, key, fallback))
        files.append(ExportFile(key, path, table, column, WRITE))
        cells[(kind, row_id)] = path
    return files, cells


def _fee_run_tables(
    db: Session, account_id: uuid.UUID, names: dict[uuid.UUID, str]
) -> list[ExportTable]:
    """Builds the tables of what the legal entities charged and collected (#720, #1391).

    The files for the bank stay out: they hold the IBANs of the members.

    :param db: Database session.
    :param account_id: The club.
    :param names: Names of the people by id.
    :return: Mandates and creditor data of the further ones, the runs with who was taken out, the
        charges with the periods they cover, the direct debits and which of them belong together.
    """
    groups = {
        group.id: group.name
        for group in db.scalars(select(Group).where(Group.account_id == account_id))
    }
    kinds: dict[uuid.UUID, list[str]] = {}
    for run_id, name in db.execute(
        select(RegisterFeeRunKind.run_id, RegisterFeeKind.name)
        .join(RegisterFeeKind, RegisterFeeKind.id == RegisterFeeRunKind.fee_kind_id)
        .where(RegisterFeeRunKind.account_id == account_id)
        .order_by(RegisterFeeKind.position, RegisterFeeKind.name)
    ):
        kinds.setdefault(run_id, []).append(name)

    entities = entity_names(db, account_id)

    def rows(model: Any, schema: TableSchema, *order: Any, **more: Any) -> ExportTable:
        """Copies the columns of a table; amounts as text, other values as they are stored.

        :param model: The model, with an ``account_id``.
        :param schema: Its schema.
        :param order: What the rows are ordered by.
        :param more: Functions for columns the model lacks, by name.
        :return: The table.
        """

        def value(row: Any, name: str) -> Any:
            found = more[name](row) if name in more else getattr(row, name)
            if isinstance(found, Decimal):
                return f"{found:.2f}"
            return enum_text(found) if isinstance(found, Enum) else found

        found = db.scalars(select(model).where(model.account_id == account_id).order_by(*order))
        return ExportTable.from_schema(
            schema,
            [{column.key: value(row, column.key) for column in schema.columns} for row in found],
        )

    def person_name(row: Any) -> str:
        """Names the person of a row.

        :param row: The row, with a ``person_id``.
        :return: The name.
        """
        return names.get(row.person_id, "")

    def legal_entity(row: Any) -> str:
        """Names the legal entity the money of a row goes to.

        :param row: The row, with a ``books_id``.
        :return: The name.
        """
        return entities[row.books_id]

    out, coverage = RegisterFeeRunExclusion, RegisterFeeCoverage
    mandate, creditor = RegisterMandate, RegisterCreditor
    run, charge, debit, link = (
        RegisterFeeRun,
        RegisterFeeCharge,
        RegisterFeeDebit,
        RegisterFeeDebitCharge,
    )
    return [
        rows(
            mandate,
            REGISTER_MANDATES_SCHEMA,
            mandate.person_id,
            mandate.books_id,
            person_name=person_name,
            legal_entity=legal_entity,
        ),
        rows(
            creditor,
            REGISTER_CREDITORS_SCHEMA,
            creditor.books_id,
            legal_entity=legal_entity,
            joining_form=lambda row: json_text(row.joining_form),
        ),
        rows(
            run,
            REGISTER_FEE_RUNS_SCHEMA,
            run.created_at,
            run.id,
            legal_entity=legal_entity,
            group_name=lambda row: groups.get(row.group_id, ""),
            fee_kind_names=lambda row: "; ".join(kinds.get(row.id, [])),
        ),
        rows(
            out,
            REGISTER_FEE_RUN_EXCLUSIONS_SCHEMA,
            out.run_id,
            out.person_id,
            person_name=person_name,
        ),
        rows(
            charge,
            REGISTER_FEE_CHARGES_SCHEMA,
            charge.due_on,
            charge.payer_name,
            charge.id,
            legal_entity=legal_entity,
        ),
        rows(
            coverage,
            REGISTER_FEE_COVERAGE_SCHEMA,
            coverage.period_from,
            coverage.person_id,
            coverage.fee_kind_id,
            person_name=person_name,
        ),
        rows(debit, REGISTER_FEE_DEBITS_SCHEMA, debit.run_id, debit.payer_name, debit.id),
        rows(link, REGISTER_FEE_DEBIT_CHARGES_SCHEMA, link.debit_id, link.charge_id),
    ]


def register_tables(db: Session, group: Group) -> ModuleTables:
    """Describes the whole card index of the account of a group as tables.

    :param db: Database session.
    :param group: The group to export; the card index of its account is exported, not only
        something that belongs to the group itself.
    :return: Tables of ``TABLE_SCHEMAS`` and the files they refer to: portraits, certificates of
        honours and proofs of qualifications, each below ``mitglieder/`` of the group folder.
    """
    account_id = group.account_id
    value_rows = db.scalars(
        select(RegisterValue)
        .where(RegisterValue.account_id == account_id)
        .order_by(RegisterValue.kind, RegisterValue.position, RegisterValue.id)
    ).all()
    group_names = dict(
        db.execute(select(Group.id, Group.name).where(Group.account_id == account_id)).all()
    )
    role_ids = {v.role_id for v in value_rows if v.role_id}
    role_names = (
        dict(
            db.execute(select(GroupRole.id, GroupRole.name).where(GroupRole.id.in_(role_ids))).all()
        )
        if role_ids
        else {}
    )
    values = {v.id: v.name for v in value_rows}
    people = db.scalars(
        select(RegisterPerson)
        .where(RegisterPerson.account_id == account_id)
        .order_by(RegisterPerson.member_number, RegisterPerson.id)
    ).all()
    names = {p.id: _person_name(p) for p in people}
    legal_entities = entity_names(db, account_id)
    user_ids = {p.user_id for p in people if p.user_id}
    user_names = (
        dict(db.execute(select(User.id, User.display_name).where(User.id.in_(user_ids))).all())
        if user_ids
        else {}
    )
    contacts = db.scalars(
        select(RegisterContact)
        .where(RegisterContact.person_id.in_(names))
        .order_by(RegisterContact.person_id, RegisterContact.position, RegisterContact.id)
    ).all()
    instruments = db.scalars(
        select(RegisterInstrument)
        .where(RegisterInstrument.person_id.in_(names))
        .order_by(RegisterInstrument.person_id, RegisterInstrument.rank, RegisterInstrument.id)
    ).all()
    instrument_ids = {i.instrument_id for i in instruments}
    instrument_names = (
        dict(
            db.execute(
                select(Instrument.id, Instrument.name).where(Instrument.id.in_(instrument_ids))
            ).all()
        )
        if instrument_ids
        else {}
    )
    links = db.scalars(
        select(RegisterAccessLink)
        .where(RegisterAccessLink.account_id == account_id)
        .order_by(
            RegisterAccessLink.person_id, RegisterAccessLink.created_at, RegisterAccessLink.id
        )
    ).all()
    link_user_ids = {
        uid for link in links for uid in (link.created_by_id, link.used_by_id) if uid is not None
    }
    link_user_names = (
        dict(db.execute(select(User.id, User.display_name).where(User.id.in_(link_user_ids))).all())
        if link_user_ids
        else {}
    )
    consents = db.scalars(
        select(RegisterConsent)
        .where(RegisterConsent.person_id.in_(names))
        .order_by(RegisterConsent.person_id, RegisterConsent.kind)
    ).all()
    notices = db.scalars(
        select(RegisterChangeNotice)
        .where(RegisterChangeNotice.account_id == account_id)
        .order_by(RegisterChangeNotice.person_id, RegisterChangeNotice.changed_at)
    ).all()
    relations = db.scalars(
        select(RegisterRelation)
        .where(RegisterRelation.account_id == account_id)
        .order_by(RegisterRelation.person_a_id, RegisterRelation.created_at, RegisterRelation.id)
    ).all()
    honours = db.scalars(
        select(RegisterHonour)
        .where(RegisterHonour.account_id == account_id)
        .order_by(RegisterHonour.position, RegisterHonour.name, RegisterHonour.id)
    ).all()
    honour_names = {h.id: h.name for h in honours}
    person_honours = db.scalars(
        select(RegisterPersonHonour)
        .where(RegisterPersonHonour.account_id == account_id)
        .order_by(
            RegisterPersonHonour.person_id,
            RegisterPersonHonour.created_at,
            RegisterPersonHonour.id,
        )
    ).all()
    qualifications = db.scalars(
        select(RegisterPersonQualification)
        .where(RegisterPersonQualification.account_id == account_id)
        .order_by(
            RegisterPersonQualification.person_id,
            RegisterPersonQualification.obtained_on,
            RegisterPersonQualification.id,
        )
    ).all()
    teachers = db.scalars(
        select(RegisterTeacher)
        .where(RegisterTeacher.account_id == account_id)
        .order_by(RegisterTeacher.person_id)
    ).all()
    fee_kinds = db.scalars(
        select(RegisterFeeKind)
        .where(RegisterFeeKind.account_id == account_id)
        .order_by(RegisterFeeKind.position, RegisterFeeKind.id)
    ).all()
    fee_kind_names = {k.id: k.name for k in fee_kinds}
    person_fees = db.scalars(
        select(RegisterPersonFee)
        .where(RegisterPersonFee.account_id == account_id)
        .order_by(RegisterPersonFee.person_id, RegisterPersonFee.valid_from, RegisterPersonFee.id)
    ).all()
    bank_accounts = db.scalars(
        select(RegisterBankAccount)
        .where(RegisterBankAccount.account_id == account_id)
        .order_by(RegisterBankAccount.person_id)
    ).all()
    bank_access = db.scalars(
        select(RegisterBankAccess)
        .where(RegisterBankAccess.account_id == account_id)
        .order_by(RegisterBankAccess.at, RegisterBankAccess.id)
    ).all()
    import_matches = db.scalars(
        select(RegisterImportMatch)
        .where(RegisterImportMatch.account_id == account_id)
        .order_by(RegisterImportMatch.kind, RegisterImportMatch.source)
    ).all()
    register_settings = db.scalar(
        select(RegisterSettings).where(RegisterSettings.account_id == account_id)
    )
    extra_user_ids = {
        uid
        for row in (*consents, *notices, *relations, *person_honours, *qualifications)
        for uid in (
            getattr(row, "changed_by_id", None),
            getattr(row, "done_by_id", None),
            getattr(row, "created_by_id", None),
        )
        if uid is not None
    }
    extra_user_names = (
        dict(
            db.execute(select(User.id, User.display_name).where(User.id.in_(extra_user_ids))).all()
        )
        if extra_user_ids
        else {}
    )
    kind_names = {v.id: v.name for v in value_rows}
    field_rows = db.scalars(
        select(RegisterField)
        .where(RegisterField.account_id == account_id)
        .order_by(RegisterField.position, RegisterField.name, RegisterField.id)
    ).all()
    field_by_id = {f.id: f for f in field_rows}
    own_lists = db.scalars(
        select(RegisterOwnList)
        .where(RegisterOwnList.account_id == account_id)
        .order_by(RegisterOwnList.name, RegisterOwnList.id)
    ).all()
    list_instruments = {each.instrument_id for each in own_lists if each.instrument_id}
    instrument_names = (
        dict(
            db.execute(
                select(Instrument.id, Instrument.name).where(Instrument.id.in_(list_instruments))
            ).all()
        )
        if list_instruments
        else {}
    )
    field_values = db.scalars(
        select(RegisterFieldValue)
        .where(RegisterFieldValue.field_id.in_(field_by_id))
        .order_by(RegisterFieldValue.person_id, RegisterFieldValue.field_id)
    ).all()

    def field_value_rows(restricted: bool) -> list[dict[str, Any]]:
        """Builds the rows of the values of the fields with one visibility.

        :param restricted: ``True`` for the fields only editors see.
        :return: Rows of ``_FIELD_VALUE_COLUMNS``.
        """
        return [
            {
                "id": v.id,
                "person_id": v.person_id,
                "person_name": names[v.person_id],
                "field_id": v.field_id,
                "field_name": field_by_id[v.field_id].name,
                "value": v.value,
            }
            for v in field_values
            if (field_by_id[v.field_id].visibility == FieldVisibility.EDIT) == restricted
        ]

    files, file_cells = _stored_files(people, person_honours, qualifications)

    return ModuleTables(
        [
            ExportTable.from_schema(
                REGISTER_VALUES_SCHEMA,
                [
                    {
                        "id": v.id,
                        "kind": enum_text(v.kind),
                        "name": v.name,
                        "meaning": enum_text(v.meaning),
                        "other_club": v.other_club,
                        "position": v.position,
                        "group_id": v.group_id,
                        "group_name": group_names.get(v.group_id, ""),
                        "role_id": v.role_id,
                        "role_name": role_names.get(v.role_id, ""),
                        "archived": v.archived,
                        "reverse_name": v.reverse_name,
                        "guardian": v.guardian,
                        "association_name": v.association_name,
                    }
                    for v in value_rows
                ],
            ),
            ExportTable.from_schema(
                REGISTER_PEOPLE_SCHEMA,
                [
                    {
                        "id": p.id,
                        "member_number": p.member_number,
                        "salutation": p.salutation,
                        "first_name": p.first_name,
                        "last_name": p.last_name,
                        "birth_name": p.birth_name,
                        "birth_date": p.birth_date,
                        "birth_place": p.birth_place,
                        "marital_status": p.marital_status,
                        "wedding_date": p.wedding_date,
                        "occupation": p.occupation,
                        "street": p.street,
                        "postal_code": p.postal_code,
                        "city": p.city,
                        "district": p.district,
                        "country": p.country,
                        "remark": p.remark,
                        "memo": p.memo,
                        "gema_free": p.gema_free,
                        "no_honours": p.no_honours,
                        "user_id": p.user_id,
                        "user_name": user_names.get(p.user_id, ""),
                        "has_photo": bool(p.photo_key),
                        "photo_file": file_cells.get(("photo", p.id), ""),
                        "erased_on": p.erased_on,
                        "created_at": p.created_at,
                        "updated_at": p.updated_at,
                    }
                    for p in people
                ],
            ),
            ExportTable.from_schema(
                REGISTER_CONTACTS_SCHEMA,
                [
                    {
                        "id": c.id,
                        "person_id": c.person_id,
                        "person_name": names[c.person_id],
                        "kind": enum_text(c.kind),
                        "scope": enum_text(c.scope),
                        "value": c.value,
                        "remark": c.remark,
                        "sharing": enum_text(c.sharing),
                        "position": c.position,
                    }
                    for c in contacts
                ],
            ),
            ExportTable.from_schema(
                REGISTER_STATUS_PERIODS_SCHEMA,
                _period_rows(db, RegisterStatusPeriod, names, values, ("counts_for_honours",)),
            ),
            ExportTable.from_schema(
                REGISTER_AREA_PERIODS_SCHEMA,
                _period_rows(db, RegisterAreaPeriod, names, values, ()),
            ),
            ExportTable.from_schema(
                REGISTER_FUNCTION_PERIODS_SCHEMA,
                _period_rows(db, RegisterFunctionPeriod, names, values, ()),
            ),
            ExportTable.from_schema(
                REGISTER_INSTRUMENTS_SCHEMA,
                [
                    {
                        "id": i.id,
                        "person_id": i.person_id,
                        "person_name": names[i.person_id],
                        "instrument_id": i.instrument_id,
                        "instrument_name": instrument_names.get(i.instrument_id, ""),
                        "rank": i.rank,
                        "valid_from": i.valid_from,
                        "valid_to": i.valid_to,
                        "remark": i.remark,
                    }
                    for i in instruments
                ],
            ),
            ExportTable.from_schema(
                REGISTER_ACCESS_LINKS_SCHEMA,
                [
                    {
                        "id": link.id,
                        "person_id": link.person_id,
                        "person_name": names[link.person_id],
                        "created_at": link.created_at,
                        "created_by_id": link.created_by_id,
                        "created_by_name": link_user_names.get(link.created_by_id, ""),
                        "expires_at": link.expires_at,
                        "used_at": link.used_at,
                        "used_by_id": link.used_by_id,
                        "used_by_name": link_user_names.get(link.used_by_id, ""),
                        "revoked_at": link.revoked_at,
                    }
                    for link in links
                ],
            ),
            ExportTable.from_schema(
                REGISTER_CONSENTS_SCHEMA,
                [
                    {
                        "id": c.id,
                        "person_id": c.person_id,
                        "person_name": names[c.person_id],
                        "kind": enum_text(c.kind),
                        "granted": c.granted,
                        "changed_at": c.changed_at,
                        "changed_by_id": c.changed_by_id,
                        "changed_by_name": extra_user_names.get(c.changed_by_id, ""),
                    }
                    for c in consents
                ],
            ),
            ExportTable.from_schema(
                REGISTER_CHANGE_NOTICES_SCHEMA,
                [
                    {
                        "id": n.id,
                        "person_id": n.person_id,
                        "person_name": names[n.person_id],
                        "part": enum_text(n.part),
                        "changed_at": n.changed_at,
                        "changed_by_id": n.changed_by_id,
                        "changed_by_name": extra_user_names.get(n.changed_by_id, ""),
                        "done_at": n.done_at,
                        "done_by_id": n.done_by_id,
                        "done_by_name": extra_user_names.get(n.done_by_id, ""),
                    }
                    for n in notices
                ],
            ),
            ExportTable.from_schema(
                REGISTER_FIELDS_SCHEMA,
                [
                    {
                        "id": f.id,
                        "name": f.name,
                        "kind": enum_text(f.kind),
                        "choices": "; ".join(f.choices),
                        "visibility": enum_text(f.visibility),
                        "position": f.position,
                        "created_at": f.created_at,
                    }
                    for f in field_rows
                ],
            ),
            ExportTable.from_schema(REGISTER_FIELD_VALUES_SCHEMA, field_value_rows(False)),
            ExportTable.from_schema(
                REGISTER_FIELD_VALUES_RESTRICTED_SCHEMA, field_value_rows(True)
            ),
            ExportTable.from_schema(
                REGISTER_OWN_LISTS_SCHEMA,
                [
                    {
                        "id": o.id,
                        "name": o.name,
                        "description": o.description,
                        "query": o.query,
                        # The noted name of a value that is gone
                        "status_id": o.status_id,
                        "status_name": kind_names.get(o.status_id, o.status_name),
                        "area_id": o.area_id,
                        "area_name": kind_names.get(o.area_id, o.area_name),
                        "function_id": o.function_id,
                        "function_name": kind_names.get(o.function_id, o.function_name),
                        "instrument_id": o.instrument_id,
                        "instrument_name": instrument_names.get(o.instrument_id, o.instrument_name),
                        "field_id": o.field_id,
                        "field_name": field_by_id[o.field_id].name if o.field_id else o.field_name,
                        "field_value": o.field_value,
                        "age_from": o.age_from,
                        "age_to": o.age_to,
                        "birth_month": o.birth_month,
                        "unguarded": o.unguarded,
                        "incomplete": o.incomplete,
                        "former": o.former,
                        "sort": o.sort,
                        "group_by": enum_text(o.group_by),
                        "landscape": o.landscape,
                        "created_at": o.created_at,
                    }
                    for o in own_lists
                ],
            ),
            ExportTable.from_schema(
                REGISTER_OWN_LIST_COLUMNS_SCHEMA,
                [
                    {
                        "id": c.id,
                        "list_id": o.id,
                        "list_name": o.name,
                        "position": c.position,
                        "kind": enum_text(c.kind),
                        "field_id": c.field_id,
                        "field_name": field_by_id[c.field_id].name
                        if c.field_id
                        else (c.label if c.kind == ListColumnKind.FIELD else ""),
                        "label": c.label if c.kind == ListColumnKind.BLANK else "",
                    }
                    for o in own_lists
                    for c in o.columns
                ],
            ),
            ExportTable.from_schema(
                REGISTER_RELATIONS_SCHEMA,
                [
                    {
                        "id": r.id,
                        "person_a_id": r.person_a_id,
                        "person_a_name": names[r.person_a_id],
                        "kind_value_id": r.kind_value_id,
                        "kind_name": kind_names.get(r.kind_value_id, ""),
                        "person_b_id": r.person_b_id,
                        "person_b_name": names[r.person_b_id],
                        "created_at": r.created_at,
                        "created_by_id": r.created_by_id,
                        "created_by_name": extra_user_names.get(r.created_by_id, ""),
                    }
                    for r in relations
                ],
            ),
            ExportTable.from_schema(
                REGISTER_HONOURS_SCHEMA,
                [
                    {
                        "id": h.id,
                        "name": h.name,
                        "issuer": enum_text(h.issuer),
                        "basis": enum_text(h.basis),
                        "years": h.years,
                        "function_id": h.function_value_id,
                        "function_name": values.get(h.function_value_id, ""),
                        "min_active_years": h.min_active_years,
                        "max_years_after_end": h.max_years_after_end,
                        "own_club_only": h.own_club_only,
                        "grants_honorary": h.grants_honorary,
                        "position": h.position,
                        "archived": h.archived,
                        "created_at": h.created_at,
                    }
                    for h in honours
                ],
            ),
            ExportTable.from_schema(
                REGISTER_HONOUR_CONDITIONS_SCHEMA,
                [
                    {
                        "id": condition.id,
                        "honour_id": h.id,
                        "honour_name": h.name,
                        "position": condition.position,
                        "member_years": condition.member_years,
                        "office_years": condition.office_years,
                    }
                    for h in honours
                    for condition in h.conditions
                ],
            ),
            ExportTable.from_schema(
                REGISTER_HONOUR_OFFICES_SCHEMA,
                [
                    {
                        "honour_id": h.id,
                        "honour_name": h.name,
                        "function_id": value_id,
                        "function_name": values.get(value_id, ""),
                    }
                    for h in honours
                    for value_id in sorted(chosen_functions(h), key=str)
                ],
            ),
            ExportTable.from_schema(
                REGISTER_PERSON_HONOURS_SCHEMA,
                [
                    {
                        "id": e.id,
                        "person_id": e.person_id,
                        "person_name": names[e.person_id],
                        "honour_id": e.honour_id,
                        "honour_name": honour_names.get(e.honour_id, ""),
                        "state": enum_text(e.state),
                        "year": e.year,
                        "awarded_on": e.awarded_on,
                        "occasion": e.occasion,
                        "remark": e.remark,
                        "has_certificate": bool(e.certificate_key),
                        "certificate_name": e.certificate_name,
                        "certificate_file": file_cells.get(("certificate", e.id), ""),
                        "created_at": e.created_at,
                        "created_by_id": e.created_by_id,
                        "created_by_name": extra_user_names.get(e.created_by_id, ""),
                        "updated_at": e.updated_at,
                    }
                    for e in person_honours
                ],
            ),
            ExportTable.from_schema(
                REGISTER_QUALIFICATIONS_SCHEMA,
                [
                    {
                        "id": e.id,
                        "person_id": e.person_id,
                        "person_name": names[e.person_id],
                        "kind_value_id": e.kind_value_id,
                        "kind_name": values.get(e.kind_value_id, ""),
                        "obtained_on": e.obtained_on,
                        "valid_to": e.valid_to,
                        "remark": e.remark,
                        "has_proof": bool(e.proof_key),
                        "proof_name": e.proof_name,
                        "proof_file": file_cells.get(("proof", e.id), ""),
                        "created_at": e.created_at,
                        "created_by_id": e.created_by_id,
                        "created_by_name": extra_user_names.get(e.created_by_id, ""),
                        "updated_at": e.updated_at,
                    }
                    for e in qualifications
                ],
            ),
            ExportTable.from_schema(
                REGISTER_TEACHERS_SCHEMA,
                [
                    {
                        "person_id": t.person_id,
                        "person_name": names[t.person_id],
                        "instruments": t.instruments,
                        "students": t.students,
                        "weekly_hours": None if t.weekly_hours is None else f"{t.weekly_hours:g}",
                        "remark": t.remark,
                        "updated_at": t.updated_at,
                    }
                    for t in teachers
                ],
            ),
            ExportTable.from_schema(
                REGISTER_FEE_KINDS_SCHEMA,
                [
                    {
                        "id": k.id,
                        "name": k.name,
                        "books_id": k.books_id,
                        "legal_entity": legal_entities[k.books_id],
                        "amount": f"{k.amount:.2f}",
                        "rhythm": enum_text(k.rhythm),
                        "due_month": k.due_month,
                        "due_day": k.due_day,
                        "suggest_max_age": k.suggest_max_age,
                        "suggest_status_id": k.suggest_status_id,
                        "suggest_status_name": values.get(k.suggest_status_id, ""),
                        "family": k.family,
                        "archived": k.archived,
                        "position": k.position,
                        "created_at": k.created_at,
                    }
                    for k in fee_kinds
                ],
            ),
            ExportTable.from_schema(
                REGISTER_PERSON_FEES_SCHEMA,
                [
                    {
                        "id": f.id,
                        "person_id": f.person_id,
                        "person_name": names[f.person_id],
                        "fee_kind_id": f.fee_kind_id,
                        "fee_kind_name": fee_kind_names.get(f.fee_kind_id, ""),
                        "valid_from": f.valid_from,
                        "valid_to": f.valid_to,
                        "amount": None if f.amount is None else f"{f.amount:.2f}",
                        "exempt": f.exempt,
                        "payer_person_id": f.payer_person_id,
                        "payer_name": names.get(f.payer_person_id, ""),
                        "remark": f.remark,
                    }
                    for f in person_fees
                ],
            ),
            ExportTable.from_schema(
                REGISTER_BANK_ACCOUNTS_SCHEMA,
                [
                    {
                        "person_id": b.person_id,
                        "person_name": names[b.person_id],
                        "payment_method": enum_text(b.payment_method),
                        "has_iban": bool(b.iban_token),
                        "iban_hint": b.iban_hint,
                        "bic": b.bic,
                        "holder_name": b.holder_name,
                        "holder_person_id": b.holder_person_id,
                        "mandate_reference": b.mandate_reference,
                        "mandate_date": b.mandate_date,
                        "mandate_first_used": b.mandate_first_used,
                        "mandate_last_used": b.mandate_last_used,
                        "mandate_outdated": b.mandate_outdated,
                        "last_mandate_reference": b.last_mandate_reference,
                        "last_mandate_date": b.last_mandate_date,
                        "updated_at": b.updated_at,
                    }
                    for b in bank_accounts
                ],
            ),
            ExportTable.from_schema(
                REGISTER_SETTINGS_SCHEMA,
                [
                    {
                        "creditor_id": register_settings.creditor_id,
                        "iban_hint": register_settings.iban_hint,
                        "account_holder": register_settings.account_holder,
                        "honorary_exempt": register_settings.honorary_exempt,
                        "joining_form": json_text(register_settings.joining_form),
                    }
                ]
                if register_settings
                and (
                    register_settings.creditor_id
                    or register_settings.iban_token
                    or register_settings.honorary_exempt
                    or register_settings.joining_form
                )
                else [],
            ),
            *_fee_run_tables(db, account_id, names),
            ExportTable.from_schema(
                REGISTER_IMPORT_MATCHES_SCHEMA,
                [
                    {
                        "kind": m.kind,
                        "source": m.source,
                        "target": m.target,
                        "person_id": m.person_id,
                        "value_id": m.value_id,
                        "instrument_id": m.instrument_id,
                    }
                    for m in import_matches
                ],
            ),
            ExportTable.from_schema(
                REGISTER_BANK_ACCESS_SCHEMA,
                [
                    {
                        "at": a.at,
                        "action": a.action,
                        "person_id": a.person_id,
                        "member_number": a.member_number,
                        "user_id": a.user_id,
                        "user_name": a.user_name,
                    }
                    for a in bank_access
                ],
            ),
            ExportTable.from_schema(
                REGISTER_RETENTION_SCHEMA,
                [
                    {
                        "left_months": register_settings.retention_left_months,
                        "deceased_months": register_settings.retention_deceased_months,
                        "keep_chronicle": register_settings.keep_chronicle,
                    }
                ]
                if register_settings
                else [],
            ),
            ExportTable.from_schema(
                REGISTER_HONOUR_SETTINGS_SCHEMA,
                [
                    {
                        "active_covers_supporting": register_settings.active_covers_supporting,
                        "honorary_ends_club_honours": register_settings.honorary_ends_club_honours,
                    }
                ]
                if register_settings
                else [],
            ),
        ],
        files,
    )
