# SPDX-License-Identifier: AGPL-3.0-or-later
"""The module Ausschuss in the table export: everything the committee stores as tables (#728).

Tables of the offices, settings and seats, the rubrics and their responsibles, templates, meetings
with their versions, attendance, sections, topics and their responsibles, the sent reminders,
agenda items, decisions, tasks and their people, appointments, birthdays, documents (as files),
signatures, regulations with versions, sections and paragraphs, the elections with their
candidates, and the letters with recipients, address book and templates (``letter_export.py``,
#1433). Each schema is a constant, ``committee_tables`` fills them with
rows; ``docs/export.md`` documents every column (``tests/test_export_docs.py``).

Rules: every row has its ``id``; a reference is ``<x>_id`` plus the readable name beside it; a
person is a ``membership_id`` plus ``name`` (the display name of the membership or the name typed
in). Everything is read with one query per table and group, so the number of queries does not grow
with the data. Confidential topics, items and documents are exported and carry ``confidential``
(the account export is for the owner; the export of one module leaves them out for a reader
without the right, see ``export_restrict.py``).

Left out on purpose: the deletion records of the offline sync (``CommitteeSyncDeletion``, only
bookkeeping for the app), what ids in imported minutes mean (``CommitteeStoredId``, the account
export carries it in ``export.json``), the preview images of documents (they are made from the
original again) and the secrets, of which this module has none. Times
are aware UTC values, the writers turn them into local time.
"""

import uuid
from typing import Any

from sqlalchemy.orm import Session

from tutti.groups.table_export import (
    ColumnKind,
    ExportColumn,
    ExportFile,
    ExportTable,
    ModuleTables,
    TableSchema,
)
from tutti.groups.table_helpers import (
    Names,
    column_default,
    enum_text,
    group_rows,
    hm_text,
    json_text,
    stamps,
    stored_file_path,
)
from tutti.models import (
    CommitteeAppointment,
    CommitteeAttendance,
    CommitteeBirthday,
    CommitteeBylaw,
    CommitteeBylawParagraph,
    CommitteeBylawSection,
    CommitteeBylawVersion,
    CommitteeDecision,
    CommitteeDecisionLink,
    CommitteeDocument,
    CommitteeElection,
    CommitteeElectionCandidate,
    CommitteeItem,
    CommitteeItemLink,
    CommitteeMeeting,
    CommitteeMeetingVersion,
    CommitteeOffice,
    CommitteeReminderSent,
    CommitteeRubric,
    CommitteeRubricResponsible,
    CommitteeSeat,
    CommitteeSection,
    CommitteeSettings,
    CommitteeSignature,
    CommitteeTask,
    CommitteeTaskAssignee,
    CommitteeTemplate,
    CommitteeTemplateSection,
    CommitteeTopic,
    CommitteeTopicResponsible,
    Group,
)
from tutti.modules.ausschuss.letter_export import LETTER_ORDER, LETTER_SCHEMAS, letter_tables
from tutti.modules.ausschuss.visibility import confidential_object_ids

_TEXT, _INT, _DECIMAL, _BOOL, _DATE, _DATETIME, _ID = (
    ColumnKind.TEXT,
    ColumnKind.INT,
    ColumnKind.DECIMAL,
    ColumnKind.BOOL,
    ColumnKind.DATE,
    ColumnKind.DATETIME,
    ColumnKind.ID,
)


_RULES = (
    ExportColumn("quorum_mode", "Beschlussfähigkeit", _TEXT),
    ExportColumn("quorum_numerator", "Zähler der Beschlussfähigkeit", _INT),
    ExportColumn("quorum_denominator", "Nenner der Beschlussfähigkeit", _INT),
    ExportColumn("online_counts", "Online Teilnehmende zählen", _BOOL),
    ExportColumn("default_majority", "Standardmehrheit", _TEXT),
    ExportColumn("casting_vote", "Stichentscheid", _BOOL),
    ExportColumn("chair_from_offices", "Vorsitz aus den Ämtern", _BOOL),
    ExportColumn("signature_lines", "Unterschriftszeilen", _TEXT),
)

_ASSEMBLY = (
    ExportColumn("kind", "Art der Sitzung", _TEXT),
    ExportColumn("notice_days", "Einladungsfrist (Tage)", _INT),
    ExportColumn("notice_form", "Form der Einladung", _TEXT),
    ExportColumn("motion_days", "Antragsfrist (Tage)", _INT),
    ExportColumn("extraordinary", "Außerordentlich", _BOOL),
)

_CREATED = (
    ExportColumn("created_at", "Angelegt am", _DATETIME),
    ExportColumn("updated_at", "Geändert am", _DATETIME),
)

COMMITTEE_OFFICES_SCHEMA = TableSchema(
    "committee_offices",
    "Ämter",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("seats_min", "Mindestzahl der Plätze", _INT),
        ExportColumn("seats_max", "Höchstzahl der Plätze", _INT),
        ExportColumn("in_committee", "Im Ausschuss", _BOOL),
        ExportColumn("appointment", "Besetzung", _TEXT),
        ExportColumn("term_years", "Amtszeit (Jahre)", _INT),
        ExportColumn("is_chair", "Vorsitz", _BOOL),
        ExportColumn("position", "Position", _INT),
        ExportColumn("bylaw_ref", "Fundstelle in der Satzung", _TEXT),
        *_CREATED,
    ),
)

COMMITTEE_SETTINGS_SCHEMA = TableSchema(
    "committee_settings",
    "Einstellungen Ausschuss",
    (
        ExportColumn("id", "ID (Gruppe)", _ID),
        ExportColumn("next_assembly_on", "Nächste Mitgliederversammlung", _DATE),
        ExportColumn("hint_many_offices", "Hinweis zu mehreren Ämtern", _BOOL),
        ExportColumn("hint_chair_staffing", "Hinweis zur Besetzung des Vorsitzes", _BOOL),
        ExportColumn("hint_auditor_in_committee", "Hinweis zur Kassenprüfung", _BOOL),
        ExportColumn("sign_without_drawing", "Unterschrift ohne Zeichnung", _BOOL),
        ExportColumn("sign_on_device", "Unterschrift am Gerät", _BOOL),
        ExportColumn("reminders_enabled", "Erinnerungen an Zuständige", _BOOL),
        ExportColumn("reminder_days_before", "Erinnerung: Tage vor der Sitzung", _INT),
        ExportColumn("reminder_hour", "Erinnerung: Uhrzeit (Stunde)", _INT),
        ExportColumn("letter_sender", "Schreiben: Absender", _TEXT),
        ExportColumn("letter_footer", "Schreiben: Fußzeile", _TEXT),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

COMMITTEE_SEATS_SCHEMA = TableSchema(
    "committee_seats",
    "Plätze im Ausschuss",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("office_id", "ID des Amts", _ID),
        ExportColumn("office_name", "Amt", _TEXT),
        ExportColumn("membership_id", "ID der Mitgliedschaft (Person)", _ID),
        ExportColumn("name", "Person", _TEXT),
        ExportColumn("short_name", "Kurzname", _TEXT),
        ExportColumn("function", "Funktion", _TEXT),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("elected_on", "Gewählt am", _DATE),
        ExportColumn("elected_until", "Gewählt bis", _DATE),
        ExportColumn("active_from", "Aktiv von", _DATE),
        ExportColumn("active_to", "Aktiv bis", _DATE),
        ExportColumn("position", "Position", _INT),
        *_CREATED,
    ),
)

COMMITTEE_RUBRICS_SCHEMA = TableSchema(
    "committee_rubrics",
    "Rubriken",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("position", "Position", _INT),
        ExportColumn("archived", "Archiviert", _BOOL),
        *_CREATED,
    ),
)

COMMITTEE_RUBRIC_RESPONSIBLES_SCHEMA = TableSchema(
    "committee_rubric_responsibles",
    "Zuständige für Rubriken",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("rubric_id", "ID der Rubrik", _ID),
        ExportColumn("rubric_name", "Rubrik", _TEXT),
        ExportColumn("membership_id", "ID der Mitgliedschaft (Person)", _ID),
        ExportColumn("member_name", "Person", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
    ),
)

COMMITTEE_TEMPLATES_SCHEMA = TableSchema(
    "committee_templates",
    "Sitzungsvorlagen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("title", "Titel", _TEXT),
        ExportColumn("location", "Ort", _TEXT),
        ExportColumn("starts_at", "Beginn", _TEXT),
        ExportColumn("ends_at", "Ende", _TEXT),
        ExportColumn("is_default", "Standard", _BOOL),
        *_RULES,
        *_ASSEMBLY,
        *_CREATED,
    ),
)

COMMITTEE_TEMPLATE_SECTIONS_SCHEMA = TableSchema(
    "committee_template_sections",
    "Rubriken der Vorlagen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("template_id", "ID der Vorlage", _ID),
        ExportColumn("template_name", "Vorlage", _TEXT),
        ExportColumn("rubric_id", "ID der Rubrik", _ID),
        ExportColumn("rubric_name", "Rubrik", _TEXT),
        ExportColumn("position", "Position", _INT),
        ExportColumn("blocks", "Bausteine", _TEXT),
        ExportColumn("preset", "Textvorgabe", _TEXT),
        *_CREATED,
    ),
)

COMMITTEE_MEETINGS_SCHEMA = TableSchema(
    "committee_meetings",
    "Sitzungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("title", "Titel", _TEXT),
        ExportColumn("day", "Tag", _DATE),
        ExportColumn("starts_at", "Beginn", _TEXT),
        ExportColumn("ends_at", "Ende", _TEXT),
        ExportColumn("location", "Ort", _TEXT),
        ExportColumn("online_url", "Online-Adresse", _TEXT),
        ExportColumn("status", "Status", _TEXT),
        ExportColumn("chair_membership_id", "ID der Mitgliedschaft (Sitzungsleitung)", _ID),
        ExportColumn("chair_name", "Sitzungsleitung", _TEXT),
        ExportColumn("minutes_by_membership_id", "ID der Mitgliedschaft (Protokollführung)", _ID),
        ExportColumn("minutes_by_name", "Protokollführung", _TEXT),
        ExportColumn("template_id", "ID der Vorlage", _ID),
        ExportColumn("template_name", "Vorlage", _TEXT),
        ExportColumn("previous_meeting_id", "ID der vorigen Sitzung", _ID),
        ExportColumn("previous_meeting_title", "Vorige Sitzung", _TEXT),
        ExportColumn("imported", "Übernommen", _BOOL),
        ExportColumn("published_on", "Einladung veröffentlicht am", _DATE),
        ExportColumn("voters_present", "Stimmberechtigte anwesend", _INT),
        ExportColumn("guests", "Gäste", _INT),
        *_RULES,
        *_ASSEMBLY,
        ExportColumn("finalised_at", "Abgeschlossen am", _DATETIME),
        ExportColumn("finalised_by_id", "Benutzer-ID (Abschluss)", _ID),
        ExportColumn("finalised_by_name", "Abschluss", _TEXT),
        ExportColumn("snapshot", "Stand des Protokolls (JSON)", _TEXT),
        *_CREATED,
    ),
)

COMMITTEE_MEETING_VERSIONS_SCHEMA = TableSchema(
    "committee_meeting_versions",
    "Frühere Protokollstände",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("meeting_id", "ID der Sitzung", _ID),
        ExportColumn("meeting_title", "Sitzung", _TEXT),
        ExportColumn("snapshot", "Stand des Protokolls (JSON)", _TEXT),
        ExportColumn("snapshot_sha256", "Prüfsumme", _TEXT),
        ExportColumn("finalised_at", "Abgeschlossen am", _DATETIME),
        ExportColumn("finalised_by_id", "Benutzer-ID (Abschluss)", _ID),
        ExportColumn("finalised_by_name", "Abschluss", _TEXT),
        ExportColumn("reopened_at", "Wieder geöffnet am", _DATETIME),
        ExportColumn("reopened_reason", "Grund", _TEXT),
        *_CREATED,
    ),
)

COMMITTEE_ATTENDANCES_SCHEMA = TableSchema(
    "committee_attendances",
    "Anwesenheit",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("meeting_id", "ID der Sitzung", _ID),
        ExportColumn("meeting_title", "Sitzung", _TEXT),
        ExportColumn("membership_id", "ID der Mitgliedschaft (Person)", _ID),
        ExportColumn("name", "Person", _TEXT),
        ExportColumn("status", "Status", _TEXT),
        *_CREATED,
    ),
)

COMMITTEE_SECTIONS_SCHEMA = TableSchema(
    "committee_sections",
    "Rubriken der Sitzungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("meeting_id", "ID der Sitzung", _ID),
        ExportColumn("meeting_title", "Sitzung", _TEXT),
        ExportColumn("rubric_id", "ID der Rubrik", _ID),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("position", "Position", _INT),
        ExportColumn("blocks", "Bausteine", _TEXT),
        *_CREATED,
    ),
)

COMMITTEE_TOPICS_SCHEMA = TableSchema(
    "committee_topics",
    "Themenspeicher",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("title", "Titel", _TEXT),
        ExportColumn("description", "Beschreibung", _TEXT),
        ExportColumn("rubric_id", "ID der Rubrik", _ID),
        ExportColumn("rubric_name", "Rubrik", _TEXT),
        ExportColumn("status", "Status", _TEXT),
        ExportColumn("requested_by_membership_id", "ID der Mitgliedschaft (angefragt von)", _ID),
        ExportColumn("requested_by_name", "Angefragt von", _TEXT),
        ExportColumn("wanted_for", "Gewünscht für", _DATE),
        ExportColumn("confidential", "Vertraulich", _BOOL),
        ExportColumn("is_motion", "Antrag", _BOOL),
        ExportColumn("received_on", "Eingegangen am", _DATE),
        ExportColumn("motion_by", "Antrag von", _TEXT),
        *_CREATED,
    ),
)

COMMITTEE_TOPIC_RESPONSIBLES_SCHEMA = TableSchema(
    "committee_topic_responsibles",
    "Zuständige für Themen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("topic_id", "ID des Themas", _ID),
        ExportColumn("topic_title", "Thema", _TEXT),
        ExportColumn("membership_id", "ID der Mitgliedschaft (Person)", _ID),
        ExportColumn("member_name", "Person", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
    ),
)

COMMITTEE_REMINDERS_SENT_SCHEMA = TableSchema(
    "committee_reminders_sent",
    "Versendete Erinnerungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("meeting_id", "ID der Sitzung", _ID),
        ExportColumn("meeting_title", "Sitzung", _TEXT),
        ExportColumn("meeting_day", "Tag der Sitzung", _DATE),
        ExportColumn("membership_id", "ID der Mitgliedschaft (Person)", _ID),
        ExportColumn("member_name", "Person", _TEXT),
        ExportColumn("sent_at", "Versendet am", _DATETIME),
        ExportColumn("attempts", "Versuche", _INT),
        ExportColumn("last_attempt_at", "Letzter Versuch am", _DATETIME),
    ),
)

COMMITTEE_ITEMS_SCHEMA = TableSchema(
    "committee_items",
    "Tagesordnungspunkte",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("meeting_id", "ID der Sitzung", _ID),
        ExportColumn("meeting_title", "Sitzung", _TEXT),
        ExportColumn("section_id", "ID der Rubrik in der Sitzung", _ID),
        ExportColumn("section_name", "Rubrik", _TEXT),
        ExportColumn("topic_id", "ID des Themas", _ID),
        ExportColumn("topic_title", "Thema", _TEXT),
        ExportColumn("title", "Titel", _TEXT),
        ExportColumn("preparation", "Vorbereitung", _TEXT),
        ExportColumn("result", "Ergebnis", _TEXT),
        ExportColumn("outcome", "Ausgang", _TEXT),
        ExportColumn("confidential", "Vertraulich", _BOOL),
        ExportColumn("position", "Position", _INT),
        ExportColumn("version", "Versionszähler", _INT),
        *_CREATED,
    ),
)

COMMITTEE_DECISIONS_SCHEMA = TableSchema(
    "committee_decisions",
    "Beschlüsse",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("meeting_id", "ID der Sitzung", _ID),
        ExportColumn("meeting_title", "Sitzung", _TEXT),
        ExportColumn("item_id", "ID des Punktes", _ID),
        ExportColumn("item_title", "Punkt", _TEXT),
        ExportColumn("year", "Jahr", _INT),
        ExportColumn("number", "Nummer", _INT),
        ExportColumn("text", "Text", _TEXT),
        ExportColumn("result", "Ergebnis", _TEXT),
        ExportColumn("votes_yes", "Ja-Stimmen", _INT),
        ExportColumn("votes_no", "Nein-Stimmen", _INT),
        ExportColumn("votes_abstain", "Enthaltungen", _INT),
        ExportColumn("majority", "Mehrheit", _TEXT),
        ExportColumn("casting_vote_used", "Stichentscheid", _BOOL),
        ExportColumn("casting_vote_for", "Stichentscheid für", _TEXT),
        ExportColumn("quorate_at_decision", "Beschlussfähig", _BOOL),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("discharge_body", "Entlastetes Organ", _TEXT),
        ExportColumn("bylaw_version_id", "ID der Satzungsfassung", _ID),
        ExportColumn("announced", "Angekündigt", _BOOL),
        ExportColumn("amount", "Betrag", _DECIMAL),
        ExportColumn("condition", "Bedingung", _TEXT),
        ExportColumn("replaced_by_id", "ID des ersetzenden Beschlusses", _ID),
        *_CREATED,
    ),
)

COMMITTEE_DECISION_LINKS_SCHEMA = TableSchema(
    "committee_decision_links",
    "Verknüpfungen der Beschlüsse",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("decision_id", "ID des Beschlusses", _ID),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("ref_id", "ID des Objekts", _ID),
        ExportColumn("label", "Bezeichnung", _TEXT),
        ExportColumn("created_by_id", "Benutzer-ID (Verknüpfung)", _ID),
        ExportColumn("created_by_name", "Verknüpfung", _TEXT),
        *_CREATED,
    ),
)

COMMITTEE_ITEM_LINKS_SCHEMA = TableSchema(
    "committee_item_links",
    "Verknüpfungen der Punkte",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("item_id", "ID des Punktes", _ID),
        ExportColumn("item_title", "Punkt", _TEXT),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("ref_id", "ID des Objekts", _ID),
        ExportColumn("label", "Bezeichnung", _TEXT),
        ExportColumn("status_snapshot", "Übernommener Stand (JSON)", _TEXT),
        ExportColumn("taken_at", "Stand übernommen am", _DATETIME),
        ExportColumn("created_by_id", "Benutzer-ID (Verknüpfung)", _ID),
        ExportColumn("created_by_name", "Verknüpfung", _TEXT),
        *_CREATED,
    ),
)

COMMITTEE_TASKS_SCHEMA = TableSchema(
    "committee_tasks",
    "Aufgaben",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("meeting_id", "ID der Sitzung", _ID),
        ExportColumn("meeting_title", "Sitzung", _TEXT),
        ExportColumn("item_id", "ID des Punktes", _ID),
        ExportColumn("item_title", "Punkt", _TEXT),
        ExportColumn("title", "Titel", _TEXT),
        ExportColumn("note", "Notiz", _TEXT),
        ExportColumn("due_on", "Fällig am", _DATE),
        ExportColumn("status", "Status", _TEXT),
        ExportColumn("completed_at", "Erledigt am", _DATETIME),
        ExportColumn("completed_by_id", "Benutzer-ID (erledigt von)", _ID),
        ExportColumn("completed_by_name", "Erledigt von", _TEXT),
        ExportColumn("handover_kind", "Übergeben an (Art)", _TEXT),
        ExportColumn("handover_id", "Übergeben an (ID)", _ID),
        *_CREATED,
    ),
)

COMMITTEE_TASK_ASSIGNEES_SCHEMA = TableSchema(
    "committee_task_assignees",
    "Zuständige für Aufgaben",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("task_id", "ID der Aufgabe", _ID),
        ExportColumn("task_title", "Aufgabe", _TEXT),
        ExportColumn("membership_id", "ID der Mitgliedschaft (Person)", _ID),
        ExportColumn("name", "Person", _TEXT),
        ExportColumn("seat_id", "ID des Platzes", _ID),
        ExportColumn("seat_name", "Platz", _TEXT),
        ExportColumn("tentative", "Vorläufig", _BOOL),
        *_CREATED,
    ),
)

COMMITTEE_APPOINTMENTS_SCHEMA = TableSchema(
    "committee_appointments",
    "Termine",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("title", "Titel", _TEXT),
        ExportColumn("host", "Einladende", _TEXT),
        ExportColumn("location", "Ort", _TEXT),
        ExportColumn("starts_on", "Beginn am", _DATE),
        ExportColumn("ends_on", "Ende am", _DATE),
        ExportColumn("starts_at", "Beginn", _TEXT),
        ExportColumn("ends_at", "Ende", _TEXT),
        ExportColumn("meeting_point", "Treffpunkt", _TEXT),
        ExportColumn("meeting_at", "Treffen um", _TEXT),
        ExportColumn("origin", "Herkunft", _TEXT),
        ExportColumn("status", "Status", _TEXT),
        ExportColumn("reply_sent", "Antwort gesendet", _BOOL),
        ExportColumn("terms", "Bedingungen", _TEXT),
        ExportColumn("note", "Notiz", _TEXT),
        ExportColumn("link_kind", "Verknüpft mit (Art)", _TEXT),
        ExportColumn("link_id", "Verknüpft mit (ID)", _ID),
        *_CREATED,
    ),
)

COMMITTEE_BIRTHDAYS_SCHEMA = TableSchema(
    "committee_birthdays",
    "Geburtstage",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("day", "Tag", _DATE),
        ExportColumn("age", "Alter", _INT),
        ExportColumn("member_kind", "Art der Mitgliedschaft", _TEXT),
        ExportColumn("gift_amount", "Wert des Geschenks", _DECIMAL),
        ExportColumn("serenade", "Ständchen", _TEXT),
        ExportColumn("visitors", "Besuch", _TEXT),
        ExportColumn("done", "Erledigt", _BOOL),
        *_CREATED,
    ),
)

COMMITTEE_DOCUMENTS_SCHEMA = TableSchema(
    "committee_documents",
    "Dokumente der Sitzungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("meeting_id", "ID der Sitzung", _ID),
        ExportColumn("meeting_title", "Sitzung", _TEXT),
        ExportColumn("item_id", "ID des Punktes", _ID),
        ExportColumn("item_title", "Punkt", _TEXT),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("title", "Titel", _TEXT),
        ExportColumn("url", "Adresse", _TEXT),
        ExportColumn("filename", "Dateiname", _TEXT),
        ExportColumn("content_type", "Dateityp", _TEXT),
        ExportColumn("size_bytes", "Größe (Bytes)", _INT),
        ExportColumn("sha256", "Prüfsumme", _TEXT),
        ExportColumn("confidential", "Vertraulich", _BOOL),
        ExportColumn("file", "Datei (im Archiv)", _TEXT),
        ExportColumn("created_by_id", "Benutzer-ID (Ersteller)", _ID),
        ExportColumn("created_by_name", "Ersteller", _TEXT),
        *_CREATED,
    ),
)

COMMITTEE_SIGNATURES_SCHEMA = TableSchema(
    "committee_signatures",
    "Unterschriften",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("meeting_id", "ID der Sitzung", _ID),
        ExportColumn("meeting_title", "Sitzung", _TEXT),
        ExportColumn("role", "Rolle", _TEXT),
        ExportColumn("role_label", "Bezeichnung der Rolle", _TEXT),
        ExportColumn("membership_id", "ID der Mitgliedschaft (Person)", _ID),
        ExportColumn("name", "Person", _TEXT),
        ExportColumn("signed_by_id", "Benutzer-ID (Unterschrift mit eigenem Konto)", _ID),
        ExportColumn("signed_by_name", "Unterschrift mit eigenem Konto", _TEXT),
        ExportColumn("on_device_of_id", "Benutzer-ID (Konto des Geräts)", _ID),
        ExportColumn("on_device_of_name", "Konto des Geräts", _TEXT),
        ExportColumn("on_device_name", "Am Gerät von", _TEXT),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("drawing", "Zeichnung (SVG-Pfad)", _TEXT),
        ExportColumn("snapshot_sha256", "Prüfsumme des Protokolls", _TEXT),
        ExportColumn("signer_name", "Name beim Unterschreiben", _TEXT),
        ExportColumn("signer_membership_ref", "Mitgliedschaft beim Unterschreiben", _TEXT),
        ExportColumn("signer_account_ref", "Konto beim Unterschreiben", _TEXT),
        ExportColumn("device_account_ref", "Konto des Geräts beim Unterschreiben", _TEXT),
        ExportColumn("fields_sha256", "Prüfsumme der Unterschrift", _TEXT),
        ExportColumn("signed_at", "Unterschrieben am", _DATETIME),
        ExportColumn("revoked_at", "Widerrufen am", _DATETIME),
        ExportColumn("revoked_reason", "Grund des Widerrufs", _TEXT),
        ExportColumn("meeting_version_id", "ID des früheren Protokollstands", _ID),
        *_CREATED,
    ),
)

COMMITTEE_BYLAWS_SCHEMA = TableSchema(
    "committee_bylaws",
    "Satzungen und Ordnungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("title", "Titel", _TEXT),
        ExportColumn("sort", "Sortierung", _INT),
        *_CREATED,
    ),
)

COMMITTEE_BYLAW_VERSIONS_SCHEMA = TableSchema(
    "committee_bylaw_versions",
    "Fassungen der Satzungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("bylaw_id", "ID des Regelwerks", _ID),
        ExportColumn("bylaw_title", "Regelwerk", _TEXT),
        ExportColumn("status", "Status", _TEXT),
        ExportColumn("label", "Bezeichnung", _TEXT),
        ExportColumn("adopted_on", "Beschlossen am", _DATE),
        ExportColumn("adopted_by", "Beschlossen von", _TEXT),
        ExportColumn("in_force_from", "In Kraft ab", _DATE),
        ExportColumn("decision_id", "ID des Beschlusses", _ID),
        ExportColumn("based_on_id", "ID der Vorlage-Fassung", _ID),
        ExportColumn("created_by_id", "Benutzer-ID (Ersteller)", _ID),
        ExportColumn("created_by_name", "Ersteller", _TEXT),
        *_CREATED,
    ),
)

COMMITTEE_BYLAW_SECTIONS_SCHEMA = TableSchema(
    "committee_bylaw_sections",
    "Paragrafen der Satzungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("version_id", "ID der Fassung", _ID),
        ExportColumn("version_label", "Fassung", _TEXT),
        ExportColumn("sort", "Sortierung", _INT),
        ExportColumn("number", "Nummer", _TEXT),
        ExportColumn("heading", "Überschrift", _TEXT),
    ),
)

COMMITTEE_BYLAW_PARAGRAPHS_SCHEMA = TableSchema(
    "committee_bylaw_paragraphs",
    "Absätze der Satzungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("section_id", "ID des Paragrafen", _ID),
        ExportColumn("section_number", "Paragraf", _TEXT),
        ExportColumn("sort", "Sortierung", _INT),
        ExportColumn("number", "Nummer", _TEXT),
        ExportColumn("text", "Text", _TEXT),
    ),
)

COMMITTEE_ELECTIONS_SCHEMA = TableSchema(
    "committee_elections",
    "Wahlen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("meeting_id", "ID der Sitzung", _ID),
        ExportColumn("meeting_title", "Sitzung", _TEXT),
        ExportColumn("office_id", "ID des Amts", _ID),
        ExportColumn("office_name", "Amt", _TEXT),
        ExportColumn("seat_id", "ID des Platzes", _ID),
        ExportColumn("position", "Position", _INT),
        ExportColumn("by_election", "Nachwahl", _BOOL),
        ExportColumn("term_starts_on", "Amtszeit ab", _DATE),
        ExportColumn("accepted", "Wahl angenommen", _BOOL),
        ExportColumn("adopted_seat_id", "ID des übernommenen Platzes", _ID),
        ExportColumn("adopted_at", "Übernommen am", _DATETIME),
        *_CREATED,
    ),
)

COMMITTEE_ELECTION_CANDIDATES_SCHEMA = TableSchema(
    "committee_election_candidates",
    "Kandidaturen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("election_id", "ID der Wahl", _ID),
        ExportColumn("office_name", "Amt", _TEXT),
        ExportColumn("membership_id", "ID der Mitgliedschaft (Person)", _ID),
        ExportColumn("name", "Person", _TEXT),
        ExportColumn("votes", "Stimmen", _INT),
        ExportColumn("elected", "Gewählt", _BOOL),
        ExportColumn("position", "Position", _INT),
        *_CREATED,
    ),
)

TABLE_SCHEMAS: tuple[TableSchema, ...] = (
    COMMITTEE_OFFICES_SCHEMA,
    COMMITTEE_SETTINGS_SCHEMA,
    COMMITTEE_SEATS_SCHEMA,
    COMMITTEE_RUBRICS_SCHEMA,
    COMMITTEE_RUBRIC_RESPONSIBLES_SCHEMA,
    COMMITTEE_TEMPLATES_SCHEMA,
    COMMITTEE_TEMPLATE_SECTIONS_SCHEMA,
    COMMITTEE_MEETINGS_SCHEMA,
    COMMITTEE_MEETING_VERSIONS_SCHEMA,
    COMMITTEE_ATTENDANCES_SCHEMA,
    COMMITTEE_SECTIONS_SCHEMA,
    COMMITTEE_TOPICS_SCHEMA,
    COMMITTEE_TOPIC_RESPONSIBLES_SCHEMA,
    COMMITTEE_REMINDERS_SENT_SCHEMA,
    COMMITTEE_ITEMS_SCHEMA,
    COMMITTEE_DECISIONS_SCHEMA,
    COMMITTEE_DECISION_LINKS_SCHEMA,
    COMMITTEE_ITEM_LINKS_SCHEMA,
    COMMITTEE_TASKS_SCHEMA,
    COMMITTEE_TASK_ASSIGNEES_SCHEMA,
    COMMITTEE_APPOINTMENTS_SCHEMA,
    COMMITTEE_BIRTHDAYS_SCHEMA,
    COMMITTEE_DOCUMENTS_SCHEMA,
    COMMITTEE_SIGNATURES_SCHEMA,
    COMMITTEE_BYLAWS_SCHEMA,
    COMMITTEE_BYLAW_VERSIONS_SCHEMA,
    COMMITTEE_BYLAW_SECTIONS_SCHEMA,
    COMMITTEE_BYLAW_PARAGRAPHS_SCHEMA,
    COMMITTEE_ELECTIONS_SCHEMA,
    COMMITTEE_ELECTION_CANDIDATES_SCHEMA,
    *LETTER_SCHEMAS,
)


def _rules(row: Any) -> dict[str, Any]:
    """Reads the rules of procedure of a template or meeting.

    :param row: ``CommitteeTemplate`` or ``CommitteeMeeting``.
    :return: Values of ``_RULES``.
    """
    return {
        "quorum_mode": enum_text(row.quorum_mode),
        "quorum_numerator": row.quorum_numerator,
        "quorum_denominator": row.quorum_denominator,
        "online_counts": row.online_counts,
        "default_majority": enum_text(row.default_majority),
        "casting_vote": row.casting_vote,
        "chair_from_offices": row.chair_from_offices,
        "signature_lines": ", ".join(row.signature_lines or []),
    }


def _assembly(row: Any) -> dict[str, Any]:
    """Reads the kind and the periods of a template or meeting.

    :param row: ``CommitteeTemplate`` or ``CommitteeMeeting``.
    :return: Values of ``_ASSEMBLY``.
    """
    return {
        "kind": enum_text(row.kind),
        "notice_days": row.notice_days,
        "notice_form": row.notice_form,
        "motion_days": row.motion_days,
        "extraordinary": row.extraordinary,
    }


def _setup_tables(
    rows: dict[Any, list[Any]], group: Group, names: Names, settings: CommitteeSettings | None
) -> list[ExportTable]:
    """Builds offices, settings, seats, rubrics with responsibles, templates and their sections.

    :param rows: Rows of the group by model (``_load``).
    :param group: The group.
    :param names: Name resolver.
    :param settings: The settings row, ``None`` for the defaults.
    :return: The tables in schema order.
    """
    offices = rows[CommitteeOffice]
    office_name = {o.id: o.name for o in offices}
    rubrics = rows[CommitteeRubric]
    templates = rows[CommitteeTemplate]
    sections = rows[CommitteeTemplateSection]
    template_name = {t.id: t.name for t in templates}
    rubric_name = {r.id: r.name for r in rubrics}
    seats = rows[CommitteeSeat]
    return [
        ExportTable.from_schema(
            COMMITTEE_OFFICES_SCHEMA,
            [
                {
                    "id": o.id,
                    "name": o.name,
                    "seats_min": o.seats_min,
                    "seats_max": o.seats_max,
                    "in_committee": o.in_committee,
                    "appointment": enum_text(o.appointment),
                    "term_years": o.term_years,
                    "is_chair": o.is_chair,
                    "position": o.position,
                    "bylaw_ref": o.bylaw_ref,
                    **stamps(o),
                }
                for o in offices
            ],
        ),
        ExportTable.from_schema(
            COMMITTEE_SETTINGS_SCHEMA,
            [
                {
                    "id": group.id,
                    "next_assembly_on": settings.next_assembly_on if settings else None,
                    **{
                        key: getattr(settings, key)
                        if settings
                        else column_default(CommitteeSettings, key)
                        for key in (
                            "hint_many_offices",
                            "hint_chair_staffing",
                            "hint_auditor_in_committee",
                            "sign_without_drawing",
                            "sign_on_device",
                            "reminders_enabled",
                            "reminder_days_before",
                            "reminder_hour",
                            "letter_sender",
                            "letter_footer",
                        )
                    },
                    "updated_at": settings.updated_at if settings else None,
                }
            ],
        ),
        ExportTable.from_schema(
            COMMITTEE_SEATS_SCHEMA,
            [
                {
                    "id": s.id,
                    "office_id": s.office_id,
                    "office_name": office_name.get(s.office_id, ""),
                    "membership_id": s.membership_id,
                    "name": names.person(s.membership_id, s.name),
                    "short_name": s.short_name,
                    "function": s.function,
                    "kind": enum_text(s.kind),
                    "elected_on": s.elected_on,
                    "elected_until": s.elected_until,
                    "active_from": s.active_from,
                    "active_to": s.active_to,
                    "position": s.position,
                    **stamps(s),
                }
                for s in seats
            ],
        ),
        ExportTable.from_schema(
            COMMITTEE_RUBRICS_SCHEMA,
            [
                {
                    "id": r.id,
                    "name": r.name,
                    "position": r.position,
                    "archived": r.archived,
                    **stamps(r),
                }
                for r in rubrics
            ],
        ),
        ExportTable.from_schema(
            COMMITTEE_RUBRIC_RESPONSIBLES_SCHEMA,
            [
                {
                    "id": r.id,
                    "rubric_id": r.rubric_id,
                    "rubric_name": rubric_name.get(r.rubric_id, ""),
                    "membership_id": r.membership_id,
                    "member_name": names.person(r.membership_id, None),
                    "created_at": r.created_at,
                }
                for r in rows[CommitteeRubricResponsible]
            ],
        ),
        ExportTable.from_schema(
            COMMITTEE_TEMPLATES_SCHEMA,
            [
                {
                    "id": t.id,
                    "name": t.name,
                    "title": t.title,
                    "location": t.location,
                    "starts_at": hm_text(t.starts_at),
                    "ends_at": hm_text(t.ends_at),
                    "is_default": t.is_default,
                    **_rules(t),
                    **_assembly(t),
                    **stamps(t),
                }
                for t in templates
            ],
        ),
        ExportTable.from_schema(
            COMMITTEE_TEMPLATE_SECTIONS_SCHEMA,
            [
                {
                    "id": s.id,
                    "template_id": s.template_id,
                    "template_name": template_name.get(s.template_id, ""),
                    "rubric_id": s.rubric_id,
                    "rubric_name": rubric_name.get(s.rubric_id, ""),
                    "position": s.position,
                    "blocks": ", ".join(s.blocks or []),
                    "preset": s.preset,
                    **stamps(s),
                }
                for s in sections
            ],
        ),
    ]


def _meeting_tables(rows: dict[Any, list[Any]], names: Names) -> list[ExportTable]:
    """Builds meetings, their earlier versions, attendance and sections.

    :param rows: Rows of the group by model (``_load``).
    :param names: Name resolver.
    :return: The tables in schema order.
    """
    meetings = rows[CommitteeMeeting]
    title = {m.id: m.title for m in meetings}
    template_name = {t.id: t.name for t in rows[CommitteeTemplate]}
    return [
        ExportTable.from_schema(
            COMMITTEE_MEETINGS_SCHEMA,
            [
                {
                    "id": m.id,
                    "title": m.title,
                    "day": m.day,
                    "starts_at": hm_text(m.starts_at),
                    "ends_at": hm_text(m.ends_at),
                    "location": m.location,
                    "online_url": m.online_url,
                    "status": enum_text(m.status),
                    "chair_membership_id": m.chair_membership_id,
                    "chair_name": names.person(m.chair_membership_id, m.chair_name),
                    "minutes_by_membership_id": m.minutes_by_membership_id,
                    "minutes_by_name": names.person(m.minutes_by_membership_id, m.minutes_by_name),
                    "template_id": m.template_id,
                    "template_name": template_name.get(m.template_id, ""),
                    "previous_meeting_id": m.previous_meeting_id,
                    "previous_meeting_title": title.get(m.previous_meeting_id, ""),
                    "imported": m.imported,
                    "published_on": m.published_on,
                    "voters_present": m.voters_present,
                    "guests": m.guests,
                    **_rules(m),
                    **_assembly(m),
                    "finalised_at": m.finalised_at,
                    "finalised_by_id": m.finalised_by_id,
                    "finalised_by_name": names.user(m.finalised_by_id),
                    "snapshot": json_text(m.snapshot),
                    **stamps(m),
                }
                for m in meetings
            ],
        ),
        ExportTable.from_schema(
            COMMITTEE_MEETING_VERSIONS_SCHEMA,
            [
                {
                    "id": v.id,
                    "meeting_id": v.meeting_id,
                    "meeting_title": title.get(v.meeting_id, ""),
                    "snapshot": json_text(v.snapshot),
                    "snapshot_sha256": v.snapshot_sha256,
                    "finalised_at": v.finalised_at,
                    "finalised_by_id": v.finalised_by_id,
                    "finalised_by_name": names.user(v.finalised_by_id),
                    "reopened_at": v.reopened_at,
                    "reopened_reason": v.reopened_reason,
                    **stamps(v),
                }
                for v in rows[CommitteeMeetingVersion]
            ],
        ),
        ExportTable.from_schema(
            COMMITTEE_ATTENDANCES_SCHEMA,
            [
                {
                    "id": a.id,
                    "meeting_id": a.meeting_id,
                    "meeting_title": title.get(a.meeting_id, ""),
                    "membership_id": a.membership_id,
                    "name": names.person(a.membership_id, a.name),
                    "status": enum_text(a.status),
                    **stamps(a),
                }
                for a in rows[CommitteeAttendance]
            ],
        ),
        ExportTable.from_schema(
            COMMITTEE_SECTIONS_SCHEMA,
            [
                {
                    "id": s.id,
                    "meeting_id": s.meeting_id,
                    "meeting_title": title.get(s.meeting_id, ""),
                    "rubric_id": s.rubric_id,
                    "name": s.name,
                    "position": s.position,
                    "blocks": ", ".join(s.blocks or []),
                    **stamps(s),
                }
                for s in rows[CommitteeSection]
            ],
        ),
    ]


def _agenda_tables(rows: dict[Any, list[Any]], names: Names) -> list[ExportTable]:
    """Builds topics with their responsibles, the sent reminders, agenda items, decisions with their
    links, tasks with their people.

    :param rows: Rows of the group by model (``_load``).
    :param names: Name resolver.
    :return: The tables in schema order.
    """
    title = {m.id: m.title for m in rows[CommitteeMeeting]}
    meeting_day = {m.id: m.day for m in rows[CommitteeMeeting]}
    rubric_name = {r.id: r.name for r in rows[CommitteeRubric]}
    topic_title = {t.id: t.title for t in rows[CommitteeTopic]}
    meeting_of_section = {s.id: s.meeting_id for s in rows[CommitteeSection]}
    section_name = {s.id: s.name for s in rows[CommitteeSection]}
    items = rows[CommitteeItem]
    item_title = {i.id: i.title for i in items}
    tasks = rows[CommitteeTask]
    task_title = {t.id: t.title for t in tasks}
    seats = {s.id: s for s in rows[CommitteeSeat]}

    def seat_name(seat_id: uuid.UUID | None) -> str:
        """Names a seat by its function, else by its person.

        :param seat_id: Seat or ``None``.
        :return: The function or name, empty when unknown.
        """
        seat = seats.get(seat_id)
        return "" if seat is None else seat.function or names.person(seat.membership_id, seat.name)

    return [
        ExportTable.from_schema(
            COMMITTEE_TOPICS_SCHEMA,
            [
                {
                    "id": t.id,
                    "title": t.title,
                    "description": t.description,
                    "rubric_id": t.rubric_id,
                    "rubric_name": rubric_name.get(t.rubric_id, ""),
                    "status": enum_text(t.status),
                    "requested_by_membership_id": t.requested_by_membership_id,
                    "requested_by_name": names.person(
                        t.requested_by_membership_id, t.requested_by_name
                    ),
                    "wanted_for": t.wanted_for,
                    "confidential": t.confidential,
                    "is_motion": t.is_motion,
                    "received_on": t.received_on,
                    "motion_by": t.motion_by,
                    **stamps(t),
                }
                for t in rows[CommitteeTopic]
            ],
        ),
        ExportTable.from_schema(
            COMMITTEE_TOPIC_RESPONSIBLES_SCHEMA,
            [
                {
                    "id": r.id,
                    "topic_id": r.topic_id,
                    "topic_title": topic_title.get(r.topic_id, ""),
                    "membership_id": r.membership_id,
                    "member_name": names.person(r.membership_id, None),
                    "created_at": r.created_at,
                }
                for r in rows[CommitteeTopicResponsible]
            ],
        ),
        ExportTable.from_schema(
            COMMITTEE_REMINDERS_SENT_SCHEMA,
            [
                {
                    "id": r.id,
                    "meeting_id": r.meeting_id,
                    "meeting_title": title.get(r.meeting_id, ""),
                    "meeting_day": meeting_day.get(r.meeting_id),
                    "membership_id": r.membership_id,
                    "member_name": names.person(r.membership_id, None),
                    "sent_at": r.sent_at,
                    "attempts": r.attempts,
                    "last_attempt_at": r.last_attempt_at,
                }
                for r in rows[CommitteeReminderSent]
            ],
        ),
        ExportTable.from_schema(
            COMMITTEE_ITEMS_SCHEMA,
            [
                {
                    "id": i.id,
                    "meeting_id": meeting_of_section.get(i.section_id),
                    "meeting_title": title.get(meeting_of_section.get(i.section_id), ""),
                    "section_id": i.section_id,
                    "section_name": section_name.get(i.section_id, ""),
                    "topic_id": i.topic_id,
                    "topic_title": topic_title.get(i.topic_id, ""),
                    "title": i.title,
                    "preparation": i.preparation,
                    "result": i.result,
                    "outcome": enum_text(i.outcome),
                    "confidential": i.confidential,
                    "position": i.position,
                    "version": i.version,
                    **stamps(i),
                }
                for i in items
            ],
        ),
        ExportTable.from_schema(
            COMMITTEE_DECISIONS_SCHEMA,
            [
                {
                    "id": d.id,
                    "meeting_id": d.meeting_id,
                    "meeting_title": title.get(d.meeting_id, ""),
                    "item_id": d.item_id,
                    "item_title": item_title.get(d.item_id, ""),
                    "year": d.year,
                    "number": d.number,
                    "text": d.text,
                    "result": enum_text(d.result),
                    "votes_yes": d.votes_yes,
                    "votes_no": d.votes_no,
                    "votes_abstain": d.votes_abstain,
                    "majority": enum_text(d.majority),
                    "casting_vote_used": d.casting_vote_used,
                    "casting_vote_for": enum_text(d.casting_vote_for),
                    "quorate_at_decision": d.quorate_at_decision,
                    "kind": enum_text(d.kind),
                    "discharge_body": d.discharge_body,
                    "bylaw_version_id": d.bylaw_version_id,
                    "announced": d.announced,
                    "amount": d.amount,
                    "condition": d.condition,
                    "replaced_by_id": d.replaced_by_id,
                    **stamps(d),
                }
                for d in rows[CommitteeDecision]
            ],
        ),
        ExportTable.from_schema(
            COMMITTEE_DECISION_LINKS_SCHEMA,
            [
                {
                    "id": link.id,
                    "decision_id": link.decision_id,
                    "kind": link.kind,
                    "ref_id": link.ref_id,
                    "label": link.label,
                    "created_by_id": link.created_by_id,
                    "created_by_name": names.user(link.created_by_id),
                    **stamps(link),
                }
                for link in rows[CommitteeDecisionLink]
            ],
        ),
        ExportTable.from_schema(
            COMMITTEE_ITEM_LINKS_SCHEMA,
            [
                {
                    "id": link.id,
                    "item_id": link.item_id,
                    "item_title": item_title.get(link.item_id, ""),
                    "kind": link.kind,
                    "ref_id": link.ref_id,
                    "label": link.label,
                    "status_snapshot": json_text(link.status_snapshot),
                    "taken_at": link.taken_at,
                    "created_by_id": link.created_by_id,
                    "created_by_name": names.user(link.created_by_id),
                    **stamps(link),
                }
                for link in rows[CommitteeItemLink]
            ],
        ),
        ExportTable.from_schema(
            COMMITTEE_TASKS_SCHEMA,
            [
                {
                    "id": t.id,
                    "meeting_id": t.meeting_id,
                    "meeting_title": title.get(t.meeting_id, ""),
                    "item_id": t.item_id,
                    "item_title": item_title.get(t.item_id, ""),
                    "title": t.title,
                    "note": t.note,
                    "due_on": t.due_on,
                    "status": enum_text(t.status),
                    "completed_at": t.completed_at,
                    "completed_by_id": t.completed_by_id,
                    "completed_by_name": names.user(t.completed_by_id),
                    "handover_kind": t.handover_kind,
                    "handover_id": t.handover_id,
                    **stamps(t),
                }
                for t in tasks
            ],
        ),
        ExportTable.from_schema(
            COMMITTEE_TASK_ASSIGNEES_SCHEMA,
            [
                {
                    "id": a.id,
                    "task_id": a.task_id,
                    "task_title": task_title.get(a.task_id, ""),
                    "membership_id": a.membership_id,
                    "name": names.person(a.membership_id, a.name),
                    "seat_id": a.seat_id,
                    "seat_name": seat_name(a.seat_id),
                    "tentative": a.tentative,
                    **stamps(a),
                }
                for a in rows[CommitteeTaskAssignee]
            ],
        ),
    ]


def _calendar_tables(rows: dict[Any, list[Any]]) -> list[ExportTable]:
    """Builds appointments and birthdays.

    :param rows: Rows of the group by model (``_load``).
    :return: The tables in schema order.
    """
    return [
        ExportTable.from_schema(
            COMMITTEE_APPOINTMENTS_SCHEMA,
            [
                {
                    "id": a.id,
                    "title": a.title,
                    "host": a.host,
                    "location": a.location,
                    "starts_on": a.starts_on,
                    "ends_on": a.ends_on,
                    "starts_at": hm_text(a.starts_at),
                    "ends_at": hm_text(a.ends_at),
                    "meeting_point": a.meeting_point,
                    "meeting_at": hm_text(a.meeting_at),
                    "origin": enum_text(a.origin),
                    "status": enum_text(a.status),
                    "reply_sent": a.reply_sent,
                    "terms": a.terms,
                    "note": a.note,
                    "link_kind": a.link_kind,
                    "link_id": a.link_id,
                    **stamps(a),
                }
                for a in rows[CommitteeAppointment]
            ],
        ),
        ExportTable.from_schema(
            COMMITTEE_BIRTHDAYS_SCHEMA,
            [
                {
                    "id": b.id,
                    "name": b.name,
                    "day": b.day,
                    "age": b.age,
                    "member_kind": b.member_kind,
                    "gift_amount": b.gift_amount,
                    "serenade": enum_text(b.serenade),
                    "visitors": b.visitors,
                    "done": b.done,
                    **stamps(b),
                }
                for b in rows[CommitteeBirthday]
            ],
        ),
    ]


def _document_and_signature_tables(
    rows: dict[Any, list[Any]], names: Names, files: list[ExportFile]
) -> list[ExportTable]:
    """Builds documents (their files go to ``files``) and signatures.

    :param rows: Rows of the group by model (``_load``).
    :param names: Name resolver.
    :param files: Receives the stored file of every document that is not a link; the cell holds
        the relative path, ``resolve_file_paths`` turns it into the path in the archive.
    :return: The tables in schema order.
    """
    # Imported here: the module package imports this file when it builds its spec
    from tutti.modules.ausschuss.documents import file_key

    title = {m.id: m.title for m in rows[CommitteeMeeting]}
    item_title = {i.id: i.title for i in rows[CommitteeItem]}
    document_rows = []
    for d in rows[CommitteeDocument]:
        path = ""
        if not d.url and d.stored_name:
            path = stored_file_path("ausschuss", "documents", d.id, d.filename)
            files.append(ExportFile(file_key(d), path, "committee_documents", "file"))
        document_rows.append(
            {
                "id": d.id,
                "meeting_id": d.meeting_id,
                "meeting_title": title.get(d.meeting_id, ""),
                "item_id": d.item_id,
                "item_title": item_title.get(d.item_id, ""),
                "kind": enum_text(d.kind),
                "title": d.title,
                "url": d.url,
                "filename": d.filename,
                "content_type": d.content_type,
                "size_bytes": d.size_bytes,
                "sha256": d.sha256,
                "confidential": d.confidential,
                "file": path,
                "created_by_id": d.created_by_id,
                "created_by_name": names.user(d.created_by_id),
                **stamps(d),
            }
        )
    return [
        ExportTable.from_schema(COMMITTEE_DOCUMENTS_SCHEMA, document_rows),
        ExportTable.from_schema(
            COMMITTEE_SIGNATURES_SCHEMA,
            [
                {
                    "id": s.id,
                    "meeting_id": s.meeting_id,
                    "meeting_title": title.get(s.meeting_id, ""),
                    "role": enum_text(s.role),
                    "role_label": s.role_label,
                    "membership_id": s.membership_id,
                    "name": names.person(s.membership_id, s.name),
                    "signed_by_id": s.signed_by_id,
                    "signed_by_name": names.user(s.signed_by_id),
                    "on_device_of_id": s.on_device_of_id,
                    "on_device_of_name": names.user(s.on_device_of_id),
                    "on_device_name": s.on_device_name,
                    "kind": enum_text(s.kind),
                    "drawing": s.drawing,
                    "snapshot_sha256": s.snapshot_sha256,
                    "signer_name": s.signer_name,
                    "signer_membership_ref": s.signer_membership_ref,
                    "signer_account_ref": s.signer_account_ref,
                    "device_account_ref": s.device_account_ref,
                    "fields_sha256": s.fields_sha256,
                    "signed_at": s.signed_at,
                    "revoked_at": s.revoked_at,
                    "revoked_reason": s.revoked_reason,
                    "meeting_version_id": s.meeting_version_id,
                    **stamps(s),
                }
                for s in rows[CommitteeSignature]
            ],
        ),
    ]


def _bylaw_tables(rows: dict[Any, list[Any]], names: Names) -> list[ExportTable]:
    """Builds the regulations with their versions, sections and paragraphs.

    :param rows: Rows of the group by model (``_load``).
    :param names: Name resolver.
    :return: The tables in schema order.
    """
    bylaws = rows[CommitteeBylaw]
    bylaw_title = {b.id: b.title for b in bylaws}
    versions = rows[CommitteeBylawVersion]
    version_label = {v.id: v.label or "" for v in versions}
    sections = rows[CommitteeBylawSection]
    section_number = {s.id: s.number for s in sections}
    return [
        ExportTable.from_schema(
            COMMITTEE_BYLAWS_SCHEMA,
            [
                {
                    "id": b.id,
                    "kind": enum_text(b.kind),
                    "title": b.title,
                    "sort": b.sort,
                    **stamps(b),
                }
                for b in bylaws
            ],
        ),
        ExportTable.from_schema(
            COMMITTEE_BYLAW_VERSIONS_SCHEMA,
            [
                {
                    "id": v.id,
                    "bylaw_id": v.bylaw_id,
                    "bylaw_title": bylaw_title.get(v.bylaw_id, ""),
                    "status": enum_text(v.status),
                    "label": v.label,
                    "adopted_on": v.adopted_on,
                    "adopted_by": v.adopted_by,
                    "in_force_from": v.in_force_from,
                    "decision_id": v.decision_id,
                    "based_on_id": v.based_on_id,
                    "created_by_id": v.created_by_id,
                    "created_by_name": names.user(v.created_by_id),
                    **stamps(v),
                }
                for v in versions
            ],
        ),
        ExportTable.from_schema(
            COMMITTEE_BYLAW_SECTIONS_SCHEMA,
            [
                {
                    "id": s.id,
                    "version_id": s.version_id,
                    "version_label": version_label.get(s.version_id, ""),
                    "sort": s.sort,
                    "number": s.number,
                    "heading": s.heading,
                }
                for s in sections
            ],
        ),
        ExportTable.from_schema(
            COMMITTEE_BYLAW_PARAGRAPHS_SCHEMA,
            [
                {
                    "id": p.id,
                    "section_id": p.section_id,
                    "section_number": section_number.get(p.section_id, ""),
                    "sort": p.sort,
                    "number": p.number,
                    "text": p.text,
                }
                for p in rows[CommitteeBylawParagraph]
            ],
        ),
    ]


def _election_tables(rows: dict[Any, list[Any]], names: Names) -> list[ExportTable]:
    """Builds the elections and their candidates.

    :param rows: Rows of the group by model (``_load``).
    :param names: Name resolver.
    :return: The tables in schema order.
    """
    title = {m.id: m.title for m in rows[CommitteeMeeting]}
    elections = rows[CommitteeElection]
    office_of = {e.id: e.office_name for e in elections}
    return [
        ExportTable.from_schema(
            COMMITTEE_ELECTIONS_SCHEMA,
            [
                {
                    "id": e.id,
                    "meeting_id": e.meeting_id,
                    "meeting_title": title.get(e.meeting_id, ""),
                    "office_id": e.office_id,
                    "office_name": e.office_name,
                    "seat_id": e.seat_id,
                    "position": e.position,
                    "by_election": e.by_election,
                    "term_starts_on": e.term_starts_on,
                    "accepted": e.accepted,
                    "adopted_seat_id": e.adopted_seat_id,
                    "adopted_at": e.adopted_at,
                    **stamps(e),
                }
                for e in elections
            ],
        ),
        ExportTable.from_schema(
            COMMITTEE_ELECTION_CANDIDATES_SCHEMA,
            [
                {
                    "id": c.id,
                    "election_id": c.election_id,
                    "office_name": office_of.get(c.election_id, ""),
                    "membership_id": c.membership_id,
                    "name": names.person(c.membership_id, c.name),
                    "votes": c.votes,
                    "elected": c.elected,
                    "position": c.position,
                    **stamps(c),
                }
                for c in rows[CommitteeElectionCandidate]
            ],
        ),
    ]


# Every model of the module with the columns its rows are sorted by (``id`` always comes last);
# one query each reads the rows of the group
_ORDER: tuple[tuple[Any, tuple[str, ...]], ...] = (
    (CommitteeOffice, ("position",)),
    (CommitteeRubric, ("position",)),
    (CommitteeRubricResponsible, ("created_at",)),
    (CommitteeTemplate, ("name",)),
    (CommitteeTemplateSection, ("template_id", "position")),
    (CommitteeSeat, ("position",)),
    (CommitteeMeeting, ("day", "created_at")),
    (CommitteeMeetingVersion, ("reopened_at",)),
    (CommitteeAttendance, ("created_at",)),
    (CommitteeSection, ("meeting_id", "position")),
    (CommitteeTopic, ("created_at",)),
    (CommitteeTopicResponsible, ("created_at",)),
    (CommitteeReminderSent, ("last_attempt_at",)),
    (CommitteeItem, ("section_id", "position")),
    (CommitteeDecision, ("year", "number")),
    (CommitteeDecisionLink, ("created_at",)),
    (CommitteeItemLink, ("created_at",)),
    (CommitteeTask, ("created_at",)),
    (CommitteeTaskAssignee, ("created_at",)),
    (CommitteeAppointment, ("starts_on",)),
    (CommitteeBirthday, ("day",)),
    (CommitteeDocument, ("created_at",)),
    (CommitteeSignature, ("signed_at",)),
    (CommitteeBylaw, ("sort",)),
    (CommitteeBylawVersion, ("created_at",)),
    (CommitteeBylawSection, ("version_id", "sort")),
    (CommitteeBylawParagraph, ("section_id", "sort")),
    (CommitteeElection, ("meeting_id", "position")),
    (CommitteeElectionCandidate, ("election_id", "position")),
    *LETTER_ORDER,
)
# Columns that name a user, to resolve their names with one query
_USER_COLUMNS = (
    "finalised_by_id",
    "completed_by_id",
    "created_by_id",
    "signed_by_id",
    "on_device_of_id",
)


def committee_tables(db: Session, group: Group) -> ModuleTables:
    """Describes everything the committee stores about a group as tables.

    One query per table, one for the memberships and one for the users the rows name, whatever the
    amount of data; every query filters by the group.

    :param db: Database session.
    :param group: The group to export.
    :return: The tables of ``TABLE_SCHEMAS`` and the files of the documents and sent letters.
    """
    rows = {
        model: group_rows(db, model, group, *(getattr(model, name) for name in (*order, "id")))
        for model, order in _ORDER
    }
    user_ids = {
        getattr(row, column)
        for group_rows in rows.values()
        for row in group_rows
        for column in _USER_COLUMNS
        if getattr(row, column, None) is not None
    }
    names = Names(db, group, user_ids)
    files: list[ExportFile] = []
    tables = [
        *_setup_tables(rows, group, names, db.get(CommitteeSettings, group.id)),
        *_meeting_tables(rows, names),
        *_agenda_tables(rows, names),
        *_calendar_tables(rows),
        *_document_and_signature_tables(rows, names, files),
        *_bylaw_tables(rows, names),
        *_election_tables(rows, names),
        *letter_tables(rows, names, files),
    ]
    order = {schema.name: index for index, schema in enumerate(TABLE_SCHEMAS)}
    tables.sort(key=lambda table: order[table.name])
    return ModuleTables(tables, files, confidential_object_ids(db, group.id))
