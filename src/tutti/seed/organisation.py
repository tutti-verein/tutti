# SPDX-License-Identifier: AGPL-3.0-or-later
"""Demo data of the module Organisation (#442): projects with packages, tasks and milestones.

Beispielstadt plans its summer festival: an event a few weeks ahead with three work packages,
tasks in every status, a member and a helper without an account as responsible people, times on a
quarter of an hour (opening, shift change), a dependency and last year's festival as the project
it was copied from. This year's festival also has an overdue and a dropped task and notes of the
responsible members, so "Meine Aufgaben" and "Offene Aufgaben" (#444) show every state, and
milestones in every state (#445): an overdue one waiting for an overdue task, a reached one, one
waiting through a chain of tasks and a task that begins before the task it waits for ends.
The festival also has checklists (#447): a packing list at the package "Auf- und Abbau", partly
ticked off, and the run of the first festival day with times, members and helpers, one item ticked
off by the second member, so "Meine Aufgaben" shows open and ticked items.
Notes, documents and contacts (#449): last year's festival has a review, a closing note, the
statement of account as PDF and its contacts; this year's festival has notes at the project and at
a package, the permit as PDF at its task, a photo of the site and the contacts copied from last
year plus a new one. The phone numbers and addresses are invented.
The schedule (#446) of this year's festival shows bars over several weeks: most tasks have a first
and a due day, the package "Auf- und Abbau" has a period set by hand, one task has no day at all
and the printing begins before the booklet it waits for is done (a violated dependency).
Templates (#448): last year's festival is saved as template "Sommerfest" with functions instead of
persons (Vorsitz, Getränkewart, …), and this year's festival names it as origin, so the template
page, the preview with suggested persons and "Nächstes Mal planen" have data. "Frühjahrskonzert"
is a template written by hand that no project was made from yet.
The card index of helpers (#542) holds invented people of every circle (Aktiv, Passiv, Extern), a
member taken over, an archived person and one not asked for years (the deletion hint); last
year's festival has their answers, this year's festival a request list in every state with
shifts, wishes and notes, so the column "Vorjahr" and the filters have data.
The shift plan (#541) of this year's festival covers set-up, the three festival days and
tear-down in five areas (Kasse, Ausschank, Grill, Kuchen und Kaffee, Spülen) with responsible
people, first and last, people assigned firmly and "vorläufig", one with an own time, a
placeholder for the Brassband Musterhausen, open places, an overlap, a person in a shift who was
never asked and promises that differ from the plan, so the grid, the figures, the person view,
the request list and "Meine Aufgaben" of the member taken over show every state.
The tasks ticked off carry the day they were finished on, so the start page and the statistics
(#450) show finished tasks over several months next to overdue ones and coming milestones.

The list to bring (#544): last year's festival has cakes and salads on its first day with their
pledges; this year's festival has cakes still missing (firm and unsure pledges, hints such as
"glutenfrei" and "für Kinder", a name not in the card index and a pledge of a person deleted
since), salads matching last year's, cakes with a surplus on the last day and finger food without
a target, so the list, a category, "Vorjahr", the print and the project page show every state.
Material and setlists (#453): this year's festival reserves the big drum, the tuba (in repair, so
the project page shows the hint) and 20 metres of loudspeaker cable for the festival days, has the
checklist "Material" made from them and links the setlist "Jahreskonzert"; issuing the drum in
that period is refused, so the warning on the loan form and the section "Vorgemerkt" of the item
show too.
Exampleton (#576) gets the same plan in English: every text lives in ``TEXTS`` as a German and an
English version, the code picks one with ``say(group)``, so the logic exists once. The names of
people and firms stay invented, the dates follow the same rules.
Musterhausen has a project without an event day still in draft and a cancelled trip. Everything
is written through the service, so checks and history apply as in the app.
"""

import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.config import Settings
from tutti.history.actor import ACTOR_KEY, set_actor
from tutti.models import (
    AttachmentKind,
    Group,
    InventoryItem,
    Membership,
    PlanningBringCategory,
    PlanningPackage,
    PlanningPerson,
    PlanningProject,
    PlanningRequest,
    PlanningShift,
    PlanningShiftDay,
    PlanningTask,
    ProjectKind,
    ProjectStatus,
    RequestStatus,
    Setlist,
    ShiftDayKind,
    ShiftRoleKind,
    TaskPriority,
    TaskStatus,
    User,
)
from tutti.modules.organisation.blueprint import (
    Blueprint,
    ChecklistPlan,
    ItemPlan,
    MilestonePlan,
    PackagePlan,
    TaskPlan,
    read_project,
)
from tutti.modules.organisation.bring import (
    CategoryValues,
    PledgeValues,
    add_pledge,
    create_category,
)
from tutti.modules.organisation.checklists import (
    ChecklistValues,
    ItemValues,
    checklists,
    create_checklist,
    items,
    set_item_checked,
)
from tutti.modules.organisation.contacts import (
    ContactValues,
    copy_links,
    create_contact,
    link_contact,
)
from tutti.modules.organisation.documents import add_document
from tutti.modules.organisation.helpers import (
    Asker,
    PersonValues,
    RequestValues,
    add_members,
    add_requests,
    create_person,
    delete_person,
    set_circles,
    take_over_previous,
    update_request,
)
from tutti.modules.organisation.notes import NoteValues, create_note, set_review
from tutti.modules.organisation.plan_templates import (
    create_template,
    people_of,
    save_as_template,
)
from tutti.modules.organisation.service import (
    DependencyKind,
    DependencyRef,
    MilestoneValues,
    PackageValues,
    Person,
    ProjectValues,
    TaskValues,
    add_dependency,
    add_task_note,
    create_milestone,
    create_package,
    create_project,
    create_task,
    set_milestone_reached,
    set_task_status,
)
from tutti.modules.organisation.shifts import (
    AreaValues,
    AssignmentValues,
    DayValues,
    RoleValues,
    ShiftValues,
    add_assignment,
    create_area,
    create_day,
    create_role,
    create_shift,
)
from tutti.modules.organisation.tasks import person_key
from tutti.seed.language import english
from tutti.seed.samples import letter_pdf, photo_jpeg, receipt_pdf

# Group that plans the summer festival; the other one gets a project without an event
FESTIVAL_GROUP = "beispielstadt"
# Functions given to the persons of last year's festival in the template, in order of appearance
FESTIVAL_ROLES = ("Vorsitz", "Getränkewart", "Kassier", "Schriftführung", "Jugendleitung")
# The same functions in the English group
FESTIVAL_ROLES_EN = ("Chair", "Drinks manager", "Treasurer", "Secretary", "Youth leader")

# Texts of the festival plan: key -> (German, English). Index with ``english(group)``.
TEXTS: dict[str, tuple[str, str]] = {
    # Project, packages, people
    "fest_now": ("Sommerfest Beispielstadt", "Summer Fair Exampleton"),
    "fest_prev": ("Sommerfest (Vorjahr)", "Summer Fair (last year)"),
    "fest_desc": (
        "Drei Tage Fest auf dem Festplatz, vom Bieranstich am ersten Abend bis zum Frühschoppen "
        "am letzten Tag.",
        "Three days of fair on the fairground, from the keg tapping on the first evening to the "
        "brunch session on the last day.",
    ),
    "fest_place": ("Festplatz Beispielstadt", "Exampleton fairground"),
    "pkg_drinks": ("Getränke", "Drinks"),
    "pkg_food": ("Essen", "Food"),
    "pkg_setup": ("Auf- und Abbau", "Set-up and tear-down"),
    "erika": ("Erika Beispiel", "Erica Example"),
    "youth": ("Jugendgruppe", "Youth band"),
    "printer": ("Druckerei Muster", "Sample Print Shop"),
    # Tasks and milestones
    "t_permit": ("Ausschank bei der Gemeinde anmelden", "Register the bar with the town council"),
    "t_order": ("Getränke beim Getränkehandel bestellen", "Order drinks from the wholesaler"),
    "t_grill": ("Grillgut und Salate planen", "Plan barbecue and salads"),
    "t_grill_desc": (
        "Mengen vom Vorjahr als Anhalt, dazu ein vegetarisches Gericht.",
        "Use last year's quantities as a guide, plus one vegetarian dish.",
    ),
    "t_tent": ("Zelt und Bierbänke aufbauen", "Set up tent and beer benches"),
    "t_shift": ("Schichtwechsel am Ausschank", "Shift change at the bar"),
    "t_posters": ("Plakate aufhängen", "Put up posters"),
    "m_opening": ("Eröffnung mit Fassanstich", "Opening with the keg tapping"),
    "m_ordered": ("Alle Getränke bestellt", "All drinks ordered"),
    "t_cash": ("Wechselgeld für die Kasse besorgen", "Get change for the cash desk"),
    "t_helperlist": (
        "Helferliste für den Ausschank schreiben",
        "Write the helper list for the bar",
    ),
    "t_helperlist_desc": (
        "Zwei Schichten am Samstag, eine am Sonntag.",
        "Two shifts on Saturday, one on Sunday.",
    ),
    "t_fireworks": ("Feuerwerk anfragen", "Ask about fireworks"),
    "note_order": (
        "Angebot vom Getränkehandel liegt vor, Leergut-Abholung klären.",
        "The wholesaler's offer has arrived, clarify the pick-up of empties.",
    ),
    "note_helperlist": (
        "Zwölf Zusagen, für Sonntag fehlen noch zwei.",
        "Twelve confirmed, two still missing for Sunday.",
    ),
    "note_cash": (
        "Bitte bis Freitag, die Bank hat samstags zu.",
        "Please by Friday, the bank is closed on Saturdays.",
    ),
    "t_siteplan": ("Lageplan bei der Gemeinde einreichen", "Submit the site plan to the town"),
    "m_siteplan": ("Lageplan genehmigt", "Site plan approved"),
    "m_programme": ("Programm steht", "Programme fixed"),
    "t_booklet": ("Programmheft gestalten", "Design the programme booklet"),
    "t_printing": (
        "Plakate und Programmheft drucken lassen",
        "Have posters and programme booklet printed",
    ),
    "m_posters": ("Plakate gedruckt", "Posters printed"),
    # Checklists
    "cl_packing": ("Packliste", "Packing list"),
    "pk_1": ("Zeltplanen und Heringe", "Tent canvas and pegs"),
    "pk_2": ("Bierbänke (20 Garnituren)", "Beer benches (20 sets)"),
    "pk_3": ("Kabeltrommeln und Verteiler", "Cable reels and power strips"),
    "pk_4": ("Wechselgeldkasse", "Cash box with change"),
    "pk_5": ("Erste-Hilfe-Kasten", "First-aid kit"),
    "pk_6": ("Notenständer und Klammern", "Music stands and clips"),
    "cl_run": ("Ablauf am Festtag", "Running order of the fair day"),
    "run_1": ("Aufbau Ausschank", "Set up the bar"),
    "run_2": ("Soundcheck Bühne", "Stage sound check"),
    "run_3": ("Einlass und Kasse öffnen", "Doors and cash desk open"),
    "run_4": ("Fassanstich", "Keg tapping"),
    "run_5": ("Kinderprogramm", "Children's programme"),
    "run_6": ("Kassensturz", "Cash count"),
    # Contacts
    "c_drinks_name": ("Erik Muster", "Eric Sample"),
    "c_drinks_company": ("Getränke Muster GmbH", "Sample Drinks Ltd"),
    "c_drinks_note": (
        "Liefert Kühlwagen mit, Leergut am Montag nach dem Fest.",
        "Brings a refrigerated truck, empties on the Monday after the fair.",
    ),
    "c_tent": ("Zeltverleih Beispiel", "Example Tent Hire"),
    "c_office_name": ("Frau Beispiel", "Mrs Example"),
    "c_office_company": ("Ordnungsamt Beispielstadt", "Exampleton Licensing Office"),
    "c_office_note": (
        "Antrag spätestens acht Wochen vor dem Fest.",
        "Application at the latest eight weeks before the fair.",
    ),
    "c_butcher": ("Metzgerei Musterhausen", "Sampletown Butcher"),
    # Records of last year
    "review": (
        "# Was gut lief\n"
        "Aufbau am Freitag mit der Jugendgruppe, alles stand um 18 Uhr.\n\n"
        "Der Frühschoppen war voll, die Bierbänke haben knapp gereicht.\n\n"
        "# Was wir ändern\n"
        "Getränke eine Woche früher bestellen, das Alkoholfreie war am Sonntag aus.\n\n"
        "Zweite Kasse am Ausschank, die Schlange war zu lang.",
        "# What went well\n"
        "Set-up on Friday with the youth band, everything stood by 6 pm.\n\n"
        "The brunch session was full, the beer benches only just sufficed.\n\n"
        "# What we change\n"
        "Order drinks a week earlier, the soft drinks ran out on Sunday.\n\n"
        "A second cash desk at the bar, the queue was too long.",
    ),
    "closing_title": ("Abschlussbesprechung", "Wrap-up meeting"),
    "closing_body": (
        "Überschuss geht in die Jugendkasse. Zelt fürs nächste Jahr schon reserviert.",
        "The surplus goes to the youth fund. Tent already booked for next year.",
    ),
    "letter_footer": ("Beispieldaten, kein echtes Schreiben", "Sample data, not a real letter"),
    "doc_supplier": ("Getränke Muster GmbH", "Sample Drinks Ltd"),
    "doc_line_1": ("Bier, 12 Fässer", "Beer, 12 kegs"),
    "doc_line_2": ("Alkoholfreie Getränke", "Soft drinks"),
    "doc_amount_1": ("1.080,00 €", "1,080.00 €"),
    "doc_amount_2": ("310,00 €", "310.00 €"),
    "doc_file": ("getraenke-abrechnung.pdf", "drinks-statement.pdf"),
    "doc_title": ("Abrechnung Getränke", "Drinks statement"),
    "link_drinks": ("Liefert Getränke", "Supplies drinks"),
    "link_tent": ("Festzelt", "Fair tent"),
    "link_office": ("Genehmigung Ausschank", "Bar licence"),
    # Records of this year
    "meeting_title": ("Vorstandssitzung", "Board meeting"),
    "meeting_body": (
        "# Beschlüsse\n"
        "Eintritt bleibt frei, Spendenbox am Eingang.\n\n"
        "# Offen\n"
        "Wer übernimmt die Kinderbetreuung am Samstag?",
        "# Decisions\n"
        "Admission stays free, donation box at the entrance.\n\n"
        "# Open\n"
        "Who takes over the childcare on Saturday?",
    ),
    "call_title": ("Telefonat mit dem Getränkehändler", "Call with the drinks wholesaler"),
    "call_body": (
        "Kühlwagen kommt Freitag 9 Uhr, Leergut wird Montag abgeholt.",
        "The refrigerated truck arrives Friday 9 am, empties are collected on Monday.",
    ),
    "permit_sender": ("Ordnungsamt Beispielstadt", "Exampleton Licensing Office"),
    "permit_title": (
        "Genehmigung vorübergehender Gaststättenbetrieb",
        "Permit for temporary catering",
    ),
    "permit_line_1": (
        "Ausschank auf dem Festplatz Beispielstadt an beiden Festtagen.",
        "Bar service on the Exampleton fairground on both days of the fair.",
    ),
    "permit_line_2": (
        "Sperrstunde 24 Uhr, Jugendschutz beachten.",
        "Closing time midnight, observe the youth protection rules.",
    ),
    "permit_file": ("genehmigung-ausschank.pdf", "bar-permit.pdf"),
    "permit_doc_title": ("Genehmigung Ausschank", "Bar permit"),
    "photo_label": ("Festplatz", "Fairground"),
    "photo_file": ("festplatz.jpg", "fairground.jpg"),
    "photo_title": ("Festplatz vom Vorjahr", "Fairground last year"),
    "link_butcher": ("Grillgut", "Barbecue meat"),
    # Templates
    "tmpl_fair": ("Sommerfest", "Summer Fair"),
    "tmpl_spring": ("Frühjahrskonzert", "Spring Concert"),
    "tmpl_spring_desc": (
        "Konzert in der Stadthalle mit Bewirtung in der Pause.",
        "Concert in the town hall with refreshments in the interval.",
    ),
    "tmpl_spring_place": ("Stadthalle", "Town hall"),
    "tmpl_helper": ("Helfer", "Helper"),
    "tmpl_conductor": ("Dirigent", "Conductor"),
    "tmpl_pkg_ads": ("Werbung", "Advertising"),
    "tmpl_pkg_break": ("Bewirtung", "Refreshments"),
    "tmpl_t_hall": ("Stadthalle reservieren", "Book the town hall"),
    "tmpl_t_prog": ("Programm festlegen", "Fix the programme"),
    "tmpl_t_posters": ("Plakate drucken lassen", "Have posters printed"),
    "tmpl_t_press": ("Pressetext an die Zeitung", "Press release to the newspaper"),
    "tmpl_t_drinks": ("Getränke für die Pause bestellen", "Order drinks for the interval"),
    "tmpl_m_presale": ("Vorverkauf startet", "Advance sales start"),
    "tmpl_cl_run": ("Ablauf Konzerttag", "Running order of the concert day"),
    "tmpl_i_chairs": ("Stühle stellen", "Set up the chairs"),
    "tmpl_i_doors": ("Einlass", "Doors open"),
    "tmpl_i_cash": ("Kasse zählen", "Count the cash"),
    # Shift plan
    "area_cash": ("Kasse", "Cash desk"),
    "area_bar": ("Ausschank", "Bar"),
    "area_grill": ("Grill", "Grill"),
    "area_cake": ("Kuchen und Kaffee", "Cakes and coffee"),
    "area_wash": ("Spülen", "Washing up"),
    "day_1": ("Bieranstich", "Keg tapping"),
    "day_2": ("Festabend", "Fair evening"),
    "day_3": ("Frühschoppen", "Brunch session"),
    "day_setup_label": ("Zelt", "Tent"),
    "shift_tent": ("Zelt aufbauen", "Put up the tent"),
    "placeholder_band": ("Brassband Musterhausen", "Musterhausen Brass Band"),
    "role_keys": ("Schlüssel", "Keys"),
    "role_bar_lead": ("Thekenchef", "Head of bar"),
    "role_wash_last": ("Spülküche abschließen", "Lock up the dish room"),
    "person_spontaneous": ("Spontan", "Spontaneous"),
    # Helpers and bring list
    "circle_active": ("Aktiv", "Active"),
    "circle_passive": ("Passiv", "Passive"),
    "circle_external": ("Extern", "External"),
    "wish_bar": ("Gern am Ausschank", "Happy to work the bar"),
    "note_tap": ("Bringt Zapfanlage mit", "Brings the tap system"),
    "note_cake_or_coffee": ("Kuchen oder Kaffeedienst?", "Cake or coffee duty?"),
    "note_holiday": ("Im Urlaub", "On holiday"),
    "cat_cakes": ("Kuchen", "Cakes"),
    "cat_salads": ("Salat", "Salads"),
    "cat_finger": ("Fingerfood", "Finger food"),
    "day_fair": ("Festtag", "Fair day"),
    "neighbour": ("Frau Beispiel von nebenan", "Mrs Example from next door"),
    "v_tray_cake": ("Blechkuchen", "Tray bake"),
    "v_pasta": ("Nudelsalat", "Pasta salad"),
    "v_potato": ("Kartoffelsalat", "Potato salad"),
    "v_coleslaw": ("Krautsalat", "Coleslaw"),
    "v_crumble": ("Streuselkuchen", "Crumble cake"),
    "v_brioche": ("Hefezopf", "Sweet braided loaf"),
    "v_skewers": ("Käsespieße", "Cheese skewers"),
    "h_vegetarian": ("vegetarisch", "vegetarian"),
    "leaving_last": ("Wegzug", "Mover"),
    "leaving_first": ("Paula", "Paula"),
    "forgotten_last": ("Vergessen", "Forgotten"),
    "retired_last": ("Ruhestand", "Retired"),
    # Material and setlists
    "bass_drum_note": ("für den Umzug am Sonntag", "for the parade on Sunday"),
}
# Invented helpers in the English group, same order and meaning as ``HELPERS``
HELPERS_EN = (
    ("Hannah", "Helpful", "Active", "Clarinet section", "555 0100 101", None),
    ("Jonas", "Tapman", "Active", "Tuba section", "555 0100 102", "Holds the bar licence"),
    ("Greta", "Cakepan", "Passive", "Parents' council", None, "Bakes two trays every year"),
    ("Otto", "Grillmaster", "Passive", "Friends of the band", "555 0100 104", None),
    ("Lena", "Neighbour", "External", "Fairground neighbourhood", "555 0100 105", None),
    ("Paul", "Friend", "External", "Friend of Jonas Tapman", None, "Saturdays only"),
    ("Clara", "Cashier", "Active", "Cash team", "555 0100 107", None),
)
# The pledges of cakes in the English group, same order and meaning as ``CAKES``
CAKES_EN = (
    (0, "Cheesecake", 2, None, False),
    (2, "Apple tray bake", 2, None, False),
    (2, "Chocolate-cheese cake", 1, "gluten-free", False),
    (3, "Chocolate cake", 1, "for children", False),
    (4, "Strawberry tart", 1, "lactose-free", True),
    (None, "Marble cake", 1, None, False),
    (6, "Carrot cake", 1, "vegan", True),
)


def say(group: Group) -> Callable[[str], str]:
    """Picks the texts of the festival plan in the language of the group.

    :param group: The group.
    :return: A function that returns the text for a key of ``TEXTS``.
    :raises KeyError: For a key that ``TEXTS`` does not hold.
    """
    index = int(english(group))
    return lambda key: TEXTS[key][index]


def festival_roles(group: Group) -> tuple[str, ...]:
    """Gives the functions of the festival template in the language of the group.

    :param group: The group.
    :return: ``FESTIVAL_ROLES`` or ``FESTIVAL_ROLES_EN``.
    """
    return FESTIVAL_ROLES_EN if english(group) else FESTIVAL_ROLES


def _member(members: list[tuple[Membership, User]], index: int) -> Person:
    """Picks a member as responsible person, or nobody when there are too few.

    :param members: Memberships and users of the group.
    :param index: Position in the list.
    :return: The person.
    """
    if index < len(members):
        return Person(membership_id=members[index][0].id)
    return Person()


def _festival(
    db: Session,
    group: Group,
    members: list[tuple[Membership, User]],
    day: date,
    origin: PlanningProject | None = None,
) -> PlanningProject:
    """Writes the summer festival of one year with its packages, tasks and milestones.

    :param db: Database session.
    :param group: The group.
    :param members: Memberships and users of the group.
    :param day: First day of the festival.
    :param origin: Project of the year before, for this year's festival.
    :return: The project.
    """
    t = say(group)
    done = day < today()
    project = create_project(
        db,
        group,
        ProjectValues(
            name=t("fest_now") if origin is not None else t("fest_prev"),
            kind=ProjectKind.EVENT,
            description=t("fest_desc"),
            location=t("fest_place"),
            starts_on=day - timedelta(days=90),
            ends_on=day + timedelta(days=14),
            event_starts_on=day,
            event_ends_on=day + timedelta(days=2),
            status=ProjectStatus.DONE if done else ProjectStatus.PLANNING,
            lead=_member(members, 0),
            closed_on=day + timedelta(days=14) if done else None,
        ),
    )
    project.origin_project_id = origin.id if origin is not None else None
    drinks = create_package(
        db, group, project, PackageValues(name=t("pkg_drinks"), assignee=_member(members, 1))
    )
    food = create_package(
        db, group, project, PackageValues(name=t("pkg_food"), assignee=Person(name=t("erika")))
    )
    # Set by hand, so the schedule (#446) shows a package that outlasts its only task (Abbau)
    setup = create_package(
        db,
        group,
        project,
        PackageValues(
            name=t("pkg_setup"),
            starts_on=day - timedelta(days=1),
            ends_on=day + timedelta(days=2),
        ),
    )
    permit = create_task(
        db,
        group,
        project,
        TaskValues(
            title=t("t_permit"),
            assignee=_member(members, 0),
            starts_on=day - timedelta(days=80),
            due_on=day - timedelta(days=60),
            priority=TaskPriority.HIGH,
        ),
    )
    order = create_task(
        db,
        group,
        project,
        TaskValues(
            title=t("t_order"),
            package_id=drinks.id,
            assignee=_member(members, 1),
            starts_on=day - timedelta(days=30),
            due_on=day - timedelta(days=14),
        ),
    )
    add_dependency(db, order, predecessor_task=permit)
    create_task(
        db,
        group,
        project,
        TaskValues(
            title=t("t_grill"),
            package_id=food.id,
            assignee=Person(name=t("erika")),
            description=t("t_grill_desc"),
            starts_on=day - timedelta(days=21),
            due_on=day - timedelta(days=7),
        ),
    )
    create_task(
        db,
        group,
        project,
        TaskValues(
            title=t("t_tent"),
            package_id=setup.id,
            assignee=_member(members, 2),
            starts_on=day - timedelta(days=1),
            start_time=time(17, 0),
            due_on=day - timedelta(days=1),
            due_time=time(20, 30),
        ),
    )
    create_task(
        db,
        group,
        project,
        TaskValues(
            title=t("t_shift"),
            package_id=drinks.id,
            assignee=_member(members, 3),
            starts_on=day,
            start_time=time(18, 45),
            due_on=day,
            due_time=time(19, 0),
            priority=TaskPriority.LOW,
        ),
    )
    flyer = create_task(
        db,
        group,
        project,
        TaskValues(title=t("t_posters"), assignee=Person(name=t("youth"))),
    )
    opening = create_milestone(
        db,
        group,
        project,
        MilestoneValues(name=t("m_opening"), due_on=day, due_time=time(14, 0)),
    )
    drinks_ordered = create_milestone(
        db,
        group,
        project,
        MilestoneValues(
            name=t("m_ordered"),
            due_on=day - timedelta(days=14),
            package_id=drinks.id,
            depends_on=(DependencyRef(DependencyKind.TASK, order.id),),
        ),
    )
    if done:
        for task in (permit, order, flyer):
            set_task_status(db, task, TaskStatus.DONE, None)
            _done_on(task, task.due_on or day - timedelta(days=3))
        set_milestone_reached(db, opening, day)
        set_milestone_reached(db, drinks_ordered, day - timedelta(days=15))
    else:
        set_task_status(db, permit, TaskStatus.DONE, None)
        _done_on(permit, day - timedelta(days=62))
        set_task_status(db, order, TaskStatus.IN_PROGRESS, None)
        _this_years_extras(db, group, project, members, drinks.id, order)
        _checklists(db, group, project, members, setup.id)
    return project


def _done_on(task: PlanningTask, day: date) -> None:
    """Dates back the moment a task was ticked off, so the chart of finished tasks (#450) spreads
    over the months instead of showing everything in the month the seed ran.

    :param task: A task the service has just set to done.
    :param day: Local day it was finished on, in the evening.
    """
    task.completed_at = datetime.combine(day, time(19, 0)).astimezone()


def _checklists(
    db: Session,
    group: Group,
    project: PlanningProject,
    members: list[tuple[Membership, User]],
    setup_id: uuid.UUID,
) -> None:
    """Adds the packing list and the run of the festival day (#447).

    The packing list hangs at the package "Auf- und Abbau" with two items ticked off; the run of
    the day has times on a quarter of an hour and responsible members and helpers; the second
    member has three items in both lists, one of them ticked off by themselves.

    :param db: Database session.
    :param group: The group.
    :param project: This year's festival.
    :param members: Memberships and users of the group.
    :param setup_id: Id of the package "Auf- und Abbau" ("Set-up and tear-down").
    """
    t = say(group)
    packing = create_checklist(
        db,
        group,
        project,
        ChecklistValues(name=t("cl_packing"), package_id=setup_id),
        [
            ItemValues(title=t("pk_1"), assignee=_member(members, 2)),
            ItemValues(title=t("pk_2"), assignee=_member(members, 2)),
            ItemValues(title=t("pk_3")),
            ItemValues(title=t("pk_4"), assignee=_member(members, 1)),
            ItemValues(title=t("pk_5")),
            ItemValues(title=t("pk_6"), assignee=Person(name=t("youth"))),
        ],
    )
    for item in items(db, packing)[:2]:
        set_item_checked(db, item, True, members[2][1] if len(members) > 2 else None)
    run = create_checklist(
        db,
        group,
        project,
        ChecklistValues(name=t("cl_run")),
        [
            ItemValues(title=t("run_1"), at_time=time(10, 0), assignee=_member(members, 1)),
            ItemValues(title=t("run_2"), at_time=time(12, 30), assignee=_member(members, 3)),
            ItemValues(title=t("run_3"), at_time=time(13, 30)),
            ItemValues(title=t("run_4"), at_time=time(14, 0), assignee=_member(members, 0)),
            ItemValues(title=t("run_5"), at_time=time(15, 0), assignee=Person(name=t("erika"))),
            ItemValues(title=t("run_6"), at_time=time(22, 45), assignee=_member(members, 1)),
        ],
    )
    if len(members) > 1:
        set_item_checked(db, items(db, run)[0], True, members[1][1])


def _this_years_extras(
    db: Session,
    group: Group,
    project: PlanningProject,
    members: list[tuple[Membership, User]],
    drinks_id: uuid.UUID,
    order: PlanningTask,
) -> None:
    """Adds what only this year's festival shows (#444): an overdue task, one dropped and notes.

    The second member gets several tasks, so "Meine Aufgaben" and its tile show open, overdue and
    running ones; the notes are written in the name of the responsible member and of the lead.

    :param db: Database session.
    :param group: The group.
    :param project: This year's festival.
    :param members: Memberships and users of the group.
    :param drinks_id: Id of the package "Getränke" ("Drinks").
    :param order: The running task "Getränke bestellen" ("Order drinks").
    """
    t = say(group)
    cash = create_task(
        db,
        group,
        project,
        TaskValues(
            title=t("t_cash"),
            package_id=drinks_id,
            assignee=_member(members, 1),
            starts_on=today() - timedelta(days=10),
            due_on=today() - timedelta(days=3),
            priority=TaskPriority.HIGH,
        ),
    )
    helpers = create_task(
        db,
        group,
        project,
        TaskValues(
            title=t("t_helperlist"),
            package_id=drinks_id,
            assignee=_member(members, 1),
            starts_on=today() - timedelta(days=4),
            due_on=today() + timedelta(days=10),
            description=t("t_helperlist_desc"),
        ),
    )
    set_task_status(db, helpers, TaskStatus.IN_PROGRESS, None)
    fireworks = create_task(
        db, group, project, TaskValues(title=t("t_fireworks"), assignee=_member(members, 0))
    )
    set_task_status(db, fireworks, TaskStatus.DROPPED, None)
    _this_years_milestones(db, group, project, members)
    with _acting_as(db, members, 1):
        add_task_note(db, order, t("note_order"))
        add_task_note(db, helpers, t("note_helperlist"))
    with _acting_as(db, members, 0):
        add_task_note(db, cash, t("note_cash"))


def _this_years_milestones(
    db: Session, group: Group, project: PlanningProject, members: list[tuple[Membership, User]]
) -> None:
    """Adds milestones in every state and dependencies with a date hint (#445).

    "Lageplan genehmigt" is overdue and waits for an overdue task, "Programm steht" is reached,
    "Plakate gedruckt" waits for printing, which waits for the programme booklet that is due only
    after printing begins, so the task shows the hint.

    :param db: Database session.
    :param group: The group.
    :param project: This year's festival.
    :param members: Memberships and users of the group.
    """
    t = say(group)
    site_plan = create_task(
        db,
        group,
        project,
        TaskValues(
            title=t("t_siteplan"),
            assignee=_member(members, 0),
            starts_on=today() - timedelta(days=20),
            due_on=today() - timedelta(days=6),
        ),
    )
    create_milestone(
        db,
        group,
        project,
        MilestoneValues(
            name=t("m_siteplan"),
            due_on=today() - timedelta(days=2),
            depends_on=(DependencyRef(DependencyKind.TASK, site_plan.id),),
        ),
    )
    programme = create_milestone(
        db,
        group,
        project,
        MilestoneValues(name=t("m_programme"), due_on=today() - timedelta(days=10)),
    )
    set_milestone_reached(db, programme, today() - timedelta(days=9))
    booklet = create_task(
        db,
        group,
        project,
        TaskValues(
            title=t("t_booklet"),
            assignee=_member(members, 2),
            starts_on=today() - timedelta(days=8),
            due_on=today() + timedelta(days=8),
            depends_on=(DependencyRef(DependencyKind.MILESTONE, programme.id),),
        ),
    )
    printing = create_task(
        db,
        group,
        project,
        TaskValues(
            title=t("t_printing"),
            assignee=Person(name=t("printer")),
            starts_on=today() + timedelta(days=5),
            due_on=today() + timedelta(days=12),
            depends_on=(DependencyRef(DependencyKind.TASK, booklet.id),),
        ),
    )
    create_milestone(
        db,
        group,
        project,
        MilestoneValues(
            name=t("m_posters"),
            due_on=today() + timedelta(days=14),
            depends_on=(DependencyRef(DependencyKind.TASK, printing.id),),
        ),
    )


def _user(members: list[tuple[Membership, User]], index: int) -> User | None:
    """Picks the user of a member as author, or nobody when there are too few.

    :param members: Memberships and users of the group.
    :param index: Position in the list.
    :return: The user or ``None``.
    """
    return members[index][1] if index < len(members) else None


def _festival_contacts(db: Session, group: Group) -> dict[str, uuid.UUID]:
    """Adds the invented contacts of the festival to the group.

    :param db: Database session.
    :param group: The group.
    :return: Id of each contact by a short key.
    """
    t = say(group)
    values = {
        "drinks": ContactValues(
            name=t("c_drinks_name"),
            company=t("c_drinks_company"),
            phone="0123 4567890",
            email="orders@sample-drinks.example"
            if english(group)
            else "bestellung@getraenke-muster.example",
            note=t("c_drinks_note"),
        ),
        "tent": ContactValues(
            name=t("c_tent"),
            phone="0123 9876543",
            email="info@example-tent-hire.example"
            if english(group)
            else "info@zeltverleih-beispiel.example",
        ),
        "office": ContactValues(
            name=t("c_office_name"),
            company=t("c_office_company"),
            phone="0123 111222",
            note=t("c_office_note"),
        ),
        "butcher": ContactValues(
            name=t("c_butcher"), phone="0123 333444", email="butcher@sample.example"
        ),
    }
    return {key: create_contact(db, group, value).id for key, value in values.items()}


def _last_years_records(
    db: Session,
    settings: Settings,
    group: Group,
    project: PlanningProject,
    members: list[tuple[Membership, User]],
    contacts: dict[str, uuid.UUID],
) -> None:
    """Gives last year's festival its review, a closing note, the statement and its contacts.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param group: The group.
    :param project: Last year's festival, closed.
    :param members: Memberships and users of the group.
    :param contacts: Ids of the contacts by key.
    """
    t = say(group)
    set_review(db, project, t("review"), _user(members, 0))
    create_note(
        db,
        group,
        project,
        NoteValues(
            title=t("closing_title"),
            body=t("closing_body"),
            noted_on=(project.closed_on or today()) - timedelta(days=3),
        ),
        _user(members, 0),
    )
    add_document(
        db,
        settings,
        project,
        AttachmentKind.DOCUMENT,
        receipt_pdf(
            t("doc_supplier"),
            "2026-0815",
            [
                (t("doc_line_1"), t("doc_amount_1")),
                (t("doc_line_2"), t("doc_amount_2")),
            ],
            title="Invoice" if english(group) else "Rechnung",
            footer="Sample data, not a real invoice"
            if english(group)
            else "Beispieldaten, keine echte Rechnung",
        ),
        t("doc_file"),
        title=t("doc_title"),
        check_quota=False,
    )
    link_contact(db, group, project, contacts["drinks"], t("link_drinks"))
    link_contact(db, group, project, contacts["tent"], t("link_tent"))
    link_contact(db, group, project, contacts["office"], t("link_office"))


def _this_years_records(
    db: Session,
    settings: Settings,
    group: Group,
    project: PlanningProject,
    origin: PlanningProject,
    members: list[tuple[Membership, User]],
    contacts: dict[str, uuid.UUID],
) -> None:
    """Gives this year's festival notes, the permit at its task, a photo and the contacts.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param group: The group.
    :param project: This year's festival.
    :param origin: Last year's festival, whose contacts are copied.
    :param members: Memberships and users of the group.
    :param contacts: Ids of the contacts by key.
    """
    t = say(group)
    drinks = db.scalar(
        select(PlanningPackage).where(
            PlanningPackage.project_id == project.id, PlanningPackage.name == t("pkg_drinks")
        )
    )
    permit = db.scalar(
        select(PlanningTask).where(
            PlanningTask.project_id == project.id,
            PlanningTask.title == t("t_permit"),
        )
    )
    create_note(
        db,
        group,
        project,
        NoteValues(
            title=t("meeting_title"),
            body=t("meeting_body"),
            noted_on=today() - timedelta(days=12),
        ),
        _user(members, 0),
    )
    create_note(
        db,
        group,
        project,
        NoteValues(
            title=t("call_title"),
            body=t("call_body"),
            noted_on=today() - timedelta(days=4),
            package_id=drinks.id if drinks else None,
        ),
        _user(members, 1),
    )
    add_document(
        db,
        settings,
        project,
        AttachmentKind.DOCUMENT,
        letter_pdf(
            t("permit_sender"),
            t("permit_title"),
            [t("permit_line_1"), t("permit_line_2")],
            t("letter_footer"),
        ),
        t("permit_file"),
        title=t("permit_doc_title"),
        task_id=permit.id if permit else None,
        check_quota=False,
    )
    add_document(
        db,
        settings,
        project,
        AttachmentKind.PHOTO,
        photo_jpeg(t("photo_label"), (110, 160, 90)),
        t("photo_file"),
        title=t("photo_title"),
        check_quota=False,
    )
    copy_links(db, origin, project)
    link_contact(db, group, project, contacts["butcher"], t("link_butcher"))


def _club_clothing_records(
    db: Session, group: Group, project: PlanningProject, members: list[tuple[Membership, User]]
) -> None:
    """Gives Musterhausen's clothing project a note and a contact without phone or email.

    :param db: Database session.
    :param group: The group.
    :param project: The project "Neue Konzertkleidung".
    :param members: Memberships and users of the group.
    """
    shop = create_contact(db, group, ContactValues(name="Kleiderhaus Muster", company="Muster KG"))
    link_contact(db, group, project, shop.id, "Angebot Konzertkleidung")
    create_note(
        db,
        group,
        project,
        NoteValues(title="Größen sammeln", body="Liste bis Monatsende im Probenraum aushängen."),
        _user(members, 0),
    )


@contextmanager
def _acting_as(db: Session, members: list[tuple[Membership, User]], index: int) -> Iterator[None]:
    """Writes the history of the block in the name of a member, as a request of theirs would.

    :param db: Database session.
    :param members: Memberships and users of the group.
    :param index: Position of the member; without one the history stays without a name.
    :return: A context manager without value.
    """
    saved = db.info.get(ACTOR_KEY)
    if index < len(members):
        set_actor(db, members[index][1])
    try:
        yield
    finally:
        if saved is None:
            db.info.pop(ACTOR_KEY, None)
        else:
            db.info[ACTOR_KEY] = saved


def _templates(
    db: Session, group: Group, origin: PlanningProject, current: PlanningProject
) -> None:
    """Writes the two templates of the festival group (#448).

    :param db: Database session.
    :param group: The group.
    :param origin: Last year's festival, saved as template "Sommerfest".
    :param current: This year's festival, planned from that template.
    """
    t = say(group)
    functions = festival_roles(group)
    people = people_of(read_project(db, origin))
    roles = {
        key: functions[index] if index < len(functions) else t("tmpl_helper")
        for index, (key, _name, _role) in enumerate(people)
    }
    festival = save_as_template(
        db, group, origin, t("tmpl_fair"), roles, lead_role=functions[0], write_back=True
    )
    # This year's festival came from the template, so its entries carry the same functions
    current.origin_template_id = festival.id
    current.lead_role = functions[0]
    for model in (PlanningPackage, PlanningTask):
        for row in db.scalars(select(model).where(model.project_id == current.id)):
            row.assignee_role = roles.get(person_key(row.assignee_membership_id, row.assignee_name))
    for checklist in checklists(db, current):
        for item in items(db, checklist):
            item.assignee_role = roles.get(
                person_key(item.assignee_membership_id, item.assignee_name)
            )
    chair, drinks_role, cashier, secretary, youth = functions
    create_template(
        db,
        group,
        Blueprint(
            name=t("tmpl_spring"),
            description=t("tmpl_spring_desc"),
            location=t("tmpl_spring_place"),
            event_days=1,
            starts=-120,
            ends=14,
            lead_role=chair,
            packages=[
                PackagePlan(key="werbung", name=t("tmpl_pkg_ads"), role=secretary),
                PackagePlan(key="pause", name=t("tmpl_pkg_break"), role=drinks_role),
            ],
            tasks=[
                TaskPlan(key="saal", title=t("tmpl_t_hall"), role=chair, due=-110),
                TaskPlan(key="programm", title=t("tmpl_t_prog"), role=t("tmpl_conductor"), due=-70),
                TaskPlan(
                    key="plakate",
                    title=t("tmpl_t_posters"),
                    package="werbung",
                    role=secretary,
                    starts=-35,
                    due=-28,
                    depends_on=["programm"],
                ),
                TaskPlan(
                    key="presse",
                    title=t("tmpl_t_press"),
                    package="werbung",
                    role=secretary,
                    due=-10,
                    due_time=time(12, 0),
                ),
                TaskPlan(
                    key="getraenke",
                    title=t("tmpl_t_drinks"),
                    package="pause",
                    role=drinks_role,
                    due=-7,
                ),
            ],
            milestones=[
                MilestonePlan(key="vorverkauf", name=t("tmpl_m_presale"), due=-30),
            ],
            checklists=[
                ChecklistPlan(
                    key="ablauf",
                    name=t("tmpl_cl_run"),
                    items=[
                        ItemPlan(title=t("tmpl_i_chairs"), role=youth, at_time=time(16, 0)),
                        ItemPlan(title=t("tmpl_i_doors"), role=cashier, at_time=time(19, 0)),
                        ItemPlan(title=t("tmpl_i_cash"), role=cashier),
                    ],
                )
            ],
        ),
    )


# Invented helpers (#542): first name, last name, circle, affiliation, phone, note
HELPERS = (
    ("Hanna", "Hilfreich", "Aktiv", "Register Klarinette", "0151 0000101", None),
    ("Jonas", "Zapfmann", "Aktiv", "Register Tuba", "0151 0000102", "Hat den Schankschein"),
    ("Greta", "Kuchenblech", "Passiv", "Elternbeirat", None, "Backt jedes Jahr zwei Bleche"),
    ("Otto", "Grillmeister", "Passiv", "Förderverein", "0151 0000104", None),
    ("Lena", "Nachbar", "Extern", "Nachbarschaft Festplatz", "0151 0000105", None),
    ("Paul", "Freund", "Extern", "Freund von Jonas Zapfmann", None, "Nur samstags"),
    ("Clara", "Kasse", "Aktiv", "Kassenteam", "0151 0000107", None),
)


def _helpers(
    db: Session,
    group: Group,
    origin: PlanningProject,
    current: PlanningProject,
    members: list[tuple[Membership, User]],
) -> list[PlanningPerson]:
    """Fills the card index and the request lists of both festivals (#542).

    :param db: Database session.
    :param group: The group.
    :param origin: Last year's festival.
    :param current: This year's festival.
    :param members: Memberships and users of the group.
    :return: The people of ``HELPERS``, then the member taken over (if there is one).
    """
    t = say(group)
    helpers_data = HELPERS_EN if english(group) else HELPERS
    if english(group):
        # The circles are a list of the group, the preset is German
        set_circles(db, group, (t("circle_active"), t("circle_passive"), t("circle_external")))
    people = [
        create_person(
            db,
            group,
            PersonValues(
                first_name=first,
                last_name=last,
                circle=circle,
                affiliation=affiliation,
                phone=phone,
                email=f"{first.lower()}.{last.lower()}@example.org" if phone else None,
                note=note,
            ),
        )
        for first, last, circle, affiliation, phone, note in helpers_data
    ]
    # A member taken over from the group, whose name follows the display name
    if len(members) > 2:
        people += add_members(db, group, [members[2][0].id], t("circle_active"))
    # An archived person and one entered years ago and never asked (deletion hint)
    create_person(
        db,
        group,
        PersonValues(
            first_name="Rita",
            last_name=t("retired_last"),
            circle=t("circle_passive"),
            archived=True,
        ),
    )
    forgotten = create_person(
        db,
        group,
        PersonValues(
            first_name="Fritz", last_name=t("forgotten_last"), circle=t("circle_external")
        ),
    )
    forgotten.created_at = forgotten.created_at - timedelta(days=4 * 365)
    asker = Asker(members[0][0].id, members[0][1].display_name) if members else None
    answers = (
        RequestStatus.YES,
        RequestStatus.YES,
        RequestStatus.NO,
        RequestStatus.YES,
        RequestStatus.ASKED,
        RequestStatus.YES,
        RequestStatus.NO,
    )
    last_year = add_requests(db, group, origin, [person.id for person in people[:7]], asker=asker)
    for request, answer in zip(last_year, answers, strict=True):
        update_request(
            db,
            group,
            request,
            RequestValues(
                status=answer,
                shifts=2 if answer == RequestStatus.YES else None,
                requested_on=origin.event_starts_on - timedelta(days=40)
                if origin.event_starts_on
                else None,
            ),
            asker,
        )
    take_over_previous(db, group, current)
    add_requests(db, group, current, [person.id for person in people[7:]])
    rows = {
        row.person_id: row
        for row in db.scalars(
            select(PlanningRequest).where(PlanningRequest.project_id == current.id)
        )
    }
    changes = (
        (0, RequestValues(status=RequestStatus.YES, shifts=3, wishes=t("wish_bar"))),
        (1, RequestValues(status=RequestStatus.YES, shifts=2, note=t("note_tap"))),
        (2, RequestValues(status=RequestStatus.ASKED, note=t("note_cake_or_coffee"))),
        (3, RequestValues(status=RequestStatus.NO, note=t("note_holiday"))),
        (4, RequestValues(status=RequestStatus.ASKED)),
    )
    for index, values in changes:
        if people[index].id in rows:
            update_request(db, group, rows[people[index].id], values, asker)
    return people


def _shift_plan(
    db: Session,
    group: Group,
    project: PlanningProject,
    people: list[PlanningPerson],
) -> None:
    """Writes the shift plan of this year's festival (#541).

    :param db: Database session.
    :param group: The group.
    :param project: This year's festival, with its event days set.
    :param people: People of the card index from ``_helpers``; the member taken over last.
    """
    t = say(group)
    first = project.event_starts_on or today()
    setup = create_day(
        db,
        group,
        project,
        DayValues(first - timedelta(days=1), ShiftDayKind.SETUP, t("day_setup_label")),
    )
    titles = (t("day_1"), t("day_2"), t("day_3"))
    days = [
        create_day(
            db, group, project, DayValues(first + timedelta(days=n), ShiftDayKind.EVENT, title)
        )
        for n, title in enumerate(titles)
    ]
    teardown = create_day(
        db, group, project, DayValues(first + timedelta(days=3), ShiftDayKind.TEARDOWN)
    )
    # Areas by a language-neutral key, so the shifts below read the same in every language
    names = (
        ("cash", "blau"),
        ("bar", "orange"),
        ("grill", None),
        ("cake", "gruen"),
        ("wash", "akzent"),
    )
    areas = {
        key: create_area(db, group, project, AreaValues(t(f"area_{key}"), color=color))
        for key, color in names
    }

    def shift(
        area: str, day: PlanningShiftDay, start: int, end: int | None, needed: int
    ) -> PlanningShift:
        """Adds a shift; ``end`` ``None`` lasts until closing.

        :param area: Key of the area.
        :param day: The day.
        :param start: Hour of the start.
        :param end: Hour of the end.
        :param needed: Places needed.
        :return: The shift.
        """
        return create_shift(
            db,
            group,
            project,
            ShiftValues(
                areas[area].id,
                day.id,
                time(start),
                time(end) if end is not None else None,
                end is None,
                needed,
            ),
        )

    tent = create_shift(
        db,
        group,
        project,
        ShiftValues(areas["bar"].id, setup.id, time(9), time(17), needed=6, label=t("shift_tent")),
    )
    grid: dict[tuple[str, int], PlanningShift] = {}
    for number, day in enumerate(days):
        evening = number < 2
        start = 17 if evening else 10
        grid[("cash", number)] = shift("cash", day, start, start + 3, 2)
        grid[("cash", number + 10)] = shift("cash", day, start + 3, None, 2)
        grid[("bar", number)] = shift("bar", day, start, start + 3, 3)
        grid[("bar", number + 10)] = shift("bar", day, start + 3, None, 3)
        grid[("grill", number)] = shift("grill", day, start, start + 4, 2)
        if not evening:
            grid[("Kuchen", number)] = shift("cake", day, 13, 17, 2)
        grid[("wash", number)] = shift("wash", day, start + 1, start + 5, 1)
    clearing = shift("wash", teardown, 10, 14, 4)

    def put(target: PlanningShift, values: AssignmentValues) -> None:
        """Fills a place.

        :param target: The shift.
        :param values: Person or placeholder.
        """
        add_assignment(db, group, target, values)

    hanna, jonas, greta, _otto, lena, paul, clara = people[:7]
    member = people[7] if len(people) > 7 else None
    put(tent, AssignmentValues(person_id=jonas.id))
    put(tent, AssignmentValues(person_id=paul.id, tentative=True))
    put(grid[("cash", 0)], AssignmentValues(person_id=hanna.id))
    put(grid[("cash", 0)], AssignmentValues(person_id=clara.id))
    put(grid[("bar", 0)], AssignmentValues(person_id=jonas.id))
    put(grid[("bar", 10)], AssignmentValues(person_id=jonas.id))
    put(grid[("cash", 1)], AssignmentValues(person_id=clara.id))
    put(grid[("bar", 1)], AssignmentValues(person_id=hanna.id))
    put(grid[("bar", 1)], AssignmentValues(person_id=jonas.id))
    put(
        grid[("wash", 1)],
        AssignmentValues(person_id=lena.id, starts_at=time(18), ends_at=time(20), tentative=True),
    )
    put(grid[("Kuchen", 2)], AssignmentValues(person_id=greta.id, tentative=True))
    put(grid[("bar", 2)], AssignmentValues(placeholder=t("placeholder_band"), places=3))
    put(grid[("cash", 2)], AssignmentValues(person_id=clara.id))
    if member is not None:
        put(tent, AssignmentValues(person_id=member.id))
        put(grid[("grill", 1)], AssignmentValues(person_id=member.id))
        # Overlaps with the grill of the same evening, the person view warns
        put(
            grid[("cash", 1)],
            AssignmentValues(person_id=member.id, starts_at=time(19), ends_at=time(20)),
        )
    # In a shift but never asked for the festival
    spontaneous = create_person(
        db,
        group,
        PersonValues(
            first_name="Ida", last_name=t("person_spontaneous"), circle=t("circle_external")
        ),
    )
    put(clearing, AssignmentValues(person_id=spontaneous.id))
    for day in [setup, *days, teardown]:
        create_role(
            db,
            group,
            project,
            RoleValues(day.id, ShiftRoleKind.FIRST, person_id=jonas.id, role=t("role_keys")),
        )
    for day in days:
        create_role(
            db,
            group,
            project,
            RoleValues(
                day.id,
                ShiftRoleKind.LEAD,
                areas["bar"].id,
                person_id=jonas.id,
                role=t("role_bar_lead"),
            ),
        )
        create_role(
            db,
            group,
            project,
            RoleValues(day.id, ShiftRoleKind.LEAD, areas["cash"].id, person_id=clara.id),
        )
        create_role(
            db,
            group,
            project,
            RoleValues(day.id, ShiftRoleKind.LAST, areas["wash"].id, role=t("role_wash_last")),
        )


# Pledges of cakes: index into the people of ``_helpers`` (``None`` for a name not in the card
# index), sort, number, hint, unsure
CAKES = (
    (0, "Käsekuchen", 2, None, False),
    (2, "Apfelkuchen vom Blech", 2, None, False),
    (2, "Zupfkuchen", 1, "glutenfrei", False),
    (3, "Schokoladenkuchen", 1, "für Kinder", False),
    (4, "Erdbeertorte", 1, "laktosefrei", True),
    (None, "Marmorkuchen", 1, None, False),
    (6, "Rüblikuchen", 1, "vegan", True),
)


def _bring_list(
    db: Session,
    group: Group,
    origin: PlanningProject,
    current: PlanningProject,
    people: list[PlanningPerson],
) -> None:
    """Writes the lists to bring of last year's and this year's festival (#544).

    :param db: Database session.
    :param group: The group.
    :param origin: Last year's festival; gets a day of its own for its list.
    :param current: This year's festival, its days written by ``_shift_plan``.
    :param people: People of the card index from ``_helpers``.
    """
    from tutti.modules.organisation.shifts import days as plan_days

    t = say(group)
    cake_data = CAKES_EN if english(group) else CAKES

    def pledge(
        category: PlanningBringCategory,
        index: int | None,
        variety: str,
        quantity: int,
        hint: str | None,
        tentative: bool,
    ) -> None:
        """Adds a pledge of a person of the card index or of a name.

        :param category: The category.
        :param index: Index into ``people``, ``None`` for a name not in the card index.
        :param variety: Sort.
        :param quantity: Pieces.
        :param hint: Hint or ``None``.
        :param tentative: "unsicher".
        """
        add_pledge(
            db,
            group,
            category,
            PledgeValues(
                person_id=people[index].id if index is not None else None,
                name=t("neighbour") if index is None else None,
                variety=variety,
                quantity=quantity,
                hint=hint,
                tentative=tentative,
            ),
        )

    first_day = origin.event_starts_on or today()
    old_day = create_day(db, group, origin, DayValues(first_day, ShiftDayKind.EVENT, t("day_fair")))
    old_cakes = create_category(db, group, origin, CategoryValues(old_day.id, t("cat_cakes"), 30))
    old_salads = create_category(db, group, origin, CategoryValues(old_day.id, t("cat_salads"), 10))
    for index in range(7):
        pledge(old_cakes, index, t("v_tray_cake"), 4 if index < 6 else 10, None, False)
    for index in (1, 3, 5):
        pledge(old_salads, index, t("v_pasta"), 3, None, False)

    days = plan_days(db, current)
    event_days = [day for day in days if day.kind == ShiftDayKind.EVENT]
    if len(event_days) < 3:
        return
    cakes = create_category(
        db, group, current, CategoryValues(event_days[0].id, t("cat_cakes"), 30)
    )
    salads = create_category(
        db, group, current, CategoryValues(event_days[0].id, t("cat_salads"), 10)
    )
    for index, variety, quantity, hint, tentative in cake_data:
        pledge(cakes, index, variety, quantity, hint, tentative)
    pledge(salads, 1, t("v_potato"), 4, None, False)
    pledge(salads, 5, t("v_pasta"), 3, t("h_vegetarian"), False)
    pledge(salads, 0, t("v_coleslaw"), 3, None, False)
    # A person who pledged and was deleted since: the pledge counts as "Person gelöscht"
    leaving = create_person(
        db,
        group,
        PersonValues(
            first_name=t("leaving_first"), last_name=t("leaving_last"), circle=t("circle_external")
        ),
    )
    add_pledge(
        db,
        group,
        cakes,
        PledgeValues(person_id=leaving.id, variety=t("v_crumble"), quantity=1),
    )
    delete_person(db, leaving)
    last_cakes = create_category(
        db, group, current, CategoryValues(event_days[2].id, t("cat_cakes"), 12)
    )
    for index in (0, 2, 3, 6):
        pledge(last_cakes, index, t("v_brioche"), 4, None, False)
    finger_food = create_category(
        db, group, current, CategoryValues(event_days[2].id, t("cat_finger"), 0)
    )
    pledge(finger_food, 4, t("v_skewers"), 2, t("h_vegetarian"), False)


def _material_and_setlists(
    db: Session, group: Group, current: PlanningProject, members: list[tuple[Membership, User]]
) -> None:
    """Reserves items for this year's festival and links a setlist to it (#453).

    :param db: Database session.
    :param group: The group, with inventory and score archive seeded before.
    :param current: This year's festival.
    :param members: Memberships and users; the first one reserves, with the rights of the board.
    """
    # Imported here: the services of the links import the module registry
    from tutti.access import GroupContext
    from tutti.modules import all_permissions
    from tutti.modules.organisation.module_links import (
        ReservationValues,
        add_reference,
        create_reservation,
        material_checklist,
    )

    if not members or current.event_starts_on is None:
        return
    # The demo members hold only their level; the seed plans as the board would, with every right.
    # Built here, not loaded: loading a context may write, and the seed must stay one transaction
    membership, user = members[0]
    ctx = GroupContext(
        group=group,
        user=user,
        membership=membership,
        permissions=frozenset(each.key for each in all_permissions()),
    )
    first = current.event_starts_on - timedelta(days=1)
    last = current.event_ends_on or current.event_starts_on
    t = say(group)
    # Names of the items in the German and the English inventory: name -> (pieces, is the drum)
    wanted = {
        "Große Trommel": (1, True),
        "Bass drum": (1, True),
        "Tuba": (1, False),
        "Lautsprecherkabel": (20, False),
        "Speaker cable": (20, False),
    }
    items = db.execute(
        select(InventoryItem.id, InventoryItem.name).where(
            InventoryItem.group_id == group.id, InventoryItem.name.in_(list(wanted))
        )
    ).all()
    for item_id, name in sorted(items, key=lambda row: row.name):
        quantity, is_drum = wanted[name]
        note = t("bass_drum_note") if is_drum else None
        create_reservation(
            db,
            ctx,
            current,
            ReservationValues("inventar.item", item_id, first, last, quantity, note),
        )
    if items:
        material_checklist(db, ctx, current)
    setlist = db.scalar(
        select(Setlist).where(
            Setlist.group_id == group.id, Setlist.name.in_(("Jahreskonzert", "Annual Concert"))
        )
    )
    if setlist is not None:
        add_reference(db, ctx, current, "noten.setlist", setlist.id)


def seed_organisation(
    db: Session, settings: Settings, group: Group, members: list[tuple[Membership, User]]
) -> None:
    """Writes the demo projects of one group; the caller commits.

    :param db: Database session.
    :param settings: Settings naming the file store, for the documents.
    :param group: The group, with the module ``organisation`` switched on.
    :param members: Memberships and users of the group.
    """
    if group.slug == FESTIVAL_GROUP or english(group):
        festival_day = today() + timedelta(days=45)
        last_year = festival_day - timedelta(days=364)
        origin = _festival(db, group, members, last_year)
        current = _festival(db, group, members, festival_day, origin)
        contacts = _festival_contacts(db, group)
        _last_years_records(db, settings, group, origin, members, contacts)
        _this_years_records(db, settings, group, current, origin, members, contacts)
        _templates(db, group, origin, current)
        people = _helpers(db, group, origin, current, members)
        _shift_plan(db, group, current, people)
        _bring_list(db, group, origin, current, people)
        _material_and_setlists(db, group, current, members)
        return
    project = create_project(
        db,
        group,
        ProjectValues(
            name="Neue Konzertkleidung",
            kind=ProjectKind.PROJECT,
            description="Angebote einholen, Proben anprobieren, Bestellung bis zum Herbstkonzert.",
            starts_on=today(),
            ends_on=today() + timedelta(days=120),
            status=ProjectStatus.DRAFT,
            lead=_member(members, 0),
        ),
    )
    create_task(
        db,
        group,
        project,
        TaskValues(
            title="Drei Angebote einholen",
            assignee=_member(members, 1),
            due_on=today() + timedelta(days=30),
        ),
    )
    _club_clothing_records(db, group, project, members)
    # A cancelled trip, so the list shows its filter for closed projects (#443)
    create_project(
        db,
        group,
        ProjectValues(
            name="Vereinsausflug an den See",
            kind=ProjectKind.EVENT,
            location="Musterhausen, Bootsanleger",
            event_starts_on=today() - timedelta(days=10),
            status=ProjectStatus.CANCELLED,
            closed_on=today() - timedelta(days=20),
            lead=Person(name="Max Muster"),
        ),
    )
