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
the request list and "Meine Aufgaben" of the member taken over show every state. The festival
evening is a full day (#606): three more areas (Einlass, Parkplatz, Bühnentechnik) and a crew of
about thirty more people, so the PDF shows a day of eight areas and about forty helpers on one A4
sheet. A small serenade on the first festival day (#1182) has one shift with a helper of the
festival bar, so the person view names an overlap with another project. Open places and people not
asked yet (no request, or a request still "offen") are on several days, so the working copy of
the print (#614) shows red and yellow marks.
The tasks ticked off carry the day they were finished on, so the start page and the statistics
(#450) show finished tasks over several months next to overdue ones and coming milestones.

The list to bring (#544): last year's festival has cakes and salads on its first day with their
pledges; this year's festival has cakes still missing (firm and unsure pledges, hints such as
"glutenfrei" and "für Kinder", a name not in the card index and a pledge of a person deleted
since), salads matching last year's, cakes with a surplus on the last day and finger food without
a target, so the list, a category, "Vorjahr", the print and the project page show every state.
Info sheets (#607): Kasse, Ausschank and Grill name their place and a hint, the other areas use
the place of the project; this year's festival has its own texts, a contact with phone number and
its photo, last year's keeps the default texts of the group.
Slips of the list to bring (#608): the group has the example "Kuchen" with its drawing and a
template "Salat"; cakes and salads of both festivals use them with a place and a time to hand in,
finger food has none. Last year's slips were all printed, so its pledges carry their numbers;
this year's cakes of the first day were printed once before two more pledges came in, so the
print page shows numbered pledges next to ones still without a number.
Material and setlists (#453): this year's festival reserves the big drum, the tuba (in repair, so
the project page shows the hint) and 20 metres of loudspeaker cable for the festival days, has the
checklist "Material" made from them and links the setlist "Jahreskonzert"; issuing the drum in
that period is refused, so the warning on the loan form and the section "Vorgemerkt" of the item
show too.
Exampleton (#576) gets the same plan in English: every text lives in ``TEXTS`` as a German and an
English version, the code picks one with ``say(group)``, so the logic exists once. The names of
people and firms stay invented, the dates follow the same rules.
Feedback (#620): last year's festival has entries noted before, during and after its days in every
category, importance and status, linked to a work package and a task, two merged into others, one
with a photo and one already taken into the template "Sommerfest" as a new task ("aus Feedback");
this year's festival has two entries noted while planning, one at a shift of the set-up day.
The second member of the festival group has a calendar subscription with every kind of every
module (#604), so the page "Kalender-Abo" shows a link made, fetched and its choice.
Musterhausen has a project without an event day still in draft and a cancelled trip. Everything
is written through the service, so checks and history apply as in the app.
"""

import secrets
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.calendar_feed.service import TOKEN_BYTES, all_kinds, hash_token
from tutti.clock import today
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.history.actor import ACTOR_KEY, set_actor
from tutti.i18n import reset_language, set_language
from tutti.models import (
    AttachmentKind,
    CalendarFeed,
    FeedbackCategory,
    FeedbackImportance,
    FeedbackStatus,
    Group,
    InventoryItem,
    Membership,
    PlanningAttachment,
    PlanningBringCategory,
    PlanningFeedback,
    PlanningPackage,
    PlanningPerson,
    PlanningProject,
    PlanningRequest,
    PlanningShift,
    PlanningShiftArea,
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
from tutti.models.base import utc_now
from tutti.modules.organisation import bring_slips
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
    categories,
    create_category,
    pledges,
    update_category,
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
from tutti.modules.organisation.feedback import (
    ChangeKind,
    FeedbackChange,
    TemplateChange,
    add_feedback_photo,
    apply_template_change,
    create_feedback,
    merge_feedback,
    update_feedback,
)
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
from tutti.modules.organisation.info_sheets import SheetValues, save_sheet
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
from tutti.modules.organisation.slip_drawings import salad_png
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
    # A second project on the first festival day (#1182)
    "serenade": ("Ständchen im Stadtpark", "Serenade in the Park"),
    "serenade_place": ("Musikpavillon", "Bandstand"),
    "area_chairs": ("Stühle und Technik", "Chairs and sound"),
    "area_cash": ("Kasse", "Cash desk"),
    "area_bar": ("Ausschank", "Bar"),
    "area_grill": ("Grill", "Grill"),
    "area_cake": ("Kuchen und Kaffee", "Cakes and coffee"),
    "area_wash": ("Spülen", "Washing up"),
    "area_door": ("Einlass", "Entrance"),
    "area_parking": ("Parkplatz", "Car park"),
    "area_stage": ("Bühnentechnik", "Stage crew"),
    # Info sheets (#607): place and hint of an area, texts and contact of the festival
    "where_cash": ("Kassenhäuschen am Haupteingang", "Ticket booth at the main gate"),
    "hint_cash": (
        "Wechselgeld holt die Kassenleitung um 10 Uhr bei der Bank ab.",
        "The cash desk lead fetches the change from the bank at 10 am.",
    ),
    "where_bar": ("Ausschankwagen neben der Bühne", "Bar trailer next to the stage"),
    "hint_bar": (
        "Bitte geschlossene Schuhe tragen, Schürzen liegen bereit.",
        "Please wear closed shoes, aprons are provided.",
    ),
    "where_grill": ("Grillzelt hinter dem Festzelt", "Grill tent behind the marquee"),
    "hint_grill": ("Grillhandschuhe liegen im Zelt.", "Grill gloves are in the tent."),
    "sheet_intro": (
        "Liebe(r) {vorname},\nschön, dass du beim {fest} mithilfst! Hier steht alles, was du "
        "für deine Einsätze wissen musst.",
        "Dear {vorname},\nthank you for helping at the {fest}! This sheet tells you everything "
        "you need to know about your shifts.",
    ),
    "sheet_plan": (
        "Bitte sei zehn Minuten vor Schichtbeginn da. Kannst du nicht, sag uns früh Bescheid, "
        "dann suchen wir Ersatz.",
        "Please be there ten minutes before your shift starts. If you cannot make it, tell us "
        "early so we can find someone else.",
    ),
    "sheet_work": (
        "Beim Aufbau und Abbau freuen wir uns über jede Hand. Helfer bekommen Essen und "
        "Getränke frei.",
        "Every pair of hands helps with setting up and clearing away. Helpers eat and drink "
        "for free.",
    ),
    "sheet_closing": (
        "Vielen Dank für deine Hilfe!\n{verein}",
        "Thank you for your help!\n{verein}",
    ),
    "sheet_contact": ("Erika Musterfrau", "Erika Example"),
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
    # Slips of the list to bring (#608)
    "slip_cakes_place": ("Kuchenstand im Festzelt", "cake stand in the marquee"),
    "slip_salads_place": ("Küche im Vereinsheim", "kitchen of the club house"),
    "slip_salad_name": ("Salat", "Salad"),
    "slip_salad_title": ("Danke für deinen Salat!", "Thank you for your salad!"),
    "slip_salad_body": (
        "Hallo {vorname},\n"
        "danke, dass du für unser {fest} am {tag} einen Salat machst.\n\n"
        "Bitte bring ihn gekühlt ab {uhrzeit} in die {ort}.\n\n"
        "Kreuz auf der Rückseite an, was drin ist.\n\n"
        "Danke!\n{verein}",
        "Hello {vorname},\n"
        "thank you for making a salad for our {fest} on {tag}.\n\n"
        "Please bring it chilled to the {ort} from {uhrzeit}.\n\n"
        "Tick on the back what is in it.\n\n"
        "Thank you!\n{verein}",
    ),
    "leaving_last": ("Wegzug", "Mover"),
    "leaving_first": ("Paula", "Paula"),
    "forgotten_last": ("Vergessen", "Forgotten"),
    "retired_last": ("Ruhestand", "Retired"),
    # Material and setlists
    "bass_drum_note": ("für den Umzug am Sonntag", "for the parade on Sunday"),
    # Feedback (#620)
    "fb_drinks_late": (
        "Getränkebestellung kam erst am Vortag, nächstes Mal eine Woche Puffer einplanen.",
        "The drinks order only arrived the day before, plan a week's buffer next time.",
    ),
    "fb_setup_slow": (
        "Aufbau hat 30 Minuten länger gedauert, die Zeltstangen waren nicht sortiert.",
        "Set-up took 30 minutes longer, the tent poles were not sorted.",
    ),
    "fb_setup_task": ("Zeltstangen vorher sortieren", "Sort the tent poles beforehand"),
    "fb_bar_narrow": (
        "Getränkeausgabe war zu eng, zwei Zapfstellen nebeneinander reichen nicht.",
        "The drinks counter was too narrow, two taps side by side are not enough.",
    ),
    "fb_bar_queue": (
        "Am Ausschank staut es sich ab 20 Uhr, wir brauchen eine zweite Ausgabe.",
        "From 8 pm people queue at the bar, we need a second counter.",
    ),
    "fb_power": (
        "Strom am Zelt hat gefehlt, der Kühlschrank lief über eine lange Verlängerung.",
        "There was no power at the tent, the fridge ran on a long extension cable.",
    ),
    "fb_fuse": (
        "Die Sicherung am Kühlwagen ist zweimal rausgeflogen.",
        "The fuse at the refrigerated trailer tripped twice.",
    ),
    "fb_photo_label": ("Verteiler am Zelt", "Power box at the tent"),
    "fb_photo_file": ("verteiler-zelt.jpg", "power-box-tent.jpg"),
    "fb_cash_staff": (
        "Beim Frühschoppen waren nur zwei Leute an der Kasse, eine dritte Person fehlte.",
        "Only two people worked the cash desk at the brunch session, a third was missing.",
    ),
    "fb_cakes_out": (
        "Kuchen waren schon um 15 Uhr aus.",
        "The cakes had run out by 3 pm.",
    ),
    "fb_bouncy": (
        "Nächstes Jahr eine Hüpfburg für die Kinder?",
        "A bouncy castle for the children next year?",
    ),
    "fb_teardown": (
        "Abbau am Montag ging schnell, weil jede Gruppe ihre Kiste hatte. So beibehalten.",
        "Tear-down on Monday was quick because every team had its own box. Keep it that way.",
    ),
    "fb_signs": (
        "Die Parkplatzschilder hat niemand gefunden.",
        "Nobody could find the car park signs.",
    ),
    "fb_tent_people": (
        "Für den Zeltaufbau fehlen noch zwei kräftige Leute.",
        "Two more strong people are needed to put up the tent.",
    ),
    "fb_fridge_confirm": (
        "Kühlwagen beim Getränkehändler schriftlich bestätigen lassen.",
        "Get the refrigerated trailer confirmed in writing by the drinks supplier.",
    ),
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
# Ingredients of the template "Salat" (#608): German, English and whether a line for the sort
# follows; with the main allergens a salad can contain (mustard, celery, egg, fish, sesame)
SALAD_INGREDIENTS = (
    ("Nudeln", "Pasta", True),
    ("Kartoffeln", "Potatoes", False),
    ("Mayonnaise", "Mayonnaise", False),
    ("Joghurt", "Yoghurt", False),
    ("Essig", "Vinegar", True),
    ("Öl", "Oil", True),
    ("Senf", "Mustard", False),
    ("Sellerie", "Celery", False),
    ("Ei", "Egg", False),
    ("Fisch (z. B. Thunfisch)", "Fish (e.g. tuna)", False),
    ("Nüsse", "Nuts", True),
    ("Sesam", "Sesame", False),
    ("Soja", "Soy", False),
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
    # Three areas name their place and a hint for the info sheets (#607), the others use the
    # place of the project
    placed = ("cash", "bar", "grill")
    areas = {
        key: create_area(
            db,
            group,
            project,
            AreaValues(
                t(f"area_{key}"),
                color=color,
                location=t(f"where_{key}") if key in placed else None,
                hint=t(f"hint_{key}") if key in placed else None,
            ),
        )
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
    _full_day(db, group, project, days[1], areas)
    _serenade(db, group, days[0].day, jonas)


def _serenade(db: Session, group: Group, day: date, helper: PlanningPerson) -> None:
    """Plans a small project on a festival day that needs the same helper (#1182).

    :param db: Database session.
    :param group: The group.
    :param day: The first festival day.
    :param helper: Person who serves at the festival bar from 17:00 on that day.
    """
    t = say(group)
    project = create_project(
        db,
        group,
        ProjectValues(
            name=t("serenade"),
            kind=ProjectKind.EVENT,
            location=t("serenade_place"),
            event_starts_on=day,
            status=ProjectStatus.PLANNING,
        ),
    )
    on = create_day(db, group, project, DayValues(day))
    area = create_area(db, group, project, AreaValues(t("area_chairs")))
    target = create_shift(
        db, group, project, ShiftValues(area.id, on.id, time(16), time(18), needed=2)
    )
    add_assignment(db, group, target, AssignmentValues(person_id=helper.id))


# The crew of the full festival evening (#606): invented first and last names, paired in turn
CREW_FIRST = (
    ("Anna", "Ben", "Carla", "David", "Elif", "Finn", "Gisela", "Henrik", "Ines", "Jakob", "Karin"),
    ("Amy", "Ben", "Carla", "Dylan", "Ella", "Finn", "Grace", "Harry", "Isla", "Jack", "Kate"),
)
CREW_LAST = (
    ("Becher", "Fassdaube", "Glocke", "Krug", "Notenständer", "Pauke", "Schellenbaum", "Trommler"),
    ("Mugsworth", "Barrelby", "Bellman", "Jugg", "Standish", "Drummond", "Cymbal", "Hornby"),
)
# Shifts of the full evening in the areas the other evenings do without: area, start, end (None
# until closing), places
FULL_DAY_SHIFTS = (
    ("cake", 15, 18, 3),
    ("cake", 18, 21, 3),
    ("door", 16, 19, 5),
    ("door", 19, None, 3),
    ("parking", 15, 18, 4),
    ("parking", 18, 21, 3),
    ("stage", 14, 17, 6),
    ("stage", 17, None, 5),
)


def _full_day(
    db: Session,
    group: Group,
    project: PlanningProject,
    day: PlanningShiftDay,
    areas: dict[str, PlanningShiftArea],
) -> None:
    """Fills the festival evening up to a full day: eight areas, about forty helpers (#606).

    The PDF of the shift plan should put a normal day of up to eight areas and forty helpers on one
    A4 sheet; this day shows it in the demo and the screenshots. The crew is asked for the
    festival and said yes, but for three: two are not on the request list and one is still
    "offen", so the working copy of the print marks them yellow (#614); the last two shifts keep a
    place open each and get the red bar.

    :param db: Database session.
    :param group: The group.
    :param project: This year's festival.
    :param day: The festival evening.
    :param areas: The areas by key; entrance, car park and stage crew are added.
    """
    t = say(group)
    language = 1 if english(group) else 0
    for key, color in (("door", "blau"), ("parking", None), ("stage", "orange")):
        areas[key] = create_area(db, group, project, AreaValues(t(f"area_{key}"), color=color))
    shifts = [
        (
            create_shift(
                db,
                group,
                project,
                ShiftValues(
                    areas[key].id,
                    day.id,
                    time(start),
                    time(end) if end is not None else None,
                    end is None,
                    places,
                ),
            ),
            places,
        )
        for key, start, end, places in FULL_DAY_SHIFTS
    ]
    firsts, lasts = CREW_FIRST[language], CREW_LAST[language]
    needed = sum(places for _shift, places in shifts) - 2
    crew = [
        create_person(
            db,
            group,
            PersonValues(
                first_name=firsts[number % len(firsts)],
                last_name=lasts[(number * 3 + number // len(firsts)) % len(lasts)],
                circle=t("circle_active") if number % 3 else t("circle_passive"),
            ),
        )
        for number in range(needed)
    ]
    # The first two are not on the list, the first request stays "offen" (#614)
    requests = add_requests(db, group, project, [person.id for person in crew[2:]])
    for request in requests[1:]:
        update_request(db, group, request, RequestValues(status=RequestStatus.YES, shifts=1), None)
    queue = iter(crew)
    for index, (target, places) in enumerate(shifts):
        # The last two shifts keep a place open each
        for _place in range(places - (1 if index >= len(shifts) - 2 else 0)):
            person = next(queue)
            add_assignment(
                db, group, target, AssignmentValues(person_id=person.id, tentative=index % 4 == 1)
            )
    for key in ("door", "stage"):
        create_role(
            db,
            group,
            project,
            RoleValues(day.id, ShiftRoleKind.LEAD, areas[key].id, person_id=crew[0].id),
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


def _bring_slips(
    db: Session,
    settings: Settings,
    group: Group,
    origin: PlanningProject,
    current: PlanningProject,
) -> None:
    """Writes the slip templates and the numbers of printed slips (#608).

    :param db: Database session.
    :param settings: Settings naming the file store, for the pictures.
    :param group: The group.
    :param origin: Last year's festival, all of its slips printed.
    :param current: This year's festival; the cakes of the first day printed once.
    """
    t = say(group)
    english_group = english(group)
    store = file_store(settings)
    # The example in the language of the group, as the button on the page creates it
    token = set_language("en" if english_group else "de")
    try:
        cake = bring_slips.create_example(db, store, group)
    finally:
        reset_language(token)
    salad = bring_slips.create_slip_template(
        db,
        group,
        bring_slips.SlipTemplateValues(
            name=t("slip_salad_name"),
            title=t("slip_salad_title"),
            body=t("slip_salad_body"),
            ingredients=tuple(
                bring_slips.Ingredient(english_name if english_group else name, variety)
                for name, english_name, variety in SALAD_INGREDIENTS
            ),
        ),
    )
    bring_slips.set_image(db, store, salad, salad_png())
    names = {
        t("cat_cakes"): (cake, "slip_cakes_place", time(13)),
        t("cat_salads"): (salad, "slip_salads_place", time(11)),
    }
    for project in (origin, current):
        for category in categories(db, project):
            if category.name not in names:
                continue
            template, place, start = names[category.name]
            update_category(
                db,
                group,
                project,
                category,
                CategoryValues(
                    day_id=category.day_id,
                    name=category.name,
                    needed=category.needed,
                    slip_template_id=template.id,
                    drop_off_place=t(place),
                    drop_off_from=start,
                ),
            )
    for category in categories(db, origin):
        if category.slip_template_id is not None:
            bring_slips.assign_numbers(db, category, pledges(db, [category.id]))
    first = next(iter(categories(db, current)), None)
    if first is not None and first.slip_template_id is not None:
        # Printed before the last two pledges came in: they still have no number
        rows = [row for row in pledges(db, [first.id]) if not row.tentative]
        bring_slips.assign_numbers(db, first, rows[:-2])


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


def _local(day: date, hour: int, minute: int = 0) -> datetime:
    """Gives a moment of a local day, as the app stores when an entry was noted.

    :param day: The local day.
    :param hour: Hour of the day.
    :param minute: Minute of the hour.
    :return: Timezone-aware timestamp in the local zone.
    """
    return datetime.combine(day, time(hour, minute)).astimezone()


def _feedback(
    db: Session,
    settings: Settings,
    group: Group,
    origin: PlanningProject,
    current: PlanningProject,
    members: list[tuple[Membership, User]],
) -> None:
    """Writes the feedback of both festivals (#620).

    Last year's festival lies in the past, so its entries were noted before, during and after the
    festival days; they cover every category (and none), every importance, every status, links to
    a work package and a task, two entries merged into others, a photo and an entry already taken
    into the template "Sommerfest" as a new task, so the template shows "aus Feedback …". This
    year's festival is still ahead: two fresh entries noted before it, one at a shift of the
    set-up day.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store, for the photo.
    :param group: The group.
    :param origin: Last year's festival.
    :param current: This year's festival, made from the template, with its shift plan.
    :param members: Memberships and users of the group, the authors.
    """
    if not members or origin.event_starts_on is None or current.origin_template_id is None:
        return
    t = say(group)
    first = origin.event_starts_on

    def author(index: int) -> User:
        """Picks an author round the members.

        :param index: Position of the member.
        :return: The user.
        """
        return members[index % len(members)][1]

    def by_name(model: type, project: PlanningProject, column: str, value: str) -> uuid.UUID:
        """Finds the id of a work package or task of a project by its name.

        :param model: ``PlanningPackage`` or ``PlanningTask``.
        :param project: The project.
        :param column: Name of the column holding the name.
        :param value: The name.
        :return: The id.
        """
        return db.scalars(
            select(model.id).where(model.project_id == project.id, getattr(model, column) == value)
        ).one()

    setup_pkg = by_name(PlanningPackage, origin, "name", t("pkg_setup"))
    drinks_pkg = by_name(PlanningPackage, origin, "name", t("pkg_drinks"))
    order_task = by_name(PlanningTask, origin, "title", t("t_order"))

    def note(
        key: str,
        index: int,
        moment: datetime,
        details: FeedbackChange,
        project: PlanningProject = origin,
    ) -> PlanningFeedback:
        """Notes one entry in the name of a member.

        :param key: Key of the text in ``TEXTS``.
        :param index: Position of the author among the members.
        :param moment: When it was noted.
        :param details: Category, importance and links.
        :param project: The project, last year's festival by default.
        :return: The entry.
        """
        entry, _created = create_feedback(
            db, group, project, t(key), author(index), noted_at=moment, details=details
        )
        return entry

    drinks_late = note(
        "fb_drinks_late",
        1,
        _local(first - timedelta(days=2), 19, 30),
        FeedbackChange(
            category=FeedbackCategory.CATERING,
            importance=FeedbackImportance.NORMAL,
            task_id=order_task,
        ),
    )
    setup_slow = note(
        "fb_setup_slow",
        2,
        _local(first - timedelta(days=1), 20, 45),
        FeedbackChange(
            category=FeedbackCategory.SETUP,
            importance=FeedbackImportance.HIGH,
            package_id=setup_pkg,
        ),
    )
    bar_narrow = note(
        "fb_bar_narrow",
        3,
        _local(first, 20, 15),
        FeedbackChange(
            category=FeedbackCategory.SETUP,
            importance=FeedbackImportance.HIGH,
            package_id=drinks_pkg,
        ),
    )
    bar_queue = note(
        "fb_bar_queue",
        4,
        _local(first, 20, 40),
        FeedbackChange(category=FeedbackCategory.CATERING, package_id=drinks_pkg),
    )
    power = note(
        "fb_power",
        0,
        _local(first + timedelta(days=1), 18, 5),
        FeedbackChange(category=FeedbackCategory.TECHNOLOGY, importance=FeedbackImportance.HIGH),
    )
    fuse = note(
        "fb_fuse",
        2,
        _local(first + timedelta(days=1), 22, 10),
        FeedbackChange(category=FeedbackCategory.TECHNOLOGY),
    )
    note(
        "fb_cash_staff",
        1,
        _local(first + timedelta(days=2), 11, 30),
        FeedbackChange(category=FeedbackCategory.STAFF, importance=FeedbackImportance.NORMAL),
    )
    cakes_out = note(
        "fb_cakes_out",
        3,
        _local(first + timedelta(days=2), 15, 0),
        FeedbackChange(category=FeedbackCategory.CATERING, importance=FeedbackImportance.NORMAL),
    )
    bouncy = note(
        "fb_bouncy",
        4,
        _local(first + timedelta(days=4), 9, 15),
        FeedbackChange(category=FeedbackCategory.OTHER, importance=FeedbackImportance.LOW),
    )
    teardown = note(
        "fb_teardown",
        0,
        _local(first + timedelta(days=4), 10, 0),
        FeedbackChange(category=FeedbackCategory.PROCESS, importance=FeedbackImportance.LOW),
    )
    # Without category and importance, as noted in a hurry; it stays "neu"
    note("fb_signs", 2, _local(first + timedelta(days=5), 8, 45), FeedbackChange())
    add_feedback_photo(
        db,
        settings,
        origin,
        power,
        photo_jpeg(t("fb_photo_label"), (90, 110, 150)),
        t("fb_photo_file"),
        author(0),
    )
    with _acting_as(db, members, 0):
        merge_feedback(db, bar_narrow, [bar_queue])
        merge_feedback(db, power, [fuse])
        for entry, status in (
            (drinks_late, FeedbackStatus.LATER),
            (cakes_out, FeedbackStatus.LATER),
            (bar_narrow, FeedbackStatus.ADOPT),
            (setup_slow, FeedbackStatus.ADOPT),
            (bouncy, FeedbackStatus.REJECTED),
            (teardown, FeedbackStatus.DONE),
        ):
            update_feedback(db, entry, FeedbackChange(status=status), evaluate=True)
        apply_template_change(
            db,
            group,
            origin,
            setup_slow,
            TemplateChange(
                kind=ChangeKind.TASK,
                template_id=current.origin_template_id,
                title=t("fb_setup_task"),
                starts=-3,
                due=-2,
                role=festival_roles(group)[2],
            ),
            author(0),
        )
    # This year's festival is still ahead: entries noted while planning, one at a shift
    tent_shift = db.scalars(
        select(PlanningShift.id)
        .join(PlanningShiftDay, PlanningShiftDay.id == PlanningShift.day_id)
        .where(PlanningShift.project_id == current.id, PlanningShiftDay.kind == ShiftDayKind.SETUP)
        .order_by(PlanningShift.starts_at, PlanningShift.created_at, PlanningShift.id)
        .limit(1)
    ).first()
    note(
        "fb_tent_people",
        2,
        _local(today() - timedelta(days=2), 19, 0),
        FeedbackChange(
            category=FeedbackCategory.STAFF,
            importance=FeedbackImportance.HIGH,
            shift_id=tent_shift,
        ),
        current,
    )
    note(
        "fb_fridge_confirm",
        1,
        _local(today() - timedelta(days=1), 10, 30),
        FeedbackChange(
            category=FeedbackCategory.CATERING,
            importance=FeedbackImportance.NORMAL,
            package_id=by_name(PlanningPackage, current, "name", t("pkg_drinks")),
            task_id=by_name(PlanningTask, current, "title", t("t_order")),
        ),
        current,
    )


def _info_sheet(db: Session, group: Group, project: PlanningProject) -> None:
    """Writes the info sheet of this year's festival (#607) with the photo of the project.

    Last year's festival keeps the default texts of the group, so both states are shown.

    :param db: Database session.
    :param group: The group.
    :param project: This year's festival, with its photo stored.
    """
    t = say(group)
    photo = db.scalar(
        select(PlanningAttachment.id).where(
            PlanningAttachment.project_id == project.id,
            PlanningAttachment.kind == AttachmentKind.PHOTO,
            PlanningAttachment.feedback_id.is_(None),
        )
    )
    save_sheet(
        db,
        group,
        project,
        SheetValues(
            intro=t("sheet_intro"),
            plan_note=t("sheet_plan"),
            work_note=t("sheet_work"),
            closing=t("sheet_closing"),
            contact_name=t("sheet_contact"),
            # Invented number, the area code 0123 does not exist
            contact_phone="0123 4567890",
            image_id=photo,
        ),
    )


def _calendar_feed(db: Session, members: list[tuple[Membership, User]]) -> None:
    """Gives the second member a calendar subscription with every kind of every module (#604).

    The token is random and forgotten at once, as in the app; the page "Kalender-Abo" then shows
    a link made and fetched, with the choice. A user who has one keeps it (two groups, two runs).

    :param db: Database session.
    :param members: Memberships and users of the group.
    """
    user = _user(members, 1)
    if user is None or db.scalar(select(CalendarFeed.id).where(CalendarFeed.user_id == user.id)):
        return
    db.add(
        CalendarFeed(
            user_id=user.id,
            token_hash=hash_token(secrets.token_urlsafe(TOKEN_BYTES)),
            kinds=[kind.key for kind in all_kinds()],
            created_at=utc_now() - timedelta(days=12),
            last_fetched_at=utc_now() - timedelta(hours=2),
        )
    )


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
        _bring_slips(db, settings, group, origin, current)
        _info_sheet(db, group, current)
        _material_and_setlists(db, group, current, members)
        _feedback(db, settings, group, origin, current, members)
        _calendar_feed(db, members)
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
    # A running project, so all five states show across the demo groups (#645)
    create_project(
        db,
        group,
        ProjectValues(
            name="Probenwochenende",
            kind=ProjectKind.EVENT,
            location="Musterhausen, Vereinsheim",
            event_starts_on=today() - timedelta(days=1),
            event_ends_on=today() + timedelta(days=1),
            status=ProjectStatus.RUNNING,
            lead=_member(members, 1),
        ),
    )
