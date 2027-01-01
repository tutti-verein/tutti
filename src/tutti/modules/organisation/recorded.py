# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup, people and the parts of a plan in the change log of the group (#1458).

Projects and tasks keep histories of their own (``history.py``). The rest of a plan (packages,
shifts, checklists …) is recorded while it is flushed, see ``history/recorded.py``. It names no
helpers: who takes a shift or brings a cake is stored as "changed" only, and of contacts and helpers
themselves nothing but that somebody was added, changed or removed. Whoever deletes a project
deletes the events of its parts as well (``service.delete_project``).
"""

from tutti.history.recorded import Part, Recorded, recorded_kind
from tutti.i18n import _l
from tutti.models import (
    PlanningAttachment,
    PlanningBringCategory,
    PlanningBringPledge,
    PlanningBringSlipTemplate,
    PlanningChecklist,
    PlanningChecklistItem,
    PlanningContact,
    PlanningContactLink,
    PlanningFeedback,
    PlanningInfoSheet,
    PlanningMilestone,
    PlanningNote,
    PlanningPackage,
    PlanningPerson,
    PlanningProject,
    PlanningReservation,
    PlanningSettings,
    PlanningShift,
    PlanningShiftArea,
    PlanningShiftAssignment,
    PlanningShiftDay,
    PlanningShiftRole,
    PlanningTemplate,
    PlanningTemplateChecklist,
    PlanningTemplateDependency,
    PlanningTemplateMilestone,
    PlanningTemplatePackage,
    PlanningTemplateTask,
)
from tutti.modules.organisation.access import FEEDBACK, HELPERS, TEMPLATES, WRITE
from tutti.modules.organisation.feedback import (
    CATEGORY_LABELS,
    IMPORTANCE_LABELS,
    PHASE_LABELS,
    STATUS_LABELS,
)
from tutti.modules.organisation.service import PROJECT_KIND, PROJECT_KIND_LABELS
from tutti.modules.organisation.shifts import DAY_KIND_LABELS

SETUP_KIND = "organisation.setup"
PEOPLE_KIND = "organisation.person"
PART_KIND = "organisation.part"
# Of its own: who may plan does not see what others gave back (``feedback.may_see``)
FEEDBACK_KIND = "organisation.feedback"

SETUP_TABLES = (
    Recorded(
        PlanningSettings,
        SETUP_KIND,
        "settings",
        _l("Einstellungen"),
        {
            "helper_retention_years": _l("Löschvorschlag nach Jahren ohne Anfrage und Einsatz"),
            "print_texts": _l("Druckvorlagen"),
        },
        only_updates=True,
    ),
    Recorded(
        PlanningTemplate,
        SETUP_KIND,
        "template",
        _l("Projektvorlage"),
        {
            "name": _l("Name"),
            "kind": _l("Art"),
            "description": _l("Beschreibung"),
            "location": _l("Ort"),
            "event_days": _l("Veranstaltungstage"),
            "starts_offset": _l("Beginn (Tage)"),
            "ends_offset": _l("Ende (Tage)"),
            "lead_role": _l("Leitung"),
            "extras": _l("Inhalt"),
            "packages": _l("Arbeitspakete"),
            "tasks": _l("Aufgaben"),
            "milestones": _l("Meilensteine"),
            "checklists": _l("Checklisten"),
        },
        name="name",
        path="/organisation/templates/{id}",
        quiet=frozenset({"lead_role"}),
        labels={"kind": PROJECT_KIND_LABELS},
        parts=(
            Part(PlanningTemplatePackage, "template_id", "packages"),
            Part(PlanningTemplateTask, "template_id", "tasks"),
            Part(PlanningTemplateDependency, "template_id", "tasks"),
            Part(PlanningTemplateMilestone, "template_id", "milestones"),
            Part(PlanningTemplateChecklist, "template_id", "checklists"),
        ),
    ),
    Recorded(
        PlanningBringSlipTemplate,
        SETUP_KIND,
        "slip_template",
        _l("Zettelvorlage"),
        {
            "name": _l("Name"),
            "title": _l("Überschrift"),
            "body": _l("Text"),
            "image_name": _l("Bild"),
            "ingredients": _l("Zutaten zum Ankreuzen"),
        },
        name="name",
        path="/organisation/print-templates/slips/{id}",
        quiet=frozenset({"image_name"}),
    ),
)
PEOPLE_TABLES = (
    Recorded(
        PlanningContact,
        PEOPLE_KIND,
        "contact",
        _l("Kontakt"),
        {
            "name": _l("Name"),
            "company": _l("Firma oder Behörde"),
            "phone": _l("Telefon"),
            "email": _l("E-Mail"),
            "note": _l("Notiz"),
        },
        name="name",
        path="/organisation/contacts/{id}",
        personal=True,
    ),
    Recorded(
        PlanningPerson,
        PEOPLE_KIND,
        "helper",
        _l("Helfer"),
        {
            "first_name": _l("Name"),
            "last_name": _l("Name"),
            "phone": _l("Telefon"),
            "email": _l("E-Mail"),
            "circle": _l("Kreis"),
            "affiliation": _l("Zuordnung"),
            "note": _l("Notiz"),
            "register_person_id": _l("Person in der Mitgliederkartei"),
            "archived": _l("Archiviert"),
        },
        name=("first_name", "last_name"),
        path="/organisation/helpers/{id}",
        personal=True,
    ),
)


def _part(
    model: type,
    key: str,
    label: object,
    fields: dict[str, object],
    path: str = "",
    kind: str = PART_KIND,
    **more: object,
) -> Recorded:
    """Describes a table whose rows are a part of a project.

    :param model: The model, with ``project_id``.
    :param key: Stored type.
    :param label: What a row is.
    :param fields: Recorded columns with their labels.
    :param path: Page of a row below ``/organisation``.
    :param kind: Kind of the events.
    :param more: Further fields of ``Recorded``.
    :return: The description; what comes with a new project is no change of its own.
    """
    return Recorded(
        model,
        kind,
        key,
        label,
        fields,
        path=f"/organisation{path}" if path else "",
        keeps={"project_id": PROJECT_KIND},
        new_with="project_id",
        belongs_to=("project_id", PlanningProject.name),
        **more,  # type: ignore[arg-type]
    )


PART_TABLES = (
    _part(
        PlanningPackage,
        "package",
        _l("Arbeitspaket"),
        {
            "name": _l("Name"),
            "description": _l("Beschreibung"),
            "assignee_membership_id": _l("Zuständig"),
            "assignee_name": _l("Zuständig"),
            "assignee_role": _l("Zuständig"),
            "starts_on": _l("Beginn"),
            "ends_on": _l("Ende"),
        },
        "/projects/{project_id}",
        name="name",
        quiet=frozenset({"assignee_name", "assignee_role"}),
    ),
    _part(
        PlanningMilestone,
        "milestone",
        _l("Meilenstein"),
        {
            "name": _l("Name"),
            "due_on": _l("Tag"),
            "due_time": _l("Uhrzeit"),
            "reached_on": _l("Erreicht am"),
            "package_id": _l("Arbeitspaket"),
        },
        "/milestones/{id}/edit",
        name="name",
    ),
    _part(
        PlanningShiftDay,
        "shift_day",
        _l("Tag im Schichtplan"),
        {
            "day": _l("Datum"),
            "kind": _l("Art"),
            "title": _l("Titel"),
        },
        "/projects/{project_id}/shifts/setup",
        name="title",
        labels={"kind": DAY_KIND_LABELS},
    ),
    _part(
        PlanningShiftArea,
        "shift_area",
        _l("Bereich im Schichtplan"),
        {
            "name": _l("Name"),
            "color": _l("Farbe"),
            "location": _l("Ort"),
            "hint": _l("Hinweis für den Infozettel"),
            "roles": _l("Dienste"),
        },
        "/projects/{project_id}/shifts/setup",
        name="name",
        quiet=frozenset({"color", "hint"}),
        parts=(Part(PlanningShiftRole, "area_id", "roles"),),
    ),
    _part(
        PlanningShift,
        "shift",
        _l("Schicht"),
        {
            "label": _l("Bezeichnung"),
            "day_id": _l("Tag"),
            "area_id": _l("Bereich"),
            "starts_at": _l("Beginn"),
            "ends_at": _l("Ende"),
            "until_close": _l("bis Schluss (ohne feste Uhrzeit)"),
            "needed": _l("Benötigte Helfer"),
            "assignments": _l("Einteilung"),
        },
        "/shifts/{id}/edit",
        name="label",
        parts=(Part(PlanningShiftAssignment, "shift_id", "assignments"),),
    ),
    _part(
        PlanningBringCategory,
        "bring_category",
        _l("Kategorie der Mitbringliste"),
        {
            "name": _l("Name"),
            "day_id": _l("Tag"),
            "needed": _l("Bedarf (Stück)"),
            "slip_template_id": _l("Zettelvorlage"),
            "drop_off_place": _l("Abgabeort"),
            "drop_off_from": _l("Abgabe ab"),
            "pledges": _l("Zusagen"),
        },
        "/bring-categories/{id}",
        name="name",
        parts=(Part(PlanningBringPledge, "category_id", "pledges", frozenset({"slip_numbers"})),),
    ),
    _part(
        PlanningReservation,
        "reservation",
        _l("Reservierung"),
        {
            "quantity": _l("Menge"),
            "starts_on": _l("Von"),
            "ends_on": _l("Bis"),
            "note": _l("Notiz"),
        },
        "/reservations/{id}/edit",
        quiet=frozenset({"note"}),
    ),
    _part(
        PlanningChecklist,
        "checklist",
        _l("Checkliste"),
        {
            "name": _l("Name"),
            "package_id": _l("Arbeitspaket"),
            "items": _l("Punkte"),
        },
        "/checklists/{id}",
        name="name",
        parts=(
            Part(
                PlanningChecklistItem,
                "checklist_id",
                "items",
                frozenset({"checked_at", "checked_by_id"}),
            ),
        ),
    ),
    _part(
        PlanningNote,
        "note",
        _l("Notiz"),
        {
            "title": _l("Titel"),
            "body": _l("Text"),
            "noted_on": _l("Datum"),
            "package_id": _l("Arbeitspaket"),
        },
        "/notes/{id}/edit",
        name="title",
        quiet=frozenset({"body"}),
    ),
    _part(
        PlanningContactLink,
        "contact_link",
        _l("Kontakt im Projekt"),
        {"role": _l("Funktion")},
        "/projects/{project_id}",
        quiet=frozenset({"role"}),
    ),
    # Only that it came or went. Photos of feedback and receipts of a cash register have readers of
    # their own (``documents.visible_to``) and add nothing
    _part(
        PlanningAttachment,
        "attachment",
        _l("Foto oder Dokument"),
        {"title": _l("Titel")},
        "/projects/{project_id}",
        quiet=frozenset({"title"}),
        leaves_out=("feedback_id", "cash_register_id"),
    ),
    _part(
        PlanningInfoSheet,
        "info_sheet",
        _l("Infozettel"),
        {
            "intro": _l("Texte"),
            "plan_note": _l("Texte"),
            "work_note": _l("Texte"),
            "closing": _l("Texte"),
            "contact_name": _l("Kontakt"),
            "contact_phone": _l("Kontakt"),
            "image_id": _l("Bild"),
            "show_setup_days": _l("Abschnitte"),
            "show_team": _l("Abschnitte"),
            "show_pledges": _l("Abschnitte"),
            "show_tentative": _l("Abschnitte"),
        },
        "/projects/{project_id}/info-sheet",
        quiet=frozenset(
            {
                "intro",
                "plan_note",
                "work_note",
                "closing",
                "contact_name",
                "contact_phone",
                "show_setup_days",
                "show_team",
                "show_pledges",
                "show_tentative",
            }
        ),
        only_updates=True,
    ),
)
FEEDBACK_TABLE = _part(
    PlanningFeedback,
    "feedback",
    _l("Rückmeldung"),
    {
        "body": _l("Text"),
        "category": _l("Kategorie"),
        "importance": _l("Wichtigkeit"),
        "status": _l("Status"),
        "phase": _l("Phase"),
    },
    "/projects/{project_id}/feedback",
    FEEDBACK_KIND,
    quiet=frozenset({"body"}),
    labels={
        "category": CATEGORY_LABELS,
        "importance": IMPORTANCE_LABELS,
        "status": STATUS_LABELS,
        "phase": PHASE_LABELS,
    },
)
RECORDED = (*SETUP_TABLES, *PEOPLE_TABLES, *PART_TABLES, FEEDBACK_TABLE)
RECORDED_KINDS = (
    recorded_kind(FEEDBACK_KIND, _l("Rückmeldung"), FEEDBACK, (FEEDBACK_TABLE,)),
    recorded_kind(PART_KIND, _l("Teil eines Projekts"), WRITE, PART_TABLES),
    recorded_kind(PEOPLE_KIND, _l("Helfer oder Kontakt"), HELPERS, PEOPLE_TABLES),
    recorded_kind(SETUP_KIND, _l("Einrichtung"), TEMPLATES, SETUP_TABLES),
)
