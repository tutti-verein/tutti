# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the info sheets of the helpers of a project (#607): content, PDF and copies.

Covered: people with one, three and eight shifts, a person with only a duty of the day, no sheet
for placeholders, no phone number but the contact's, "Wer ist dabei?" switched off, tentative
shifts left out, pledges of the list to bring, defaults of the group with placeholders, place and
hint of an area, "Seit dem letzten Druck geändert", copies and templates (texts and places come
along, the phone number not into templates) and the backs of a double-sided A5 print swapped so
each back lands behind its own front. Groups and people are invented (Stadtkapelle
Beispielstadt).
"""

from datetime import date, time, timedelta

import pymupdf
import pytest
from sqlalchemy.orm import Session

from tests.factories import make_group, make_project
from tutti.i18n import reset_language, set_language
from tutti.models import Group, PlanningPerson, PlanningProject, ShiftDayKind, ShiftRoleKind
from tutti.modules.organisation.blueprint import Assignment
from tutti.modules.organisation.bring import (
    CategoryValues,
    PledgeValues,
    add_pledge,
    create_category,
)
from tutti.modules.organisation.helpers import PersonValues, create_person
from tutti.modules.organisation.info_sheet_pdf import render_info_sheets
from tutti.modules.organisation.info_sheets import (
    SheetValues,
    changed_keys,
    choose,
    record_prints,
    save_sheet,
    sheet_set,
    sheet_values,
)
from tutti.modules.organisation.plan_templates import (
    copy_project,
    project_from_template,
    save_as_template,
)
from tutti.modules.organisation.print_templates import INFO_SHEET, set_group_texts
from tutti.modules.organisation.service import PlanningError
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
    shift_plan,
)
from tutti.print_sheets import SheetFormat

FEST = date(2027, 7, 3)
CONTACT_PHONE = "0170 1234567"
# Phone numbers of the card index; none of them may ever be printed
INDEX_PHONES = ("0711 999001", "0711 999002", "0711 999003", "0711 999004")


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module Organisation switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel")
    created.enabled_modules = [*created.enabled_modules, "organisation"]
    db_session.commit()
    return created


@pytest.fixture
def project(db_session: Session, group: Group) -> PlanningProject:
    """Creates the festival of the group.

    :param db_session: Database session.
    :param group: The group.
    :return: The project.
    """
    created = make_project(db_session, group, "Sommerfest Beispielstadt", event_starts_on=FEST)
    created.location = "Festplatz Beispielstadt"
    db_session.commit()
    return created


def person(db: Session, group: Group, first: str, last: str, phone: str) -> PlanningPerson:
    """Adds a person with a phone number to the card index.

    :param db: Database session.
    :param group: The group.
    :param first: First name.
    :param last: Last name.
    :param phone: Phone number of the card index, never printed.
    :return: The person.
    """
    return create_person(db, group, PersonValues(last_name=last, first_name=first, phone=phone))


class Festival:
    """A festival with set-up, two event days, three areas and people with 1, 3 and 8 shifts.

    Mia Muster has one shift at the till with Leo, Ida has three, Paul Probe eight, Greta only
    the duty "Erster" of the drinks, and the Brassband Musterhausen fills places without names.
    """

    def __init__(self, db: Session, group: Group, project: PlanningProject) -> None:
        """Builds the plan.

        :param db: Database session.
        :param group: The group.
        :param project: The project.
        """
        self.setup = create_day(
            db, group, project, DayValues(FEST - timedelta(days=1), ShiftDayKind.SETUP, "Zelt")
        )
        self.saturday = create_day(db, group, project, DayValues(FEST, ShiftDayKind.EVENT))
        self.sunday = create_day(
            db, group, project, DayValues(FEST + timedelta(days=1), ShiftDayKind.EVENT)
        )
        self.till = create_area(
            db,
            group,
            project,
            AreaValues("Kasse", location="Eingang Nord", hint="Wechselgeld liegt im Tresor"),
        )
        self.drinks = create_area(db, group, project, AreaValues("Getränke"))
        self.build = create_area(db, group, project, AreaValues("Aufbau"))
        self.mia = person(db, group, "Mia", "Muster", INDEX_PHONES[0])
        self.leo = person(db, group, "Leo", "Beispiel", INDEX_PHONES[1])
        self.ida = person(db, group, "Ida", "Exempel", INDEX_PHONES[2])
        self.paul = person(db, group, "Paul", "Probe", INDEX_PHONES[3])
        self.greta = person(db, group, "Greta", "Vorlage", "0711 999005")
        till = create_shift(
            db,
            group,
            project,
            ShiftValues(self.till.id, self.saturday.id, time(10), time(14), needed=3),
        )
        add_assignment(db, group, till, AssignmentValues(person_id=self.mia.id))
        add_assignment(db, group, till, AssignmentValues(person_id=self.leo.id))
        add_assignment(
            db, group, till, AssignmentValues(placeholder="Brassband Musterhausen", places=2)
        )
        self.till_shift = till
        create_role(
            db,
            group,
            project,
            RoleValues(
                self.saturday.id,
                ShiftRoleKind.LEAD,
                self.till.id,
                person_id=self.leo.id,
                role="Kassenwart",
            ),
        )
        for hour in (10, 14, 18):
            shift = create_shift(
                db,
                group,
                project,
                ShiftValues(self.drinks.id, self.sunday.id, time(hour), time(hour + 3)),
            )
            add_assignment(
                db, group, shift, AssignmentValues(person_id=self.ida.id, tentative=hour == 18)
            )
        days = (self.setup, self.saturday, self.sunday)
        for number in range(8):
            shift = create_shift(
                db,
                group,
                project,
                ShiftValues(self.build.id, days[number % 3].id, time(8 + number), time(9 + number)),
            )
            add_assignment(db, group, shift, AssignmentValues(person_id=self.paul.id))
        create_role(
            db,
            group,
            project,
            RoleValues(
                self.saturday.id, ShiftRoleKind.FIRST, self.drinks.id, person_id=self.greta.id
            ),
        )
        cakes = create_category(db, group, project, CategoryValues(self.sunday.id, "Kuchen", 10))
        add_pledge(db, group, cakes, PledgeValues(person_id=self.mia.id, variety="Käsekuchen"))
        db.commit()


@pytest.fixture
def festival(db_session: Session, group: Group, project: PlanningProject) -> Festival:
    """Builds the festival.

    :param db_session: Database session.
    :param group: The group.
    :param project: The project.
    :return: The festival.
    """
    return Festival(db_session, group, project)


def contact(db: Session, group: Group, project: PlanningProject, **changes: object) -> None:
    """Stores the info sheet with a contact and the defaults otherwise.

    :param db: Database session.
    :param group: The group.
    :param project: The project.
    :param changes: Values to change.
    """
    values = sheet_values(db, group, project)
    fields = {"contact_name": "Jonas Beispiel", "contact_phone": CONTACT_PHONE, **changes}
    save_sheet(db, group, project, SheetValues(**{**values.__dict__, **fields}))
    db.commit()


def pdf_text(data: bytes) -> list[str]:
    """Reads the text of every page of a PDF.

    :param data: The PDF.
    :return: Text by page.
    """
    with pymupdf.open(stream=data, filetype="pdf") as document:
        return [page.get_text() for page in document]


def half_text(data: bytes, page: int, side: str) -> str:
    """Reads the text of the left or right half of a page.

    :param data: The PDF.
    :param page: Number of the page.
    :param side: ``left`` or ``right``.
    :return: The text.
    """
    with pymupdf.open(stream=data, filetype="pdf") as document:
        sheet = document[page]
        middle = sheet.rect.width / 2
        clip = (
            pymupdf.Rect(0, 0, middle, sheet.rect.height)
            if side == "left"
            else pymupdf.Rect(middle, 0, sheet.rect.width, sheet.rect.height)
        )
        return sheet.get_text(clip=clip)


# --- Content ------------------------------------------------------------------------------------


def test_sheets_of_one_three_and_eight_shifts_and_a_duty(
    db_session: Session, group: Group, project: PlanningProject, festival: Festival
) -> None:
    """Everybody with a shift or duty gets a sheet by last name; placeholders get none."""
    sheets = sheet_set(db_session, group, project)

    by_name = {each.name: each for each in sheets.people}
    assert [each.name for each in sheets.people] == [
        "Leo Beispiel",
        "Ida Exempel",
        "Mia Muster",
        "Paul Probe",
        "Greta Vorlage",
    ]
    assert "Brassband Musterhausen" not in by_name
    mia = by_name["Mia Muster"]
    assert len(mia.duties) == 1
    (shift,) = mia.duties
    assert (shift.where, shift.hint, shift.when) == (
        "Eingang Nord",
        "Wechselgeld liegt im Tresor",
        "10:00–14:00",
    )
    assert shift.team == ("Leo Beispiel", "Brassband Musterhausen (2)")
    assert shift.leads == ("Leo Beispiel (Kassenwart)",)
    assert mia.pledges == ("1 × Kuchen (Käsekuchen) am 04.07.2027",)
    assert len(by_name["Ida Exempel"].duties) == 3
    assert [each.tentative for each in by_name["Ida Exempel"].duties] == [False, False, True]
    assert len(by_name["Paul Probe"].duties) == 8
    # Areas without a place of their own use the place of the project
    assert by_name["Paul Probe"].duties[0].where == "Festplatz Beispielstadt"
    greta = by_name["Greta Vorlage"]
    assert [(each.duty, each.what) for each in greta.duties] == [(True, "Erster: Getränke")]
    assert [(each.day, each.title) for each in sheets.setup_days] == [
        (FEST - timedelta(days=1), "Zelt")
    ]


def test_tentative_shifts_and_team_can_be_left_out(
    db_session: Session, group: Group, project: PlanningProject, festival: Festival
) -> None:
    """Without tentative shifts Ida keeps two; without the team nobody else is named."""
    contact(db_session, group, project, show_tentative=False, show_team=False)

    sheets = sheet_set(db_session, group, project)

    ida = next(each for each in sheets.people if each.name == "Ida Exempel")
    assert len(ida.duties) == 2
    assert all(not each.team for person in sheets.people for each in person.duties)
    text = "".join(pdf_text(render_info_sheets(sheets, list(sheets.people), group)))
    assert "Wer ist dabei?" not in text and "Dabei:" not in text


def test_choose_by_day_area_and_selection(
    db_session: Session, group: Group, project: PlanningProject, festival: Festival
) -> None:
    """A day or an area picks the people with a duty there; a sheet keeps all its duties."""
    sheets = sheet_set(db_session, group, project)

    on_sunday = choose(sheets, day=FEST + timedelta(days=1))
    assert [each.name for each in on_sunday] == ["Ida Exempel", "Paul Probe"]
    assert len(on_sunday[1].duties) == 8
    assert [each.name for each in choose(sheets, area_id=festival.till.id)] == [
        "Leo Beispiel",
        "Mia Muster",
    ]
    mia = f"p:{festival.mia.id}"
    assert [each.name for each in choose(sheets, keys=[mia])] == ["Mia Muster"]


def test_defaults_of_the_group_with_placeholders(
    db_session: Session, group: Group, project: PlanningProject, festival: Festival
) -> None:
    """A project without its own texts uses the group's; placeholders are filled per person."""
    set_group_texts(
        db_session,
        group,
        INFO_SHEET,
        {"intro": "Hallo {vorname}, danke fürs {fest} am {datum}! {unbekannt}", "closing": ""},
    )
    db_session.commit()

    sheets = sheet_set(db_session, group, project)

    mia = next(each for each in sheets.people if each.name == "Mia Muster")
    assert sheets.text(group, mia, "intro") == (
        "Hallo Mia, danke fürs Sommerfest Beispielstadt am 03.07.2027! {unbekannt}"
    )
    assert sheets.text(group, mia, "closing") == ""


def test_only_the_contact_phone_is_printed(
    db_session: Session, group: Group, project: PlanningProject, festival: Festival
) -> None:
    """No phone number of the card index appears, only the one entered as contact."""
    contact(db_session, group, project)
    sheets = sheet_set(db_session, group, project)

    for duplex in (True, False):
        for sheet_format in SheetFormat:
            text = "".join(
                pdf_text(
                    render_info_sheets(
                        sheets,
                        list(sheets.people),
                        group,
                        sheet_format=sheet_format,
                        duplex=duplex,
                    )
                )
            )
            assert CONTACT_PHONE in text
            for phone in (*INDEX_PHONES, "0711 999005"):
                assert phone not in text


def test_contact_needs_a_name_and_a_real_number(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """A phone number without name or with letters is refused."""
    with pytest.raises(PlanningError):
        save_sheet(db_session, group, project, SheetValues(contact_phone=CONTACT_PHONE))
    with pytest.raises(PlanningError):
        save_sheet(
            db_session, group, project, SheetValues(contact_name="Jonas", contact_phone="ruf an")
        )


def test_changed_since_the_last_print(
    db_session: Session, group: Group, project: PlanningProject, festival: Festival
) -> None:
    """Printed sheets are clean until their content changes; unprinted ones are marked."""
    sheets = sheet_set(db_session, group, project)
    assert changed_keys(db_session, sheets) == {each.key for each in sheets.people}

    record_prints(db_session, sheets, list(sheets.people))
    db_session.commit()
    assert changed_keys(db_session, sheet_set(db_session, group, project)) == set()

    add_assignment(
        db_session, group, festival.till_shift, AssignmentValues(person_id=festival.ida.id)
    )
    db_session.commit()
    changed = changed_keys(db_session, sheet_set(db_session, group, project))
    # Ida has a new shift, Mia and Leo a new person beside them
    assert changed == {f"p:{festival.ida.id}", f"p:{festival.mia.id}", f"p:{festival.leo.id}"}


def test_the_language_of_a_print_changes_nothing(
    db_session: Session, group: Group, project: PlanningProject, festival: Festival
) -> None:
    """A print in English leaves the sheets clean for German readers and back."""
    token = set_language("en")
    try:
        english = sheet_set(db_session, group, project)
        record_prints(db_session, english, list(english.people))
        db_session.commit()
    finally:
        reset_language(token)
    assert changed_keys(db_session, sheet_set(db_session, group, project)) == set()


# --- PDF ----------------------------------------------------------------------------------------


def test_double_sided_backs_are_swapped(
    db_session: Session, group: Group, project: PlanningProject, festival: Festival
) -> None:
    """Turned over the short edge, each back lies behind its own front."""
    sheets = sheet_set(db_session, group, project)
    people = [each for each in sheets.people if each.name in ("Leo Beispiel", "Mia Muster")]

    data = render_info_sheets(sheets, people, group, duplex=True)

    assert len(pdf_text(data)) == 2
    assert "Leo Beispiel" in half_text(data, 0, "left")
    assert "Mia Muster" in half_text(data, 0, "right")
    # The back of the right note (Mia) is on the left half of the back side
    assert "Deine Einsätze" in half_text(data, 1, "left")
    assert "Mia Muster" in half_text(data, 1, "left")
    assert "Leo Beispiel" in half_text(data, 1, "right").split("Wer ist dabei?")[0]


def test_single_sided_and_a4_layouts(
    db_session: Session, group: Group, project: PlanningProject, festival: Festival
) -> None:
    """Single-sided A5 puts front and back side by side; A4 is one note per page."""
    sheets = sheet_set(db_session, group, project)
    mia = [each for each in sheets.people if each.name == "Mia Muster"]

    two_up = render_info_sheets(sheets, mia, group, duplex=False)
    assert len(pdf_text(two_up)) == 1
    assert "Deine Einsätze" in half_text(two_up, 0, "right")
    single = render_info_sheets(sheets, mia, group, sheet_format=SheetFormat.A4, duplex=True)
    with pymupdf.open(stream=single, filetype="pdf") as document:
        assert document.page_count == 2
        assert document[0].rect.height > document[0].rect.width


def test_one_shift_fills_four_fields_eight_shifts_run_on(
    db_session: Session, group: Group, project: PlanningProject, festival: Festival
) -> None:
    """One shift gets the four fields; eight shifts become a list on more than one back."""
    contact(db_session, group, project)
    sheets = sheet_set(db_session, group, project)
    by_name = {each.name: each for each in sheets.people}

    one = "".join(pdf_text(render_info_sheets(sheets, [by_name["Mia Muster"]], group)))
    for label in ("Wo?", "Wann?", "Was?", "Wer ist dabei?", "Fragen?", "Mitbringen"):
        assert label in one
    assert "Wechselgeld liegt im Tresor" in one
    eight = pdf_text(
        render_info_sheets(
            sheets, [by_name["Paul Probe"]], group, sheet_format=SheetFormat.A4, duplex=True
        )
    )
    assert len(eight) == 2
    assert eight[1].count("Aufbau") == 8
    duty = "".join(pdf_text(render_info_sheets(sheets, [by_name["Greta Vorlage"]], group)))
    assert "Erster: Getränke" in duty


def test_what_does_not_fit_continues_on_another_note(
    db_session: Session, group: Group, project: PlanningProject, festival: Festival
) -> None:
    """Twenty shifts run over more backs; the extra note is a sheet of its own."""
    for number in range(12):
        shift = create_shift(
            db_session,
            group,
            project,
            ShiftValues(
                festival.drinks.id, festival.setup.id, time(8), time(9), label=f"T{number}"
            ),
        )
        add_assignment(db_session, group, shift, AssignmentValues(person_id=festival.paul.id))
    db_session.commit()
    sheets = sheet_set(db_session, group, project)
    paul = [each for each in sheets.people if each.name == "Paul Probe"]

    pages = pdf_text(render_info_sheets(sheets, paul, group, sheet_format=SheetFormat.A4))

    assert len(pages) == 4
    assert "Fortsetzung" in pages[2]
    assert sum(page.count("Getränke · T") for page in pages) == 12


# --- Copies and templates -----------------------------------------------------------------------


def test_copy_keeps_texts_places_and_contact(
    db_session: Session, group: Group, project: PlanningProject, festival: Festival
) -> None:
    """ "Nächstes Mal planen" with people keeps texts, places, hints and the contact."""
    contact(db_session, group, project, intro="Willkommen beim {fest}!", show_team=False)

    copy = copy_project(
        db_session, group, project, "Sommerfest 2028", FEST + timedelta(days=364), keep_people=True
    )
    db_session.commit()

    values = sheet_values(db_session, group, copy)
    assert values.intro == "Willkommen beim {fest}!"
    assert (values.contact_name, values.contact_phone, values.show_team) == (
        "Jonas Beispiel",
        CONTACT_PHONE,
        False,
    )
    till = next(each for each in shift_plan(db_session, group, copy).areas if each.name == "Kasse")
    assert (till.location, till.hint) == ("Eingang Nord", "Wechselgeld liegt im Tresor")
    plain = copy_project(
        db_session, group, project, "Sommerfest 2029", FEST + timedelta(days=728), keep_people=False
    )
    db_session.commit()
    assert sheet_values(db_session, group, plain).contact_phone is None


def test_template_keeps_texts_and_places_but_no_phone(
    db_session: Session, group: Group, project: PlanningProject, festival: Festival
) -> None:
    """A template holds texts and places, never the contact and its phone number."""
    contact(db_session, group, project, intro="Willkommen!")

    template = save_as_template(db_session, group, project, "Sommerfest", {})
    db_session.commit()

    assert CONTACT_PHONE not in str(template.extras)
    assert "Jonas Beispiel" not in str(template.extras)
    created = project_from_template(
        db_session, group, template, "Fest 2028", FEST + timedelta(days=371), Assignment()
    )
    db_session.commit()
    values = sheet_values(db_session, group, created)
    assert values.intro == "Willkommen!" and values.contact_phone is None
    till = next(
        each for each in shift_plan(db_session, group, created).areas if each.name == "Kasse"
    )
    assert till.location == "Eingang Nord"
