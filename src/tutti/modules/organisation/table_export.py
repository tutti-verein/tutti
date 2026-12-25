# SPDX-License-Identifier: AGPL-3.0-or-later
"""The module Organisation in the table export: everything the planning stores as tables (#728).

Tables of the projects with their packages, tasks, milestones, dependencies, checklists, notes,
documents and contacts; the templates with their parts; the card index of helpers with requests;
the shift plan (days, areas, shifts, assignments, duties), the info sheets, the lists to bring
with their slip templates; reservations and links to other modules; the feedback entries; the cash
registers with their counts and expenses (#698) and the drinks with their deliveries (#1005); the
settings of the module.
Each schema is a constant, ``organisation_tables`` fills them with rows;
``docs/export.md`` documents every column (``tests/test_export_docs.py``).

Rules: every row has its ``id``; a reference is ``<x>_id`` plus the readable name beside it; a
person is a ``membership_id`` plus a name (the display name of the membership or the name typed
in). Everything is read with one query per table and group, so the number of queries does not
grow with the data; a link to an object of another module is named through that module's
``describe``, one call per kind. Times of day are text ``HH:MM`` (there is no time column kind),
points in time are aware UTC values the writers turn into local time. Feedback entries and the
card index are exported as they are: the account export is for the owner. The export of one
module leaves out what the reader may not see (``ModuleSpec.export_rights`` with the ``requires`` of
the tables and columns here, ``export_restrict.restrict_organisation`` for rows and files).

Left out on purpose: the deletion records of the offline sync (``PlanningSyncDeletion``, only
bookkeeping for the app) and the preview images of documents (made from the original again).
The module has no secrets and stores no identity provider data; the calendar feeds with their
tokens belong to the core and are not part of it.
"""

import uuid
from collections import defaultdict
from decimal import Decimal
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
    AccountingLedgerAccount,
    AccountingMoneyAccount,
    CashCountKind,
    Group,
    PlanningAttachment,
    PlanningBringCategory,
    PlanningBringPledge,
    PlanningBringSlipTemplate,
    PlanningCashConfirmation,
    PlanningCashCount,
    PlanningCashExpense,
    PlanningCashLine,
    PlanningCashPerson,
    PlanningCashRegister,
    PlanningChecklist,
    PlanningChecklistItem,
    PlanningContact,
    PlanningContactLink,
    PlanningDependency,
    PlanningDrinkArticle,
    PlanningDrinkDelivery,
    PlanningDrinkDeliveryItem,
    PlanningFeedback,
    PlanningInfoSheet,
    PlanningInfoSheetPrint,
    PlanningMilestone,
    PlanningNote,
    PlanningPackage,
    PlanningPerson,
    PlanningProject,
    PlanningReference,
    PlanningRequest,
    PlanningReservation,
    PlanningSettings,
    PlanningShift,
    PlanningShiftArea,
    PlanningShiftAssignment,
    PlanningShiftDay,
    PlanningShiftRole,
    PlanningTask,
    PlanningTemplate,
    PlanningTemplateChecklist,
    PlanningTemplateChecklistItem,
    PlanningTemplateDependency,
    PlanningTemplateMilestone,
    PlanningTemplatePackage,
    PlanningTemplateTask,
)
from tutti.modules.organisation.access import CASH, FEEDBACK, HELPERS, SHIFTS
from tutti.modules.organisation.cash_figures import ZERO, CashResult
from tutti.modules.organisation.drink_figures import DrinkFigures

_TEXT, _INT, _BOOL, _DATE, _DATETIME, _ID, _DECIMAL = (
    ColumnKind.TEXT,
    ColumnKind.INT,
    ColumnKind.BOOL,
    ColumnKind.DATE,
    ColumnKind.DATETIME,
    ColumnKind.ID,
    ColumnKind.DECIMAL,
)


ORG_PROJECTS_SCHEMA = TableSchema(
    "org_projects",
    "Projekte",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("description", "Beschreibung", _TEXT),
        ExportColumn("location", "Ort", _TEXT),
        ExportColumn("starts_on", "Beginn der Planung", _DATE),
        ExportColumn("ends_on", "Ende der Planung", _DATE),
        ExportColumn("event_starts_on", "Beginn der Veranstaltung", _DATE),
        ExportColumn("event_ends_on", "Ende der Veranstaltung", _DATE),
        ExportColumn("status", "Status", _TEXT),
        ExportColumn("closed_on", "Abgeschlossen am", _DATE),
        ExportColumn("lead_membership_id", "Mitgliedschaft der Leitung", _ID),
        ExportColumn("lead_name", "Leitung", _TEXT),
        ExportColumn("lead_role", "Funktion der Leitung", _TEXT),
        ExportColumn("origin_project_id", "Vorgängerprojekt-ID", _ID),
        ExportColumn("origin_project_name", "Vorgängerprojekt", _TEXT),
        ExportColumn("origin_template_id", "Vorlage-ID", _ID),
        ExportColumn("origin_template_name", "Vorlage", _TEXT),
        ExportColumn("review", "Rückblick", _TEXT),
        ExportColumn("review_updated_at", "Rückblick geändert am", _DATETIME),
        ExportColumn("review_updated_by_id", "Rückblick geändert von-ID", _ID),
        ExportColumn("review_updated_by_name", "Rückblick geändert von", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

ORG_PACKAGES_SCHEMA = TableSchema(
    "org_packages",
    "Arbeitspakete",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("description", "Beschreibung", _TEXT),
        ExportColumn("position", "Position", _INT),
        ExportColumn("assignee_membership_id", "Mitgliedschaft der zuständigen Person", _ID),
        ExportColumn("assignee_name", "Zuständig", _TEXT),
        ExportColumn("assignee_role", "Funktion der zuständigen Person", _TEXT),
        ExportColumn("starts_on", "Beginn", _DATE),
        ExportColumn("ends_on", "Ende", _DATE),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

ORG_TASKS_SCHEMA = TableSchema(
    "org_tasks",
    "Aufgaben",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("package_id", "Arbeitspaket-ID", _ID),
        ExportColumn("package_name", "Arbeitspaket", _TEXT),
        ExportColumn("title", "Titel", _TEXT),
        ExportColumn("description", "Beschreibung", _TEXT),
        ExportColumn("position", "Position", _INT),
        ExportColumn("assignee_membership_id", "Mitgliedschaft der zuständigen Person", _ID),
        ExportColumn("assignee_name", "Zuständig", _TEXT),
        ExportColumn("assignee_role", "Funktion der zuständigen Person", _TEXT),
        ExportColumn("starts_on", "Beginn", _DATE),
        ExportColumn("start_time", "Beginn (Uhrzeit)", _TEXT),
        ExportColumn("due_on", "Fällig am", _DATE),
        ExportColumn("due_time", "Fällig um", _TEXT),
        ExportColumn("status", "Status", _TEXT),
        ExportColumn("priority", "Priorität", _TEXT),
        ExportColumn("completed_at", "Erledigt am", _DATETIME),
        ExportColumn("completed_by_id", "Erledigt von-ID", _ID),
        ExportColumn("completed_by_name", "Erledigt von", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

ORG_MILESTONES_SCHEMA = TableSchema(
    "org_milestones",
    "Meilensteine",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("package_id", "Arbeitspaket-ID", _ID),
        ExportColumn("package_name", "Arbeitspaket", _TEXT),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("due_on", "Fällig am", _DATE),
        ExportColumn("due_time", "Fällig um", _TEXT),
        ExportColumn("reached_on", "Erreicht am", _DATE),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

ORG_DEPENDENCIES_SCHEMA = TableSchema(
    "org_dependencies",
    "Abhängigkeiten",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("task_id", "Aufgabe-ID", _ID),
        ExportColumn("task_title", "Aufgabe", _TEXT),
        ExportColumn("milestone_id", "Meilenstein-ID", _ID),
        ExportColumn("milestone_name", "Meilenstein", _TEXT),
        ExportColumn("predecessor_task_id", "Vorgänger-Aufgabe-ID", _ID),
        ExportColumn("predecessor_task_title", "Vorgänger-Aufgabe", _TEXT),
        ExportColumn("predecessor_milestone_id", "Vorgänger-Meilenstein-ID", _ID),
        ExportColumn("predecessor_milestone_name", "Vorgänger-Meilenstein", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
    ),
)

ORG_CHECKLISTS_SCHEMA = TableSchema(
    "org_checklists",
    "Checklisten",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("package_id", "Arbeitspaket-ID", _ID),
        ExportColumn("package_name", "Arbeitspaket", _TEXT),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("position", "Position", _INT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

ORG_CHECKLIST_ITEMS_SCHEMA = TableSchema(
    "org_checklist_items",
    "Punkte der Checklisten",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("checklist_id", "Checkliste-ID", _ID),
        ExportColumn("checklist_name", "Checkliste", _TEXT),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("title", "Titel", _TEXT),
        ExportColumn("position", "Position", _INT),
        ExportColumn("assignee_membership_id", "Mitgliedschaft der zuständigen Person", _ID),
        ExportColumn("assignee_name", "Zuständig", _TEXT),
        ExportColumn("assignee_role", "Funktion der zuständigen Person", _TEXT),
        ExportColumn("at_time", "Uhrzeit", _TEXT),
        ExportColumn("checked_at", "Abgehakt am", _DATETIME),
        ExportColumn("checked_by_id", "Abgehakt von-ID", _ID),
        ExportColumn("checked_by_name", "Abgehakt von", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

ORG_NOTES_SCHEMA = TableSchema(
    "org_notes",
    "Notizen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("package_id", "Arbeitspaket-ID", _ID),
        ExportColumn("package_name", "Arbeitspaket", _TEXT),
        ExportColumn("title", "Titel", _TEXT),
        ExportColumn("body", "Text", _TEXT),
        ExportColumn("noted_on", "Notiert am", _DATE),
        ExportColumn("author_id", "Verfasser-ID", _ID),
        ExportColumn("author_name", "Verfasser", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

ORG_ATTACHMENTS_SCHEMA = TableSchema(
    "org_attachments",
    "Dokumente und Fotos",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("task_id", "Aufgabe-ID", _ID),
        ExportColumn("task_title", "Aufgabe", _TEXT),
        ExportColumn("feedback_id", "Rückmeldung-ID", _ID),
        ExportColumn("cash_register_id", "Kasse-ID", _ID),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("title", "Titel", _TEXT),
        ExportColumn("filename", "Dateiname", _TEXT),
        ExportColumn("content_type", "Dateityp", _TEXT),
        ExportColumn("size_bytes", "Größe in Byte", _INT),
        ExportColumn("sha256", "Prüfsumme", _TEXT),
        ExportColumn("file", "Datei (im Archiv)", _TEXT),
        ExportColumn("created_by_id", "Hochgeladen von-ID", _ID),
        ExportColumn("created_by_name", "Hochgeladen von", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

ORG_CONTACTS_SCHEMA = TableSchema(
    "org_contacts",
    "Kontakte",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("company", "Firma", _TEXT),
        # The pages show phone, email and note of a contact only with organisation.helfer
        ExportColumn("phone", "Telefon", _TEXT, HELPERS),
        ExportColumn("email", "E-Mail", _TEXT, HELPERS),
        ExportColumn("note", "Notiz", _TEXT, HELPERS),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

ORG_CONTACT_LINKS_SCHEMA = TableSchema(
    "org_contact_links",
    "Kontakte der Projekte",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("contact_id", "Kontakt-ID", _ID),
        ExportColumn("contact_name", "Kontakt", _TEXT),
        ExportColumn("role", "Rolle", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

ORG_TEMPLATES_SCHEMA = TableSchema(
    "org_templates",
    "Vorlagen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("description", "Beschreibung", _TEXT),
        ExportColumn("location", "Ort", _TEXT),
        ExportColumn("event_days", "Tage der Veranstaltung", _INT),
        ExportColumn("starts_offset", "Beginn (Tage)", _INT),
        ExportColumn("ends_offset", "Ende (Tage)", _INT),
        ExportColumn("lead_role", "Funktion der Leitung", _TEXT),
        ExportColumn("source_project_id", "Quellprojekt-ID", _ID),
        ExportColumn("source_project_name", "Quellprojekt", _TEXT),
        ExportColumn("extras", "Weiteres (JSON)", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

ORG_TEMPLATE_PACKAGES_SCHEMA = TableSchema(
    "org_template_packages",
    "Arbeitspakete der Vorlagen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("template_id", "Vorlage-ID", _ID),
        ExportColumn("template_name", "Vorlage", _TEXT),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("description", "Beschreibung", _TEXT),
        ExportColumn("position", "Position", _INT),
        ExportColumn("assignee_role", "Funktion", _TEXT),
        ExportColumn("starts_offset", "Beginn (Tage)", _INT),
        ExportColumn("ends_offset", "Ende (Tage)", _INT),
    ),
)

ORG_TEMPLATE_TASKS_SCHEMA = TableSchema(
    "org_template_tasks",
    "Aufgaben der Vorlagen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("template_id", "Vorlage-ID", _ID),
        ExportColumn("template_name", "Vorlage", _TEXT),
        ExportColumn("package_id", "Arbeitspaket-ID", _ID),
        ExportColumn("package_name", "Arbeitspaket", _TEXT),
        ExportColumn("title", "Titel", _TEXT),
        ExportColumn("description", "Beschreibung", _TEXT),
        ExportColumn("position", "Position", _INT),
        ExportColumn("assignee_role", "Funktion", _TEXT),
        ExportColumn("starts_offset", "Beginn (Tage)", _INT),
        ExportColumn("start_time", "Beginn (Uhrzeit)", _TEXT),
        ExportColumn("ends_offset", "Frist (Tage)", _INT),
        ExportColumn("due_time", "Fällig um", _TEXT),
        ExportColumn("priority", "Priorität", _TEXT),
        ExportColumn("origin", "Herkunft", _TEXT),
    ),
)

ORG_TEMPLATE_MILESTONES_SCHEMA = TableSchema(
    "org_template_milestones",
    "Meilensteine der Vorlagen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("template_id", "Vorlage-ID", _ID),
        ExportColumn("template_name", "Vorlage", _TEXT),
        ExportColumn("package_id", "Arbeitspaket-ID", _ID),
        ExportColumn("package_name", "Arbeitspaket", _TEXT),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("due_offset", "Fällig (Tage)", _INT),
        ExportColumn("due_time", "Fällig um", _TEXT),
    ),
)

ORG_TEMPLATE_DEPENDENCIES_SCHEMA = TableSchema(
    "org_template_dependencies",
    "Abhängigkeiten der Vorlagen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("template_id", "Vorlage-ID", _ID),
        ExportColumn("template_name", "Vorlage", _TEXT),
        ExportColumn("task_id", "Aufgabe-ID", _ID),
        ExportColumn("task_title", "Aufgabe", _TEXT),
        ExportColumn("milestone_id", "Meilenstein-ID", _ID),
        ExportColumn("milestone_name", "Meilenstein", _TEXT),
        ExportColumn("predecessor_task_id", "Vorgänger-Aufgabe-ID", _ID),
        ExportColumn("predecessor_task_title", "Vorgänger-Aufgabe", _TEXT),
        ExportColumn("predecessor_milestone_id", "Vorgänger-Meilenstein-ID", _ID),
        ExportColumn("predecessor_milestone_name", "Vorgänger-Meilenstein", _TEXT),
    ),
)

ORG_TEMPLATE_CHECKLISTS_SCHEMA = TableSchema(
    "org_template_checklists",
    "Checklisten der Vorlagen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("template_id", "Vorlage-ID", _ID),
        ExportColumn("template_name", "Vorlage", _TEXT),
        ExportColumn("package_id", "Arbeitspaket-ID", _ID),
        ExportColumn("package_name", "Arbeitspaket", _TEXT),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("position", "Position", _INT),
    ),
)

ORG_TEMPLATE_CHECKLIST_ITEMS_SCHEMA = TableSchema(
    "org_template_checklist_items",
    "Punkte der Vorlagen-Checklisten",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("checklist_id", "Checkliste-ID", _ID),
        ExportColumn("checklist_name", "Checkliste", _TEXT),
        ExportColumn("template_id", "Vorlage-ID", _ID),
        ExportColumn("template_name", "Vorlage", _TEXT),
        ExportColumn("title", "Titel", _TEXT),
        ExportColumn("position", "Position", _INT),
        ExportColumn("assignee_role", "Funktion", _TEXT),
        ExportColumn("at_time", "Uhrzeit", _TEXT),
        ExportColumn("origin", "Herkunft", _TEXT),
    ),
)

ORG_PEOPLE_SCHEMA = TableSchema(
    "org_people",
    "Helferkartei",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("first_name", "Vorname", _TEXT),
        ExportColumn("last_name", "Nachname", _TEXT),
        ExportColumn("phone", "Telefon", _TEXT),
        ExportColumn("email", "E-Mail", _TEXT),
        ExportColumn("circle", "Kreis", _TEXT),
        ExportColumn("affiliation", "Zugehörigkeit", _TEXT),
        ExportColumn("note", "Notiz", _TEXT),
        ExportColumn("membership_id", "Mitgliedschaft-ID", _ID),
        ExportColumn("membership_name", "Mitgliedschaft", _TEXT),
        ExportColumn("register_person_id", "Mitgliederkartei-ID", _ID),
        ExportColumn("former_register_person_id", "Mitgliederkartei-ID (früheres Mitglied)", _ID),
        ExportColumn("archived", "Archiviert", _BOOL),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
    requires=HELPERS,
)

ORG_REQUESTS_SCHEMA = TableSchema(
    "org_requests",
    "Anfragen an Helfer",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("person_id", "Person-ID", _ID),
        ExportColumn("person_name", "Person", _TEXT),
        ExportColumn("status", "Status", _TEXT),
        ExportColumn("requested_by_membership_id", "Angefragt von (Mitgliedschaft)-ID", _ID),
        ExportColumn("requested_by_name", "Angefragt von", _TEXT),
        ExportColumn("requested_on", "Angefragt am", _DATE),
        ExportColumn("note", "Notiz", _TEXT),
        ExportColumn("shifts", "Zahl der Schichten", _INT),
        ExportColumn("wishes", "Wünsche", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
    requires=HELPERS,
)

ORG_SETTINGS_SCHEMA = TableSchema(
    "org_settings",
    "Einstellungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("helper_retention_years", "Aufbewahrung in Jahren", _INT),
        # Only the page of the info sheets shows these texts, and it needs organisation.schichten
        ExportColumn("print_texts", "Standardtexte (JSON)", _TEXT, SHIFTS),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

ORG_SHIFT_DAYS_SCHEMA = TableSchema(
    "org_shift_days",
    "Tage des Dienstplans",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("day", "Tag", _DATE),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("title", "Titel", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

ORG_SHIFT_AREAS_SCHEMA = TableSchema(
    "org_shift_areas",
    "Bereiche des Dienstplans",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("position", "Position", _INT),
        ExportColumn("color", "Farbe", _TEXT),
        ExportColumn("location", "Ort", _TEXT),
        ExportColumn("hint", "Hinweis", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

ORG_SHIFTS_SCHEMA = TableSchema(
    "org_shifts",
    "Schichten",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("area_id", "Bereich-ID", _ID),
        ExportColumn("area_name", "Bereich", _TEXT),
        ExportColumn("day_id", "Tag-ID", _ID),
        ExportColumn("day", "Tag", _DATE),
        ExportColumn("starts_at", "Beginn", _TEXT),
        ExportColumn("ends_at", "Ende", _TEXT),
        ExportColumn("until_close", "Bis Schluss", _BOOL),
        ExportColumn("needed", "Benötigt", _INT),
        ExportColumn("label", "Bezeichnung", _TEXT),
        ExportColumn("version", "Version", _INT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

ORG_SHIFT_ASSIGNMENTS_SCHEMA = TableSchema(
    "org_shift_assignments",
    "Einteilung",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("shift_id", "Schicht-ID", _ID),
        ExportColumn("shift_label", "Schicht", _TEXT),
        ExportColumn("person_id", "Person-ID", _ID),
        ExportColumn("person_name", "Person", _TEXT),
        ExportColumn("placeholder", "Platzhalter", _TEXT),
        ExportColumn("places", "Plätze", _INT),
        ExportColumn("starts_at", "Beginn", _TEXT),
        ExportColumn("ends_at", "Ende", _TEXT),
        ExportColumn("tentative", "Vorläufig", _BOOL),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

ORG_SHIFT_ROLES_SCHEMA = TableSchema(
    "org_shift_roles",
    "Dienste der Tage",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("day_id", "Tag-ID", _ID),
        ExportColumn("day", "Tag", _DATE),
        ExportColumn("area_id", "Bereich-ID", _ID),
        ExportColumn("area_name", "Bereich", _TEXT),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("person_id", "Person-ID", _ID),
        ExportColumn("person_name", "Person", _TEXT),
        ExportColumn("membership_id", "Mitgliedschaft-ID", _ID),
        ExportColumn("membership_name", "Mitgliedschaft", _TEXT),
        ExportColumn("role", "Funktion", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

ORG_INFO_SHEETS_SCHEMA = TableSchema(
    "org_info_sheets",
    "Info-Blätter",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("intro", "Einleitung", _TEXT),
        ExportColumn("plan_note", "Hinweis zum Einteilungsplan", _TEXT),
        ExportColumn("work_note", "Hinweis zur Arbeit", _TEXT),
        ExportColumn("closing", "Schluss", _TEXT),
        ExportColumn("contact_name", "Ansprechperson", _TEXT),
        ExportColumn("contact_phone", "Telefon der Ansprechperson", _TEXT),
        ExportColumn("image_id", "Bild-ID", _ID),
        ExportColumn("image_title", "Bild", _TEXT),
        ExportColumn("show_setup_days", "Auf-/Abbautage zeigen", _BOOL),
        ExportColumn("show_team", "Team zeigen", _BOOL),
        ExportColumn("show_pledges", "Zusagen zeigen", _BOOL),
        ExportColumn("show_tentative", "Vorläufiges zeigen", _BOOL),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
    requires=SHIFTS,
)

ORG_INFO_SHEET_PRINTS_SCHEMA = TableSchema(
    "org_info_sheet_prints",
    "Druckstände der Info-Blätter",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("person_key", "Schlüssel der Person", _TEXT),
        ExportColumn("fingerprint", "Fingerabdruck", _TEXT),
        ExportColumn("printed_at", "Gedruckt am", _DATETIME),
    ),
    requires=SHIFTS,
)

ORG_BRING_SLIP_TEMPLATES_SCHEMA = TableSchema(
    "org_bring_slip_templates",
    "Vorlagen der Mitbringzettel",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("title", "Überschrift", _TEXT),
        ExportColumn("body", "Text", _TEXT),
        ExportColumn("image_file", "Bild (im Archiv)", _TEXT),
        ExportColumn("ingredients", "Zutaten (JSON)", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

ORG_BRING_CATEGORIES_SCHEMA = TableSchema(
    "org_bring_categories",
    "Mitbringlisten",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("day_id", "Tag-ID", _ID),
        ExportColumn("day", "Tag", _DATE),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("needed", "Benötigt", _INT),
        ExportColumn("position", "Position", _INT),
        ExportColumn("slip_template_id", "Zettelvorlage-ID", _ID),
        ExportColumn("slip_template_name", "Zettelvorlage", _TEXT),
        ExportColumn("drop_off_place", "Abgabeort", _TEXT),
        ExportColumn("drop_off_from", "Abgabe ab", _TEXT),
        ExportColumn("next_slip_number", "Nächste Zettelnummer", _INT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

ORG_BRING_PLEDGES_SCHEMA = TableSchema(
    "org_bring_pledges",
    "Zusagen zum Mitbringen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("category_id", "Kategorie-ID", _ID),
        ExportColumn("category_name", "Kategorie", _TEXT),
        ExportColumn("person_id", "Person-ID", _ID),
        ExportColumn("person_name", "Person", _TEXT),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("variety", "Sorte", _TEXT),
        ExportColumn("quantity", "Menge", _INT),
        ExportColumn("hint", "Hinweis", _TEXT),
        ExportColumn("tentative", "Vorläufig", _BOOL),
        ExportColumn("slip_numbers", "Zettelnummern", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

ORG_RESERVATIONS_SCHEMA = TableSchema(
    "org_reservations",
    "Vormerkungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("kind", "Art des Objekts", _TEXT),
        ExportColumn("object_id", "Objekt-ID", _ID),
        ExportColumn("object_label", "Objekt", _TEXT),
        ExportColumn("quantity", "Menge", _INT),
        ExportColumn("starts_on", "Von", _DATE),
        ExportColumn("ends_on", "Bis", _DATE),
        ExportColumn("note", "Notiz", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

ORG_REFERENCES_SCHEMA = TableSchema(
    "org_references",
    "Verknüpfungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("kind", "Art des Objekts", _TEXT),
        ExportColumn("object_id", "Objekt-ID", _ID),
        ExportColumn("object_label", "Objekt", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

ORG_FEEDBACK_SCHEMA = TableSchema(
    "org_feedback",
    "Rückmeldungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("client_id", "ID aus der App", _ID),
        ExportColumn("body", "Text", _TEXT),
        ExportColumn("category", "Kategorie", _TEXT),
        ExportColumn("importance", "Wichtigkeit", _TEXT),
        ExportColumn("status", "Status", _TEXT),
        ExportColumn("phase", "Phase", _TEXT),
        ExportColumn("package_id", "Arbeitspaket-ID", _ID),
        ExportColumn("package_name", "Arbeitspaket", _TEXT),
        ExportColumn("task_id", "Aufgabe-ID", _ID),
        ExportColumn("task_title", "Aufgabe", _TEXT),
        ExportColumn("shift_id", "Schicht-ID", _ID),
        ExportColumn("shift_label", "Schicht", _TEXT),
        ExportColumn("merged_into_id", "Zusammengeführt in (ID)", _ID),
        ExportColumn("author_id", "Verfasser-ID", _ID),
        ExportColumn("author_name", "Verfasser", _TEXT),
        ExportColumn("noted_at", "Notiert am", _DATETIME),
        ExportColumn("applied_template_id", "Angewendete Vorlage-ID", _ID),
        ExportColumn("applied_template_name", "Angewendete Vorlage", _TEXT),
        ExportColumn("applied_at", "Angewendet am", _DATETIME),
        ExportColumn("applied_by_id", "Angewendet von-ID", _ID),
        ExportColumn("applied_by_name", "Angewendet von", _TEXT),
        ExportColumn("applied_change", "Änderung (JSON)", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
    requires=FEEDBACK,
)

ORG_CASH_REGISTERS_SCHEMA = TableSchema(
    "org_cash_registers",
    "Kassen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("position", "Position", _INT),
        ExportColumn("area_id", "Bereich-ID", _ID),
        ExportColumn("area_name", "Bereich", _TEXT),
        ExportColumn("money_account_id", "Geldkonto-ID", _ID),
        ExportColumn("money_account_name", "Geldkonto", _TEXT),
        ExportColumn("status", "Status", _TEXT),
        ExportColumn("start_amount", "Wechselgeld", _DECIMAL),
        ExportColumn("counted_amount", "Gezählt", _DECIMAL),
        ExportColumn("expenses_amount", "Ausgaben", _DECIMAL),
        ExportColumn("income_amount", "Einnahmen", _DECIMAL),
        ExportColumn("split_basis", "Grundlage der Aufteilung", _TEXT),
        ExportColumn("closed_at", "Abgeschlossen am", _DATETIME),
        ExportColumn("protocol_id", "Abrechnung (Dokument-ID)", _ID),
        ExportColumn("version", "Version", _INT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
    requires=CASH,
)

ORG_CASH_LINES_SCHEMA = TableSchema(
    "org_cash_lines",
    "Einnahmen der Kassen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("register_id", "Kasse-ID", _ID),
        ExportColumn("register_name", "Kasse", _TEXT),
        ExportColumn("position", "Position", _INT),
        ExportColumn("text", "Bezeichnung", _TEXT),
        ExportColumn("ledger_account_id", "Sachkonto-ID", _ID),
        ExportColumn("ledger_account_name", "Sachkonto", _TEXT),
        ExportColumn("sphere", "Steuerlicher Bereich", _TEXT),
        ExportColumn("tax_key", "Steuerschlüssel", _TEXT),
        ExportColumn("amount", "Betrag", _DECIMAL),
    ),
    requires=CASH,
)

ORG_CASH_COUNTS_SCHEMA = TableSchema(
    "org_cash_counts",
    "Zählungen der Kassen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("register_id", "Kasse-ID", _ID),
        ExportColumn("register_name", "Kasse", _TEXT),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("pieces", "Scheine und Münzen (JSON)", _TEXT),
        ExportColumn("amount", "Betrag", _DECIMAL),
        ExportColumn("counted_at", "Gezählt am", _DATETIME),
        ExportColumn("note", "Notiz", _TEXT),
        ExportColumn("client_id", "ID aus der App", _ID),
        ExportColumn("created_by_id", "Eingetragen von-ID", _ID),
        ExportColumn("created_by_name", "Eingetragen von", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
    requires=CASH,
)

ORG_CASH_EXPENSES_SCHEMA = TableSchema(
    "org_cash_expenses",
    "Ausgaben der Kassen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("register_id", "Kasse-ID", _ID),
        ExportColumn("register_name", "Kasse", _TEXT),
        ExportColumn("text", "Bezeichnung", _TEXT),
        ExportColumn("amount", "Betrag", _DECIMAL),
        ExportColumn("receipt_id", "Beleg (Dokument-ID)", _ID),
        ExportColumn("client_id", "ID aus der App", _ID),
        ExportColumn("created_by_id", "Eingetragen von-ID", _ID),
        ExportColumn("created_by_name", "Eingetragen von", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
    requires=CASH,
)

ORG_CASH_PEOPLE_SCHEMA = TableSchema(
    "org_cash_people",
    "Personen der Kassen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("register_id", "Kasse-ID", _ID),
        ExportColumn("register_name", "Kasse", _TEXT),
        ExportColumn("count_id", "Zählung-ID", _ID),
        ExportColumn("position", "Position", _INT),
        ExportColumn("membership_id", "Mitgliedschaft", _ID),
        ExportColumn("name", "Name", _TEXT),
    ),
    requires=CASH,
)

ORG_CASH_CONFIRMATIONS_SCHEMA = TableSchema(
    "org_cash_confirmations",
    "Bestätigungen der Kassen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("register_id", "Kasse-ID", _ID),
        ExportColumn("register_name", "Kasse", _TEXT),
        ExportColumn("user_id", "Bestätigt von-ID", _ID),
        ExportColumn("name", "Bestätigt von", _TEXT),
        ExportColumn("counted", "An der Zählung beteiligt", _BOOL),
        ExportColumn("confirmed_at", "Bestätigt am", _DATETIME),
    ),
    requires=CASH,
)

ORG_DRINK_ARTICLES_SCHEMA = TableSchema(
    "org_drink_articles",
    "Getränke",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("position", "Position", _INT),
        ExportColumn("container", "Gebinde", _TEXT),
        ExportColumn("portions", "Portionen je Gebinde", _DECIMAL),
        ExportColumn("price", "Verkaufspreis je Portion", _DECIMAL),
        ExportColumn("purchase_price", "Einkaufspreis je Gebinde", _DECIMAL),
        ExportColumn("deposit", "Pfand je Gebinde", _DECIMAL),
        ExportColumn("register_id", "Kasse-ID", _ID),
        ExportColumn("register_name", "Kasse", _TEXT),
        ExportColumn("line_id", "Einnahmenzeile-ID", _ID),
        ExportColumn("line_text", "Einnahmenzeile", _TEXT),
        ExportColumn("area_id", "Bereich-ID", _ID),
        ExportColumn("area_name", "Bereich", _TEXT),
        ExportColumn("delivered", "Geliefert (Gebinde)", _INT),
        ExportColumn("returned", "Voll zurück (Gebinde)", _INT),
        ExportColumn("leftover", "Rest (Portionen)", _DECIMAL),
        ExportColumn("free", "Freigetränke (Portionen)", _DECIMAL),
        ExportColumn("broken", "Bruch (Portionen)", _DECIMAL),
        ExportColumn("used", "Verbrauch (Portionen)", _DECIMAL),
        ExportColumn("expected_amount", "Soll-Einnahmen", _DECIMAL),
        ExportColumn("cost_amount", "Wareneinsatz", _DECIMAL),
        ExportColumn("version", "Version", _INT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
    requires=CASH,
)

ORG_DRINK_DELIVERIES_SCHEMA = TableSchema(
    "org_drink_deliveries",
    "Getränkelieferungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("project_id", "Projekt-ID", _ID),
        ExportColumn("project_name", "Projekt", _TEXT),
        ExportColumn("delivered_on", "Geliefert am", _DATE),
        ExportColumn("note", "Notiz", _TEXT),
        ExportColumn("version", "Version", _INT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
    requires=CASH,
)

ORG_DRINK_DELIVERY_ITEMS_SCHEMA = TableSchema(
    "org_drink_delivery_items",
    "Positionen der Lieferungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("delivery_id", "Lieferung-ID", _ID),
        ExportColumn("delivered_on", "Geliefert am", _DATE),
        ExportColumn("article_id", "Artikel-ID", _ID),
        ExportColumn("article_name", "Artikel", _TEXT),
        ExportColumn("quantity", "Anzahl (Gebinde)", _INT),
    ),
    requires=CASH,
)

TABLE_SCHEMAS: tuple[TableSchema, ...] = (
    ORG_PROJECTS_SCHEMA,
    ORG_PACKAGES_SCHEMA,
    ORG_TASKS_SCHEMA,
    ORG_MILESTONES_SCHEMA,
    ORG_DEPENDENCIES_SCHEMA,
    ORG_CHECKLISTS_SCHEMA,
    ORG_CHECKLIST_ITEMS_SCHEMA,
    ORG_NOTES_SCHEMA,
    ORG_ATTACHMENTS_SCHEMA,
    ORG_CONTACTS_SCHEMA,
    ORG_CONTACT_LINKS_SCHEMA,
    ORG_TEMPLATES_SCHEMA,
    ORG_TEMPLATE_PACKAGES_SCHEMA,
    ORG_TEMPLATE_TASKS_SCHEMA,
    ORG_TEMPLATE_MILESTONES_SCHEMA,
    ORG_TEMPLATE_DEPENDENCIES_SCHEMA,
    ORG_TEMPLATE_CHECKLISTS_SCHEMA,
    ORG_TEMPLATE_CHECKLIST_ITEMS_SCHEMA,
    ORG_PEOPLE_SCHEMA,
    ORG_REQUESTS_SCHEMA,
    ORG_SETTINGS_SCHEMA,
    ORG_SHIFT_DAYS_SCHEMA,
    ORG_SHIFT_AREAS_SCHEMA,
    ORG_SHIFTS_SCHEMA,
    ORG_SHIFT_ASSIGNMENTS_SCHEMA,
    ORG_SHIFT_ROLES_SCHEMA,
    ORG_INFO_SHEETS_SCHEMA,
    ORG_INFO_SHEET_PRINTS_SCHEMA,
    ORG_BRING_SLIP_TEMPLATES_SCHEMA,
    ORG_BRING_CATEGORIES_SCHEMA,
    ORG_BRING_PLEDGES_SCHEMA,
    ORG_RESERVATIONS_SCHEMA,
    ORG_REFERENCES_SCHEMA,
    ORG_FEEDBACK_SCHEMA,
    ORG_CASH_REGISTERS_SCHEMA,
    ORG_CASH_LINES_SCHEMA,
    ORG_CASH_COUNTS_SCHEMA,
    ORG_CASH_EXPENSES_SCHEMA,
    ORG_CASH_PEOPLE_SCHEMA,
    ORG_CASH_CONFIRMATIONS_SCHEMA,
    ORG_DRINK_ARTICLES_SCHEMA,
    ORG_DRINK_DELIVERIES_SCHEMA,
    ORG_DRINK_DELIVERY_ITEMS_SCHEMA,
)


def _ref(key: str, target_id: Any, name: str | None, name_key: str | None = None) -> dict[str, Any]:
    """Builds the id and the readable name of a reference.

    :param key: Prefix of the columns (``package`` gives ``package_id`` and ``package_name``).
    :param target_id: Id of the target or ``None``.
    :param name: Name of the target, empty when there is none.
    :param name_key: Key of the name column when it is not ``<key>_name``.
    :return: The two cells.
    """
    return {f"{key}_id": target_id, name_key or f"{key}_name": name or ""}


# Every model of the module with the columns to sort by; ``id`` is appended so the order is stable
_ORDER: tuple[tuple[Any, tuple[str, ...]], ...] = (
    (PlanningProject, ("created_at",)),
    (PlanningPackage, ("project_id", "position")),
    (PlanningTask, ("project_id", "position")),
    (PlanningMilestone, ("project_id", "due_on")),
    (PlanningDependency, ("created_at",)),
    (PlanningChecklist, ("project_id", "position")),
    (PlanningChecklistItem, ("checklist_id", "position")),
    (PlanningNote, ("project_id", "noted_on")),
    (PlanningAttachment, ("project_id", "created_at")),
    (PlanningContact, ("name",)),
    (PlanningContactLink, ("project_id", "created_at")),
    (PlanningTemplate, ("name",)),
    (PlanningTemplatePackage, ("template_id", "position")),
    (PlanningTemplateTask, ("template_id", "position")),
    (PlanningTemplateMilestone, ("template_id", "due_offset")),
    (PlanningTemplateDependency, ("template_id",)),
    (PlanningTemplateChecklist, ("template_id", "position")),
    (PlanningTemplateChecklistItem, ("checklist_id", "position")),
    (PlanningPerson, ("last_name", "first_name")),
    (PlanningRequest, ("project_id", "created_at")),
    (PlanningShiftDay, ("project_id", "day")),
    (PlanningShiftArea, ("project_id", "position")),
    (PlanningShift, ("project_id", "starts_at")),
    (PlanningShiftAssignment, ("shift_id", "created_at")),
    (PlanningShiftRole, ("project_id", "created_at")),
    (PlanningInfoSheetPrint, ("project_id", "person_key")),
    (PlanningBringSlipTemplate, ("name",)),
    (PlanningBringCategory, ("project_id", "position")),
    (PlanningBringPledge, ("category_id", "created_at")),
    (PlanningReservation, ("project_id", "starts_on")),
    (PlanningReference, ("project_id", "created_at")),
    (PlanningFeedback, ("project_id", "noted_at")),
    (PlanningCashRegister, ("project_id", "position")),
    (PlanningCashLine, ("register_id", "position")),
    (PlanningCashCount, ("register_id", "counted_at")),
    (PlanningCashExpense, ("register_id", "created_at")),
    (PlanningCashPerson, ("register_id", "count_id", "position")),
    (PlanningCashConfirmation, ("register_id", "confirmed_at")),
    (PlanningDrinkArticle, ("project_id", "position")),
    (PlanningDrinkDelivery, ("project_id", "delivered_on")),
    (PlanningDrinkDeliveryItem, ("delivery_id",)),
    (PlanningInfoSheet, ("project_id",)),
)

# Columns that name a user, collected up front so one query resolves them all
_USER_COLUMNS = (
    "review_updated_by_id",
    "completed_by_id",
    "checked_by_id",
    "author_id",
    "created_by_id",
    "applied_by_id",
)


class _Lookup:
    """Names and parents of the rows of the group, to fill the readable columns of the tables."""

    def __init__(self, rows: dict[Any, list[Any]], names: Names) -> None:
        """Builds the lookups from the rows already read.

        :param rows: Rows of the group by model.
        :param names: Name resolver.
        """
        self.names = names
        self.project = {p.id: p.name for p in rows[PlanningProject]}
        self.package = {p.id: p.name for p in rows[PlanningPackage]}
        self.task = {t.id: t.title for t in rows[PlanningTask]}
        self.task_project = {t.id: t.project_id for t in rows[PlanningTask]}
        self.milestone = {m.id: m.name for m in rows[PlanningMilestone]}
        self.milestone_project = {m.id: m.project_id for m in rows[PlanningMilestone]}
        self.checklist = {c.id: c.name for c in rows[PlanningChecklist]}
        self.checklist_project = {c.id: c.project_id for c in rows[PlanningChecklist]}
        self.contact = {c.id: c.name for c in rows[PlanningContact]}
        self.template = {t.id: t.name for t in rows[PlanningTemplate]}
        self.template_package = {p.id: p.name for p in rows[PlanningTemplatePackage]}
        self.template_task = {t.id: t.title for t in rows[PlanningTemplateTask]}
        self.template_milestone = {m.id: m.name for m in rows[PlanningTemplateMilestone]}
        self.template_checklist = {c.id: c.name for c in rows[PlanningTemplateChecklist]}
        self.template_of_checklist = {c.id: c.template_id for c in rows[PlanningTemplateChecklist]}
        self.person = {
            p.id: f"{p.first_name or ''} {p.last_name}".strip() for p in rows[PlanningPerson]
        }
        self.area = {a.id: a.name for a in rows[PlanningShiftArea]}
        self.day = {d.id: d.day for d in rows[PlanningShiftDay]}
        self.attachment = {a.id: a.title or a.filename for a in rows[PlanningAttachment]}
        self.slip_template = {t.id: t.name for t in rows[PlanningBringSlipTemplate]}
        self.category = {c.id: c.name for c in rows[PlanningBringCategory]}
        self.category_project = {c.id: c.project_id for c in rows[PlanningBringCategory]}
        self.shift = {s.id: s for s in rows[PlanningShift]}

    def shift_label(self, shift_id: uuid.UUID | None) -> str:
        """Names a shift by its area, day and start.

        :param shift_id: The shift or ``None``.
        :return: ``<area> <day> <HH:MM>``, empty for an unknown shift.
        """
        shift = self.shift.get(shift_id)
        if shift is None:
            return ""
        day = self.day.get(shift.day_id)
        label = f"{self.area.get(shift.area_id, '')} {day.isoformat() if day else ''}"
        return f"{label} {hm_text(shift.starts_at)}".strip()


def _project_tables(rows: dict[Any, list[Any]], look: _Lookup) -> list[ExportTable]:
    """Builds projects, packages, tasks, milestones, dependencies, checklists, notes and contacts.

    :param rows: Rows of the group by model.
    :param look: Names and parents.
    :return: The tables, not yet in schema order.
    """
    names = look.names

    def assignee(row: Any) -> dict[str, Any]:
        return {
            "assignee_membership_id": row.assignee_membership_id,
            "assignee_name": names.person(row.assignee_membership_id, row.assignee_name),
            "assignee_role": row.assignee_role,
        }

    def project(row: Any) -> dict[str, Any]:
        return _ref("project", row.project_id, look.project.get(row.project_id))

    def package(row: Any) -> dict[str, Any]:
        return _ref("package", row.package_id, look.package.get(row.package_id))

    projects = [
        {
            "id": p.id,
            "name": p.name,
            "kind": enum_text(p.kind),
            "description": p.description,
            "location": p.location,
            "starts_on": p.starts_on,
            "ends_on": p.ends_on,
            "event_starts_on": p.event_starts_on,
            "event_ends_on": p.event_ends_on,
            "status": enum_text(p.status),
            "closed_on": p.closed_on,
            "lead_membership_id": p.lead_membership_id,
            "lead_name": names.person(p.lead_membership_id, p.lead_name),
            "lead_role": p.lead_role,
            **_ref("origin_project", p.origin_project_id, look.project.get(p.origin_project_id)),
            **_ref(
                "origin_template", p.origin_template_id, look.template.get(p.origin_template_id)
            ),
            "review": p.review,
            "review_updated_at": p.review_updated_at,
            **_ref("review_updated_by", p.review_updated_by_id, names.user(p.review_updated_by_id)),
            **stamps(p),
        }
        for p in rows[PlanningProject]
    ]
    packages = [
        {
            "id": p.id,
            **project(p),
            "name": p.name,
            "description": p.description,
            "position": p.position,
            **assignee(p),
            "starts_on": p.starts_on,
            "ends_on": p.ends_on,
            **stamps(p),
        }
        for p in rows[PlanningPackage]
    ]
    tasks = [
        {
            "id": t.id,
            **project(t),
            **package(t),
            "title": t.title,
            "description": t.description,
            "position": t.position,
            **assignee(t),
            "starts_on": t.starts_on,
            "start_time": hm_text(t.start_time),
            "due_on": t.due_on,
            "due_time": hm_text(t.due_time),
            "status": enum_text(t.status),
            "priority": enum_text(t.priority),
            "completed_at": t.completed_at,
            **_ref("completed_by", t.completed_by_id, names.user(t.completed_by_id)),
            **stamps(t),
        }
        for t in rows[PlanningTask]
    ]
    milestones = [
        {
            "id": m.id,
            **project(m),
            **package(m),
            "name": m.name,
            "due_on": m.due_on,
            "due_time": hm_text(m.due_time),
            "reached_on": m.reached_on,
            **stamps(m),
        }
        for m in rows[PlanningMilestone]
    ]
    dependencies = []
    for d in rows[PlanningDependency]:
        project_id = (
            look.task_project.get(d.task_id)
            or look.milestone_project.get(d.milestone_id)
            or look.task_project.get(d.predecessor_task_id)
            or look.milestone_project.get(d.predecessor_milestone_id)
        )
        dependencies.append(
            {
                "id": d.id,
                **_ref("project", project_id, look.project.get(project_id)),
                **_ref("task", d.task_id, look.task.get(d.task_id), "task_title"),
                **_ref("milestone", d.milestone_id, look.milestone.get(d.milestone_id)),
                **_ref(
                    "predecessor_task",
                    d.predecessor_task_id,
                    look.task.get(d.predecessor_task_id),
                    "predecessor_task_title",
                ),
                **_ref(
                    "predecessor_milestone",
                    d.predecessor_milestone_id,
                    look.milestone.get(d.predecessor_milestone_id),
                ),
                "created_at": d.created_at,
            }
        )
    checklists = [
        {
            "id": c.id,
            **project(c),
            **package(c),
            "name": c.name,
            "position": c.position,
            **stamps(c),
        }
        for c in rows[PlanningChecklist]
    ]
    items = [
        {
            "id": i.id,
            **_ref("checklist", i.checklist_id, look.checklist.get(i.checklist_id)),
            **_ref(
                "project",
                look.checklist_project.get(i.checklist_id),
                look.project.get(look.checklist_project.get(i.checklist_id)),
            ),
            "title": i.title,
            "position": i.position,
            **assignee(i),
            "at_time": hm_text(i.at_time),
            "checked_at": i.checked_at,
            **_ref("checked_by", i.checked_by_id, names.user(i.checked_by_id)),
            **stamps(i),
        }
        for i in rows[PlanningChecklistItem]
    ]
    notes = [
        {
            "id": n.id,
            **project(n),
            **package(n),
            "title": n.title,
            "body": n.body,
            "noted_on": n.noted_on,
            **_ref("author", n.author_id, names.user(n.author_id) or n.author_name, "author_name"),
            **stamps(n),
        }
        for n in rows[PlanningNote]
    ]
    contacts = [
        {
            "id": c.id,
            "name": c.name,
            "company": c.company,
            "phone": c.phone,
            "email": c.email,
            "note": c.note,
            **stamps(c),
        }
        for c in rows[PlanningContact]
    ]
    links = [
        {
            "id": link.id,
            **project(link),
            **_ref("contact", link.contact_id, look.contact.get(link.contact_id)),
            "role": link.role,
            **stamps(link),
        }
        for link in rows[PlanningContactLink]
    ]
    return [
        ExportTable.from_schema(ORG_PROJECTS_SCHEMA, projects),
        ExportTable.from_schema(ORG_PACKAGES_SCHEMA, packages),
        ExportTable.from_schema(ORG_TASKS_SCHEMA, tasks),
        ExportTable.from_schema(ORG_MILESTONES_SCHEMA, milestones),
        ExportTable.from_schema(ORG_DEPENDENCIES_SCHEMA, dependencies),
        ExportTable.from_schema(ORG_CHECKLISTS_SCHEMA, checklists),
        ExportTable.from_schema(ORG_CHECKLIST_ITEMS_SCHEMA, items),
        ExportTable.from_schema(ORG_NOTES_SCHEMA, notes),
        ExportTable.from_schema(ORG_CONTACTS_SCHEMA, contacts),
        ExportTable.from_schema(ORG_CONTACT_LINKS_SCHEMA, links),
    ]


def _template_tables(rows: dict[Any, list[Any]], look: _Lookup) -> list[ExportTable]:
    """Builds the templates with their packages, tasks, milestones, dependencies and checklists.

    :param rows: Rows of the group by model.
    :param look: Names and parents.
    :return: The tables, not yet in schema order.
    """

    def template(row: Any, template_id: Any = None) -> dict[str, Any]:
        value = template_id or row.template_id
        return _ref("template", value, look.template.get(value))

    def package(row: Any) -> dict[str, Any]:
        return _ref("package", row.package_id, look.template_package.get(row.package_id))

    templates = [
        {
            "id": t.id,
            "name": t.name,
            "kind": enum_text(t.kind),
            "description": t.description,
            "location": t.location,
            "event_days": t.event_days,
            "starts_offset": t.starts_offset,
            "ends_offset": t.ends_offset,
            "lead_role": t.lead_role,
            **_ref("source_project", t.source_project_id, look.project.get(t.source_project_id)),
            "extras": json_text(t.extras),
            **stamps(t),
        }
        for t in rows[PlanningTemplate]
    ]
    packages = [
        {
            "id": p.id,
            **template(p),
            "name": p.name,
            "description": p.description,
            "position": p.position,
            "assignee_role": p.assignee_role,
            "starts_offset": p.starts_offset,
            "ends_offset": p.ends_offset,
        }
        for p in rows[PlanningTemplatePackage]
    ]
    tasks = [
        {
            "id": t.id,
            **template(t),
            **package(t),
            "title": t.title,
            "description": t.description,
            "position": t.position,
            "assignee_role": t.assignee_role,
            "starts_offset": t.starts_offset,
            "start_time": hm_text(t.start_time),
            "ends_offset": t.ends_offset,
            "due_time": hm_text(t.due_time),
            "priority": enum_text(t.priority),
            "origin": t.origin,
        }
        for t in rows[PlanningTemplateTask]
    ]
    milestones = [
        {
            "id": m.id,
            **template(m),
            **package(m),
            "name": m.name,
            "due_offset": m.due_offset,
            "due_time": hm_text(m.due_time),
        }
        for m in rows[PlanningTemplateMilestone]
    ]
    dependencies = [
        {
            "id": d.id,
            **template(d),
            **_ref("task", d.task_id, look.template_task.get(d.task_id), "task_title"),
            **_ref("milestone", d.milestone_id, look.template_milestone.get(d.milestone_id)),
            **_ref(
                "predecessor_task",
                d.predecessor_task_id,
                look.template_task.get(d.predecessor_task_id),
                "predecessor_task_title",
            ),
            **_ref(
                "predecessor_milestone",
                d.predecessor_milestone_id,
                look.template_milestone.get(d.predecessor_milestone_id),
            ),
        }
        for d in rows[PlanningTemplateDependency]
    ]
    checklists = [
        {
            "id": c.id,
            **template(c),
            **package(c),
            "name": c.name,
            "position": c.position,
        }
        for c in rows[PlanningTemplateChecklist]
    ]
    items = [
        {
            "id": i.id,
            **_ref("checklist", i.checklist_id, look.template_checklist.get(i.checklist_id)),
            **template(i, look.template_of_checklist.get(i.checklist_id)),
            "title": i.title,
            "position": i.position,
            "assignee_role": i.assignee_role,
            "at_time": hm_text(i.at_time),
            "origin": i.origin,
        }
        for i in rows[PlanningTemplateChecklistItem]
    ]
    return [
        ExportTable.from_schema(ORG_TEMPLATES_SCHEMA, templates),
        ExportTable.from_schema(ORG_TEMPLATE_PACKAGES_SCHEMA, packages),
        ExportTable.from_schema(ORG_TEMPLATE_TASKS_SCHEMA, tasks),
        ExportTable.from_schema(ORG_TEMPLATE_MILESTONES_SCHEMA, milestones),
        ExportTable.from_schema(ORG_TEMPLATE_DEPENDENCIES_SCHEMA, dependencies),
        ExportTable.from_schema(ORG_TEMPLATE_CHECKLISTS_SCHEMA, checklists),
        ExportTable.from_schema(ORG_TEMPLATE_CHECKLIST_ITEMS_SCHEMA, items),
    ]


def _helper_and_shift_tables(rows: dict[Any, list[Any]], look: _Lookup) -> list[ExportTable]:
    """Builds the card index, the requests and the whole shift plan.

    :param rows: Rows of the group by model.
    :param look: Names and parents.
    :return: The tables, not yet in schema order.
    """
    names = look.names
    project_of_shift = {s.id: s.project_id for s in rows[PlanningShift]}

    def project(row: Any) -> dict[str, Any]:
        return _ref("project", row.project_id, look.project.get(row.project_id))

    def person(row: Any) -> dict[str, Any]:
        return _ref("person", row.person_id, look.person.get(row.person_id))

    people = [
        {
            "id": p.id,
            "first_name": p.first_name,
            "last_name": p.last_name,
            "phone": p.phone,
            "email": p.email,
            "circle": p.circle,
            "affiliation": p.affiliation,
            "note": p.note,
            **_ref("membership", p.membership_id, names.person(p.membership_id, None)),
            "register_person_id": p.register_person_id,
            "former_register_person_id": p.former_register_person_id,
            "archived": p.archived,
            **stamps(p),
        }
        for p in rows[PlanningPerson]
    ]
    requests = [
        {
            "id": r.id,
            **project(r),
            **person(r),
            "status": enum_text(r.status),
            **_ref(
                "requested_by_membership",
                r.requested_by_membership_id,
                names.person(r.requested_by_membership_id, r.requested_by_name),
                "requested_by_name",
            ),
            "requested_on": r.requested_on,
            "note": r.note,
            "shifts": r.shifts,
            "wishes": r.wishes,
            **stamps(r),
        }
        for r in rows[PlanningRequest]
    ]
    days = [
        {
            "id": d.id,
            **project(d),
            "day": d.day,
            "kind": enum_text(d.kind),
            "title": d.title,
            **stamps(d),
        }
        for d in rows[PlanningShiftDay]
    ]
    areas = [
        {
            "id": a.id,
            **project(a),
            "name": a.name,
            "position": a.position,
            "color": a.color,
            "location": a.location,
            "hint": a.hint,
            **stamps(a),
        }
        for a in rows[PlanningShiftArea]
    ]
    shifts = [
        {
            "id": s.id,
            **project(s),
            **_ref("area", s.area_id, look.area.get(s.area_id)),
            "day_id": s.day_id,
            "day": look.day.get(s.day_id),
            "starts_at": hm_text(s.starts_at),
            "ends_at": hm_text(s.ends_at),
            "until_close": s.until_close,
            "needed": s.needed,
            "label": s.label,
            "version": s.version,
            **stamps(s),
        }
        for s in rows[PlanningShift]
    ]
    assignments = [
        {
            "id": a.id,
            **_ref(
                "project",
                project_of_shift.get(a.shift_id),
                look.project.get(project_of_shift.get(a.shift_id)),
            ),
            **_ref("shift", a.shift_id, look.shift_label(a.shift_id), "shift_label"),
            **person(a),
            "placeholder": a.placeholder,
            "places": a.places,
            "starts_at": hm_text(a.starts_at),
            "ends_at": hm_text(a.ends_at),
            "tentative": a.tentative,
            **stamps(a),
        }
        for a in rows[PlanningShiftAssignment]
    ]
    roles = [
        {
            "id": r.id,
            **project(r),
            "day_id": r.day_id,
            "day": look.day.get(r.day_id),
            **_ref("area", r.area_id, look.area.get(r.area_id)),
            "kind": enum_text(r.kind),
            **person(r),
            **_ref("membership", r.membership_id, names.person(r.membership_id, None)),
            "role": r.role,
            **stamps(r),
        }
        for r in rows[PlanningShiftRole]
    ]
    return [
        ExportTable.from_schema(ORG_PEOPLE_SCHEMA, people),
        ExportTable.from_schema(ORG_REQUESTS_SCHEMA, requests),
        ExportTable.from_schema(ORG_SHIFT_DAYS_SCHEMA, days),
        ExportTable.from_schema(ORG_SHIFT_AREAS_SCHEMA, areas),
        ExportTable.from_schema(ORG_SHIFTS_SCHEMA, shifts),
        ExportTable.from_schema(ORG_SHIFT_ASSIGNMENTS_SCHEMA, assignments),
        ExportTable.from_schema(ORG_SHIFT_ROLES_SCHEMA, roles),
    ]


def _document_tables(
    rows: dict[Any, list[Any]], look: _Lookup, files: list[ExportFile]
) -> list[ExportTable]:
    """Builds the documents, the info sheets and the slip templates; their files go to ``files``.

    :param rows: Rows of the group by model.
    :param look: Names and parents.
    :param files: Receives the stored file of every document and every picture of a slip
        template; the cell holds the relative path, ``resolve_file_paths`` turns it into the path
        in the archive.
    :return: The tables, not yet in schema order.
    """
    # Imported here: the module package imports this file when it builds its spec
    from tutti.modules.organisation.bring_slips import image_key
    from tutti.modules.organisation.documents import file_key

    names = look.names
    attachments = []
    for d in rows[PlanningAttachment]:
        path = stored_file_path("organisation", "documents", d.id, d.filename)
        # A photo of a feedback entry is as private as the entry (``documents.visible_to``), a
        # receipt or sheet as private as its cash register
        requires = CASH if d.cash_register_id is not None else None
        if d.feedback_id is not None:
            requires = FEEDBACK
        files.append(
            ExportFile(
                file_key(d),
                path,
                "org_attachments",
                "file",
                requires,
            )
        )
        attachments.append(
            {
                "id": d.id,
                **_ref("project", d.project_id, look.project.get(d.project_id)),
                **_ref("task", d.task_id, look.task.get(d.task_id), "task_title"),
                "feedback_id": d.feedback_id,
                "cash_register_id": d.cash_register_id,
                "kind": enum_text(d.kind),
                "title": d.title,
                "filename": d.filename,
                "content_type": d.content_type,
                "size_bytes": d.size_bytes,
                "sha256": d.sha256,
                "file": path,
                **_ref("created_by", d.created_by_id, names.user(d.created_by_id)),
                **stamps(d),
            }
        )
    sheets = [
        {
            "id": s.project_id,
            "project_name": look.project.get(s.project_id, ""),
            "intro": s.intro,
            "plan_note": s.plan_note,
            "work_note": s.work_note,
            "closing": s.closing,
            "contact_name": s.contact_name,
            "contact_phone": s.contact_phone,
            **_ref("image", s.image_id, look.attachment.get(s.image_id), "image_title"),
            "show_setup_days": s.show_setup_days,
            "show_team": s.show_team,
            "show_pledges": s.show_pledges,
            "show_tentative": s.show_tentative,
            "updated_at": s.updated_at,
        }
        for s in rows[PlanningInfoSheet]
    ]
    prints = [
        {
            "id": p.id,
            **_ref("project", p.project_id, look.project.get(p.project_id)),
            "person_key": p.person_key,
            "fingerprint": p.fingerprint,
            "printed_at": p.printed_at,
        }
        for p in rows[PlanningInfoSheetPrint]
    ]
    slip_templates = []
    for t in rows[PlanningBringSlipTemplate]:
        path = ""
        if image_key(t) is not None:
            path = stored_file_path("organisation", "slip-templates", t.id, t.image_name or "")
            files.append(
                ExportFile(image_key(t) or "", path, "org_bring_slip_templates", "image_file")
            )
        slip_templates.append(
            {
                "id": t.id,
                "name": t.name,
                "title": t.title,
                "body": t.body,
                "image_file": path,
                "ingredients": json_text(t.ingredients),
                **stamps(t),
            }
        )
    return [
        ExportTable.from_schema(ORG_ATTACHMENTS_SCHEMA, attachments),
        ExportTable.from_schema(ORG_INFO_SHEETS_SCHEMA, sheets),
        ExportTable.from_schema(ORG_INFO_SHEET_PRINTS_SCHEMA, prints),
        ExportTable.from_schema(ORG_BRING_SLIP_TEMPLATES_SCHEMA, slip_templates),
    ]


def _object_labels(
    db: Session, group: Group, entries: list[Any], reservable: bool
) -> dict[tuple[str, uuid.UUID], str]:
    """Names the objects of other modules that reservations or references point at.

    One ``describe`` call per kind, whatever the number of entries. An object the module no longer
    finds (deleted) has no entry.

    :param db: Database session.
    :param group: The group.
    :param entries: Reservations or references (``kind`` and ``object_id``).
    :param reservable: ``True`` for reservations (kinds of loans), ``False`` for references.
    :return: Label by kind and object id.
    """
    from tutti.modules import MODULES  # lazy: the registry imports this package

    kinds = {
        kind.key: kind
        for module in MODULES
        for kind in (module.loan_kinds if reservable else module.reference_kinds)
    }
    labels: dict[tuple[str, uuid.UUID], str] = {}
    for key, kind in kinds.items():
        ids = {entry.object_id for entry in entries if entry.kind == key}
        if ids:
            for object_id, target in kind.describe(db, group.id, ids).items():
                labels[(key, object_id)] = target.label
    return labels


def _plan_tables(
    db: Session, group: Group, rows: dict[Any, list[Any]], look: _Lookup
) -> list[ExportTable]:
    """Builds the lists to bring, the reservations, the links and the feedback.

    :param db: Database session.
    :param group: The group.
    :param rows: Rows of the group by model.
    :param look: Names and parents.
    :return: The tables, not yet in schema order.
    """
    names = look.names

    def project(row: Any) -> dict[str, Any]:
        return _ref("project", row.project_id, look.project.get(row.project_id))

    def package(row: Any) -> dict[str, Any]:
        return _ref("package", row.package_id, look.package.get(row.package_id))

    categories = [
        {
            "id": c.id,
            **project(c),
            "day_id": c.day_id,
            "day": look.day.get(c.day_id),
            "name": c.name,
            "needed": c.needed,
            "position": c.position,
            **_ref("slip_template", c.slip_template_id, look.slip_template.get(c.slip_template_id)),
            "drop_off_place": c.drop_off_place,
            "drop_off_from": hm_text(c.drop_off_from),
            "next_slip_number": c.next_slip_number,
            **stamps(c),
        }
        for c in rows[PlanningBringCategory]
    ]
    pledges = [
        {
            "id": p.id,
            **_ref(
                "project",
                look.category_project.get(p.category_id),
                look.project.get(look.category_project.get(p.category_id)),
            ),
            **_ref("category", p.category_id, look.category.get(p.category_id)),
            **_ref("person", p.person_id, look.person.get(p.person_id)),
            "name": p.name,
            "variety": p.variety,
            "quantity": p.quantity,
            "hint": p.hint,
            "tentative": p.tentative,
            "slip_numbers": ", ".join(str(n) for n in p.slip_numbers or []),
            **stamps(p),
        }
        for p in rows[PlanningBringPledge]
    ]
    reserved = _object_labels(db, group, rows[PlanningReservation], True)
    reservations = [
        {
            "id": r.id,
            **project(r),
            "kind": r.kind,
            "object_id": r.object_id,
            "object_label": reserved.get((r.kind, r.object_id), ""),
            "quantity": r.quantity,
            "starts_on": r.starts_on,
            "ends_on": r.ends_on,
            "note": r.note,
            **stamps(r),
        }
        for r in rows[PlanningReservation]
    ]
    linked = _object_labels(db, group, rows[PlanningReference], False)
    references = [
        {
            "id": r.id,
            **project(r),
            "kind": r.kind,
            "object_id": r.object_id,
            "object_label": linked.get((r.kind, r.object_id), ""),
            **stamps(r),
        }
        for r in rows[PlanningReference]
    ]
    feedback = [
        {
            "id": f.id,
            **project(f),
            "client_id": f.client_id,
            "body": f.body,
            "category": enum_text(f.category),
            "importance": enum_text(f.importance),
            "status": enum_text(f.status),
            "phase": enum_text(f.phase),
            **package(f),
            **_ref("task", f.task_id, look.task.get(f.task_id), "task_title"),
            **_ref("shift", f.shift_id, look.shift_label(f.shift_id), "shift_label"),
            "merged_into_id": f.merged_into_id,
            **_ref("author", f.author_id, names.user(f.author_id) or f.author_name, "author_name"),
            "noted_at": f.noted_at,
            **_ref(
                "applied_template", f.applied_template_id, look.template.get(f.applied_template_id)
            ),
            "applied_at": f.applied_at,
            **_ref("applied_by", f.applied_by_id, names.user(f.applied_by_id)),
            "applied_change": json_text(f.applied_change),
            **stamps(f),
        }
        for f in rows[PlanningFeedback]
    ]
    return [
        ExportTable.from_schema(ORG_BRING_CATEGORIES_SCHEMA, categories),
        ExportTable.from_schema(ORG_BRING_PLEDGES_SCHEMA, pledges),
        ExportTable.from_schema(ORG_RESERVATIONS_SCHEMA, reservations),
        ExportTable.from_schema(ORG_REFERENCES_SCHEMA, references),
        ExportTable.from_schema(ORG_FEEDBACK_SCHEMA, feedback),
    ]


def _cash_tables(db: Session, rows: dict[Any, list[Any]], look: _Lookup) -> list[ExportTable]:
    """Builds the cash registers with their lines, counts, expenses, people and confirmations.

    :param db: Database session.
    :param rows: Rows of the group by model.
    :param look: Names and parents.
    :return: The tables, not yet in schema order.
    """
    registers = rows[PlanningCashRegister]
    register_names = {register.id: register.name for register in registers}
    register_of_count = {count.id: count.register_id for count in rows[PlanningCashCount]}
    money = dict(
        db.execute(
            select(AccountingMoneyAccount.id, AccountingMoneyAccount.name).where(
                AccountingMoneyAccount.id.in_(
                    {r.money_account_id for r in registers if r.money_account_id}
                )
            )
        ).all()
    )
    ledgers = {
        ledger_id: f"{number} {name}"
        for ledger_id, number, name in db.execute(
            select(
                AccountingLedgerAccount.id,
                AccountingLedgerAccount.number,
                AccountingLedgerAccount.name,
            ).where(
                AccountingLedgerAccount.id.in_(
                    {x.ledger_account_id for x in rows[PlanningCashLine] if x.ledger_account_id}
                )
            )
        )
    }

    def register(register_id: uuid.UUID | None) -> dict[str, Any]:
        return _ref("register", register_id, register_names.get(register_id))

    # Added up from the rows at hand, the relationships would ask once per register
    sums: dict[tuple[uuid.UUID, str], Decimal] = defaultdict(lambda: ZERO)
    for count in rows[PlanningCashCount]:
        key = "start" if count.kind == CashCountKind.FLOAT else "counted"
        sums[(count.register_id, key)] += count.amount
    for expense in rows[PlanningCashExpense]:
        sums[(expense.register_id, "expenses")] += expense.amount
    results = {
        r.id: CashResult(sums[(r.id, "start")], sums[(r.id, "counted")], sums[(r.id, "expenses")])
        for r in registers
    }
    return [
        ExportTable.from_schema(
            ORG_CASH_REGISTERS_SCHEMA,
            [
                {
                    "id": r.id,
                    **_ref("project", r.project_id, look.project.get(r.project_id)),
                    "name": r.name,
                    "position": r.position,
                    **_ref("area", r.area_id, look.area.get(r.area_id)),
                    **_ref("money_account", r.money_account_id, money.get(r.money_account_id)),
                    "status": enum_text(r.status),
                    "start_amount": results[r.id].start,
                    "counted_amount": results[r.id].counted,
                    "expenses_amount": results[r.id].expenses,
                    "income_amount": results[r.id].income,
                    "split_basis": r.split_basis,
                    "closed_at": r.closed_at,
                    "protocol_id": r.protocol_id,
                    "version": r.version,
                    **stamps(r),
                }
                for r in registers
            ],
        ),
        ExportTable.from_schema(
            ORG_CASH_LINES_SCHEMA,
            [
                {
                    "id": line.id,
                    **register(line.register_id),
                    "position": line.position,
                    "text": line.text,
                    **_ref(
                        "ledger_account",
                        line.ledger_account_id,
                        ledgers.get(line.ledger_account_id),
                    ),
                    "sphere": enum_text(line.sphere),
                    "tax_key": enum_text(line.tax_key),
                    "amount": line.amount,
                }
                for line in rows[PlanningCashLine]
            ],
        ),
        ExportTable.from_schema(
            ORG_CASH_COUNTS_SCHEMA,
            [
                {
                    "id": count.id,
                    **register(count.register_id),
                    "kind": enum_text(count.kind),
                    "pieces": json_text(count.pieces),
                    "amount": count.amount,
                    "counted_at": count.counted_at,
                    "note": count.note,
                    "client_id": count.client_id,
                    **_ref("created_by", count.created_by_id, look.names.user(count.created_by_id)),
                    **stamps(count),
                }
                for count in rows[PlanningCashCount]
            ],
        ),
        ExportTable.from_schema(
            ORG_CASH_EXPENSES_SCHEMA,
            [
                {
                    "id": expense.id,
                    **register(expense.register_id),
                    "text": expense.text,
                    "amount": expense.amount,
                    "receipt_id": expense.receipt_id,
                    "client_id": expense.client_id,
                    **_ref(
                        "created_by", expense.created_by_id, look.names.user(expense.created_by_id)
                    ),
                    **stamps(expense),
                }
                for expense in rows[PlanningCashExpense]
            ],
        ),
        ExportTable.from_schema(
            ORG_CASH_PEOPLE_SCHEMA,
            [
                {
                    "id": person.id,
                    **register(person.register_id or register_of_count.get(person.count_id)),
                    "count_id": person.count_id,
                    "position": person.position,
                    "membership_id": person.membership_id,
                    "name": person.name,
                }
                for person in rows[PlanningCashPerson]
            ],
        ),
        ExportTable.from_schema(
            ORG_CASH_CONFIRMATIONS_SCHEMA,
            [
                {
                    "id": each.id,
                    **register(each.register_id),
                    "user_id": each.user_id,
                    "name": each.name,
                    "counted": each.counted,
                    "confirmed_at": each.confirmed_at,
                }
                for each in rows[PlanningCashConfirmation]
            ],
        ),
    ]


def _drink_tables(rows: dict[Any, list[Any]], look: _Lookup) -> list[ExportTable]:
    """Builds the drinks of the projects with their deliveries.

    :param rows: Rows of the group by model.
    :param look: Names and parents.
    :return: The tables, not yet in schema order.
    """
    names = {article.id: article.name for article in rows[PlanningDrinkArticle]}
    days = {delivery.id: delivery.delivered_on for delivery in rows[PlanningDrinkDelivery]}
    registers = {register.id: register.name for register in rows[PlanningCashRegister]}
    lines = {line.id: line.text for line in rows[PlanningCashLine]}
    delivered: dict[uuid.UUID, int] = defaultdict(int)
    for item in rows[PlanningDrinkDeliveryItem]:
        delivered[item.article_id] += item.quantity
    figures = [DrinkFigures(a, delivered[a.id]) for a in rows[PlanningDrinkArticle]]
    return [
        ExportTable.from_schema(
            ORG_DRINK_ARTICLES_SCHEMA,
            [
                {
                    "id": a.id,
                    **_ref("project", a.project_id, look.project.get(a.project_id)),
                    "name": a.name,
                    "position": a.position,
                    "container": enum_text(a.container),
                    "portions": a.portions,
                    "price": a.price,
                    "purchase_price": a.purchase_price,
                    "deposit": a.deposit,
                    **_ref("register", a.register_id, registers.get(a.register_id)),
                    **_ref("line", a.line_id, lines.get(a.line_id), "line_text"),
                    **_ref("area", a.area_id, look.area.get(a.area_id)),
                    "delivered": figure.delivered,
                    "returned": a.returned,
                    "leftover": a.leftover,
                    "free": a.free,
                    "broken": a.broken,
                    "used": figure.used,
                    "expected_amount": figure.expected,
                    "cost_amount": figure.cost,
                    "version": a.version,
                    **stamps(a),
                }
                for figure in figures
                for a in (figure.article,)
            ],
        ),
        ExportTable.from_schema(
            ORG_DRINK_DELIVERIES_SCHEMA,
            [
                {
                    "id": d.id,
                    **_ref("project", d.project_id, look.project.get(d.project_id)),
                    "delivered_on": d.delivered_on,
                    "note": d.note,
                    "version": d.version,
                    **stamps(d),
                }
                for d in rows[PlanningDrinkDelivery]
            ],
        ),
        ExportTable.from_schema(
            ORG_DRINK_DELIVERY_ITEMS_SCHEMA,
            [
                {
                    "id": item.id,
                    "delivery_id": item.delivery_id,
                    "delivered_on": days.get(item.delivery_id),
                    **_ref("article", item.article_id, names.get(item.article_id)),
                    "quantity": item.quantity,
                }
                for item in rows[PlanningDrinkDeliveryItem]
            ],
        ),
    ]


def organisation_tables(db: Session, group: Group) -> ModuleTables:
    """Describes everything the organisation stores about a group as tables.

    One query per table, one for the memberships, one for the users the rows name and one call per
    kind of linked object, whatever the amount of data; every query filters by the group.

    :param db: Database session.
    :param group: The group to export.
    :return: The tables of ``TABLE_SCHEMAS`` and the files of the documents and slip pictures.
    """
    rows = {
        model: group_rows(db, model, group, *(getattr(model, name) for name in (*order, "id")))
        if model is not PlanningInfoSheet
        else group_rows(db, model, group, model.project_id)
        for model, order in _ORDER
    }
    user_ids = {
        getattr(row, column)
        for group_rows in rows.values()
        for row in group_rows
        for column in _USER_COLUMNS
        if getattr(row, column, None) is not None
    }
    look = _Lookup(rows, Names(db, group, user_ids))
    files: list[ExportFile] = []
    settings = db.get(PlanningSettings, group.id)
    settings_row = {
        "id": group.id,
        "helper_retention_years": settings.helper_retention_years
        if settings
        else column_default(PlanningSettings, "helper_retention_years"),
        "print_texts": json_text(
            settings.print_texts if settings else column_default(PlanningSettings, "print_texts")
        ),
        "updated_at": settings.updated_at if settings else None,
    }
    tables = [
        *_project_tables(rows, look),
        *_document_tables(rows, look, files),
        *_template_tables(rows, look),
        *_helper_and_shift_tables(rows, look),
        *_plan_tables(db, group, rows, look),
        *_cash_tables(db, rows, look),
        *_drink_tables(rows, look),
        ExportTable.from_schema(ORG_SETTINGS_SCHEMA, [settings_row]),
    ]
    order = {schema.name: index for index, schema in enumerate(TABLE_SCHEMAS)}
    tables.sort(key=lambda table: order[table.name])
    return ModuleTables(tables, files)
