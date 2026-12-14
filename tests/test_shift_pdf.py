# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the PDF of the shift plan in the print design of the group (#606).

Covered: the letterhead of the core with logo, primary colour and heading font (and a plain
sheet without design), a page per day, a full day of 12 areas, 6 blocks and 60 helpers on one A3
sheet and a normal day of 8 areas and 40 helpers on one A4 sheet, names wrapped instead of cut,
no text below 6.5 pt, the note on a day that does not fit, A3 on the page and the API route
``…/shift-plan.pdf`` with ``day`` and ``paper``, and the print view with the choice of paper and
without an SVG logo. The marks of the working copy (#614): without them the same drawing as before,
a red bar and a dark red highlight behind the "?" line with the number missing only at a shift
with fewer people than needed (placeholders and "vorläufig" fill a place), a yellow highlight behind
the name only of people without a request or with "offen", yellow
only with ``organisation.helfer``, the legend, no day pushed onto a second page, the parameter
``marks`` of page, print view and API. Groups and people are invented (Stadtkapelle Beispielstadt).
"""

import re
from datetime import date, time, timedelta

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_project, make_user
from tests.helpers import log_in
from tests.test_loan_slip import store_logo_file
from tests.test_sheet_print_design import png_logo
from tutti.config import Settings
from tutti.labels.render import PT_PER_MM, font_buffer
from tutti.models import (
    Group,
    PlanningProject,
    PlanningShiftDay,
    RequestStatus,
    Role,
    ShiftDayKind,
)
from tutti.modules.organisation import shift_pdf
from tutti.modules.organisation.helpers import (
    PersonValues,
    add_requests,
    asked_people,
    create_person,
)
from tutti.modules.organisation.shift_pdf import (
    GAP_MARK_RGB,
    GAP_RGB,
    MARGIN_MM,
    MIN_SIZE,
    STRIPE,
    UNASKED_RGB,
    PlanMarks,
    render_shift_plan,
)
from tutti.modules.organisation.shifts import (
    AreaValues,
    AssignmentValues,
    DayValues,
    ShiftValues,
    add_assignment,
    create_area,
    create_day,
    create_shift,
    shift_plan,
)
from tutti.modules.organisation.timeline_pdf import Paper
from tutti.print_design import HEADING_FONT, PrintDesign

ORG = "/g/beispiel/organisation"
API = "/api/v1/g/beispiel/organisation"
FEST = date(2027, 7, 3)
WINE = (0x7A / 255, 0x1F / 255, 0x3D / 255)
WINE_INT = 0x7A1F3D
FIRST = ("Mia", "Leo", "Ida", "Jonas", "Greta", "Paul", "Clara", "Lena", "Otto", "Hanna")
LAST = ("Muster", "Beispiel", "Probe", "Schmidt-Musterfrau", "Vorlage", "Exempel", "Entwurf")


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
    """Creates a project of the group.

    :param db_session: Database session.
    :param group: The group.
    :return: The project.
    """
    return make_project(db_session, group, "Sommerfest Beispielstadt", event_starts_on=FEST)


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Lets the app verify tokens against a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake provider that signs the tokens.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


def fill_day(
    db: Session,
    group: Group,
    project: PlanningProject,
    day: date,
    *,
    areas: int,
    blocks: int,
    helpers: int,
    people: int | None = None,
    stacked: int = 1,
) -> PlanningShiftDay:
    """Adds a day with a shift in every area and block and ``helpers`` places spread over them.

    :param db: Database session.
    :param group: The group.
    :param project: The project.
    :param day: The date.
    :param areas: Number of areas.
    :param blocks: Number of shift blocks of two hours from noon, the last until closing.
    :param helpers: Number of places, each filled.
    :param people: Distinct people taking the places in turn, ``helpers`` without; fewer people
        than places in one shift leave places open.
    :param stacked: Shifts per area and block, all at the same time.
    :return: The day.
    """
    shift_day = create_day(db, group, project, DayValues(day, ShiftDayKind.EVENT, "Festbetrieb"))
    known = {each.name: each for each in shift_plan(db, group, project).areas}
    columns = [
        known.get(f"Bereich {number + 1}")
        or create_area(db, group, project, AreaValues(f"Bereich {number + 1}"))
        for number in range(areas)
    ]
    cells = [
        (area, block) for block in range(blocks) for area in columns for _each in range(stacked)
    ]
    shifts = []
    for number, (area, block) in enumerate(cells):
        places = helpers // len(cells) + (1 if number < helpers % len(cells) else 0)
        last = block == blocks - 1
        shifts.append(
            (
                create_shift(
                    db,
                    group,
                    project,
                    ShiftValues(
                        area.id,
                        shift_day.id,
                        time(12 + 2 * block),
                        None if last else time(14 + 2 * block),
                        last,
                        max(places, 1),
                    ),
                ),
                places,
            )
        )
    crowd = [
        create_person(
            db,
            group,
            PersonValues(
                first_name=FIRST[count % len(FIRST)],
                last_name=f"{LAST[count % len(LAST)]} {count}",
            ),
        )
        for count in range(people or helpers)
    ]
    count = 0
    for target, places in shifts:
        chosen = {crowd[(count + n) % len(crowd)].id for n in range(places)}
        for number, person_id in enumerate(sorted(chosen)):
            add_assignment(
                db,
                group,
                target,
                AssignmentValues(person_id=person_id, tentative=(count + number) % 5 == 0),
            )
        count += places
    db.commit()
    return shift_day


def draw(
    db: Session,
    group: Group,
    project: PlanningProject,
    paper: Paper = Paper.A4,
    design: PrintDesign | None = None,
    **options: object,
) -> pymupdf.Document:
    """Draws every day of the plan and opens the PDF.

    :param db: Database session.
    :param group: The group.
    :param project: The project.
    :param paper: A4 or A3.
    :param design: Print design, ``None`` for none.
    :param options: Further arguments of ``render_shift_plan``, e.g. ``marks``.
    :return: The opened PDF.
    """
    plan = shift_plan(db, group, project)
    data = render_shift_plan(
        [plan.grid(day) for day in plan.days],
        project.name,
        group.name,
        FEST,
        paper=paper,
        design=design,
        **options,  # type: ignore[arg-type]
    )
    return pymupdf.open(stream=data, filetype="pdf")


def spans(document: pymupdf.Document) -> list[dict]:
    """Collects every text span of a PDF.

    :param document: The PDF.
    :return: The spans with text, size, font and colour.
    """
    return [
        span
        for page in document
        for block in page.get_text("dict")["blocks"]
        for line in block.get("lines", [])
        for span in line["spans"]
    ]


def assert_inside_the_margins(document: pymupdf.Document) -> None:
    """Checks that no text of any page runs into the margin, so nothing is lost at the edge.

    :param document: The PDF.
    :raises AssertionError: When a span reaches into the margin.
    """
    margin = MARGIN_MM * PT_PER_MM - 1
    for page in document:
        inner = pymupdf.Rect(margin, margin, page.rect.width - margin, page.rect.height - margin)
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                for span in line["spans"]:
                    assert inner.contains(pymupdf.Rect(span["bbox"])), span["text"]


def test_full_day_fits_one_a3_page_and_stays_readable(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """12 areas, 6 blocks and 60 helpers: one A3 page, no text below 6.5 pt, every name whole."""
    fill_day(db_session, group, project, FEST, areas=12, blocks=6, helpers=60)

    document = draw(db_session, group, project, Paper.A3)

    assert document.page_count == 1
    assert document[0].rect.width == pytest.approx(420 * PT_PER_MM, abs=1)
    sizes = [span["size"] for span in spans(document)]
    assert min(sizes) >= MIN_SIZE - 0.01
    text = document[0].get_text()
    assert "…" not in text
    assert "Bereich 12" in text and "passt nicht" not in text
    words = text.split()
    assert all(str(number) in words for number in range(60))
    assert_inside_the_margins(document)


def test_normal_day_fits_one_a4_page(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Eight areas and forty helpers fit one A4 page, each name still in the PDF."""
    fill_day(db_session, group, project, FEST, areas=8, blocks=5, helpers=40)

    document = draw(db_session, group, project)

    assert document.page_count == 1
    assert min(span["size"] for span in spans(document)) >= MIN_SIZE - 0.01
    words = document[0].get_text().split()
    assert all(str(number) in words for number in range(40))
    assert_inside_the_margins(document)


def test_a_day_too_full_for_a4_runs_on_with_the_note(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """A day far beyond one A4 page runs over more pages at 6.5 pt with the note on the first."""
    fill_day(db_session, group, project, FEST, areas=12, blocks=6, helpers=720, people=40)

    document = draw(db_session, group, project)

    assert document.page_count > 1
    first = document[0].get_text()
    assert "Samstag passt nicht auf A4, drucke A3" in first
    assert "Fortsetzung" in document[1].get_text()
    assert min(span["size"] for span in spans(document)) >= MIN_SIZE - 0.01
    assert_inside_the_margins(document)


def test_a_block_longer_than_a_page_goes_on_over_the_next(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Shifts at one time with more names than a page holds are cut between lines, none is lost."""
    fill_day(db_session, group, project, FEST, areas=1, blocks=1, helpers=260, stacked=3)

    document = draw(db_session, group, project)

    assert document.page_count > 1
    assert_inside_the_margins(document)
    words = " ".join(page.get_text() for page in document).split()
    assert all(str(number) in words for number in range(260))


def test_long_names_wrap_instead_of_being_cut(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """A very long double name is broken after its hyphen, never shortened with "…"."""
    day = create_day(db_session, group, project, DayValues(FEST, ShiftDayKind.EVENT))
    areas = [create_area(db_session, group, project, AreaValues(f"Bereich {n}")) for n in range(9)]
    shift = create_shift(
        db_session, group, project, ShiftValues(areas[0].id, day.id, time(10), time(12))
    )
    for area in areas[1:]:
        create_shift(db_session, group, project, ShiftValues(area.id, day.id, time(10), time(12)))
    name = create_person(
        db_session,
        group,
        PersonValues(first_name="Maximiliane", last_name="Beispielhausen-Mustermannsdorf"),
    )
    add_assignment(db_session, group, shift, AssignmentValues(person_id=name.id))
    db_session.commit()

    document = draw(db_session, group, project)

    text = document[0].get_text()
    assert "…" not in text
    assert "Beispielhausen-" in text and "Mustermannsdorf" in text


def test_letterhead_with_and_without_the_design_of_the_group(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Logo, heading font and primary colour with a design; Inter in black and no image without."""
    fill_day(db_session, group, project, FEST, areas=3, blocks=2, helpers=6)
    design = PrintDesign(logo=png_logo(), color=WINE, heading_font=font_buffer("bold"))

    styled = draw(db_session, group, project, design=design)
    plain = draw(db_session, group, project)

    assert styled[0].get_images() and not plain[0].get_images()
    assert HEADING_FONT in [font[4] for font in styled[0].get_fonts()]
    assert HEADING_FONT not in [font[4] for font in plain[0].get_fonts()]
    title = "Schichtplan Sommerfest Beispielstadt"
    styled_title = next(span for span in spans(styled) if span["text"] == title)
    plain_title = next(span for span in spans(plain) if span["text"] == title)
    assert styled_title["color"] == WINE_INT and plain_title["color"] == 0
    assert group.name in plain[0].get_text() and "Stand" in plain[0].get_text()


def test_page_count_is_the_number_of_days(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Three days with shifts and a day without give four pages; no days give one page."""
    assert draw(db_session, group, project).page_count == 1
    for offset in range(3):
        fill_day(
            db_session, group, project, FEST + timedelta(days=offset), areas=4, blocks=3, helpers=9
        )
    create_day(db_session, group, project, DayValues(FEST + timedelta(days=3)))
    db_session.commit()

    assert draw(db_session, group, project).page_count == 4


def test_page_and_api_send_the_pdf_on_a4_or_a3(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
) -> None:
    """The page and the API send the PDF in the paper asked for; the API checks day and paper."""
    fill_day(db_session, group, project, FEST, areas=2, blocks=2, helpers=4)
    fill_day(db_session, group, project, FEST + timedelta(days=1), areas=2, blocks=2, helpers=4)
    store_logo_file(settings, group, "logo.png", png_logo())
    api_member(db_session, group, Role.MEMBER)
    member = add_member(db_session, group, make_user(db_session, "Max Mitglied"), Role.MEMBER)
    db_session.commit()
    headers = bearer(idp.token())
    path = f"{API}/projects/{project.id}/shift-plan.pdf"

    every = client.get(path, headers=headers)
    one = client.get(path, params={"day": FEST.isoformat(), "paper": "a3"}, headers=headers)
    missing = client.get(path, params={"day": "2030-01-01"}, headers=headers)
    wrong = client.get(path, params={"paper": "a5"}, headers=headers)

    assert every.status_code == 200 and every.headers["content-type"] == "application/pdf"
    assert pymupdf.open(stream=every.content, filetype="pdf").page_count == 2
    a3 = pymupdf.open(stream=one.content, filetype="pdf")
    assert a3.page_count == 1 and a3[0].rect.width == pytest.approx(420 * PT_PER_MM, abs=1)
    assert a3[0].get_images()
    assert "2027-07-03" in one.headers["content-disposition"]
    assert (missing.status_code, wrong.status_code) == (404, 422)

    log_in(client, member.user, settings)
    page = client.get(
        f"{ORG}/projects/{project.id}/shifts.pdf", params={"day": FEST.isoformat(), "paper": "a3"}
    )
    assert page.status_code == 200
    sheet = pymupdf.open(stream=page.content, filetype="pdf")
    assert sheet.page_count == 1 and sheet[0].rect.width == pytest.approx(420 * PT_PER_MM, abs=1)


def test_other_groups_get_no_pdf(
    db_session: Session, group: Group, project: PlanningProject, client: TestClient, idp: FakeIdp
) -> None:
    """A member of another group gets 404 for the PDF of this plan."""
    other = make_group(db_session, "fremd")
    other.enabled_modules = [*other.enabled_modules, "organisation"]
    api_member(db_session, other, Role.EDITOR)
    db_session.commit()

    response = client.get(
        f"{API}/projects/{project.id}/shift-plan.pdf", headers=bearer(idp.token())
    )

    assert response.status_code == 404


def test_print_view_offers_a4_and_a3_and_shows_an_svg_logo(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    client: TestClient,
    settings: Settings,
) -> None:
    """The print view links both papers and the PDF in the chosen one; an SVG logo shows (#681)."""
    fill_day(db_session, group, project, FEST, areas=2, blocks=2, helpers=4)
    store_logo_file(settings, group, "logo.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>")
    member = add_member(db_session, group, make_user(db_session, "Max Mitglied"), Role.MEMBER)
    db_session.commit()
    log_in(client, member.user, settings)

    page = client.get(
        f"{ORG}/projects/{project.id}/shifts/print",
        params={"day": FEST.isoformat(), "paper": "a3"},
    )

    assert page.status_code == 200
    assert "A4 quer" in page.text and "A3 quer" in page.text
    assert "shift-a3" in page.text and "paper=a3" in page.text
    assert "Samstag passt nicht auf eine Seite" in page.text and "data-fit-note hidden" in page.text
    assert f'src="/g/{group.slug}/logo"' in page.text
    assert "Sa 03.07.2027" in page.text


def test_print_view_puts_the_table_of_each_day_in_a_scroll_container(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    client: TestClient,
    settings: Settings,
) -> None:
    """A table with many areas scrolls sideways on a phone instead of being cut off (#689)."""
    fill_day(db_session, group, project, FEST, areas=6, blocks=2, helpers=4)
    member = add_member(db_session, group, make_user(db_session, "Max Mitglied"), Role.MEMBER)
    db_session.commit()
    log_in(client, member.user, settings)

    page = client.get(f"{ORG}/projects/{project.id}/shifts/print", params={"day": FEST.isoformat()})

    assert page.status_code == 200
    assert re.search(r'<div class="table-scroll">\s*<table class="shift-plan">', page.text)
    assert page.text.count('class="table-scroll"') == page.text.count('class="shift-plan"')


# --- Marks of the working copy (#614) -----------------------------------------------------------


def filled(page: pymupdf.Page, color: tuple[float, float, float]) -> list[pymupdf.Rect]:
    """Collects the rectangles of a page filled in one colour.

    :param page: The page.
    :param color: RGB from 0 to 1.
    :return: The rectangles, top to bottom.
    """
    return sorted(
        (
            pymupdf.Rect(drawing["rect"])
            for drawing in page.get_drawings()
            if drawing.get("fill")
            and all(abs(a - b) < 0.01 for a, b in zip(drawing["fill"], color, strict=True))
        ),
        key=lambda rect: (rect.x0, rect.y0),
    )


def bars(page: pymupdf.Page, color: tuple[float, float, float], size: float = 30) -> int:
    """Counts the bars of a colour in the table, joining the stripes of one red bar.

    Stripes of one bar lie ``STRIPE[1]`` font sizes apart, two red bars of shifts one below the
    other well under a point; yellow bars (one per line of a name) are never joined.

    :param page: The page.
    :param color: RGB from 0 to 1.
    :param size: Largest font size, for the gap between two stripes of one bar.
    :return: Bars above the bottom margin; the legend in the margin does not count.
    """
    bottom = page.rect.height - MARGIN_MM * PT_PER_MM * page.rect.width / (297 * PT_PER_MM)
    count = 0
    last: pymupdf.Rect | None = None
    for rect in filled(page, color):
        if rect.y0 > bottom:
            continue
        joined = (
            color == GAP_RGB
            and last is not None
            and abs(rect.x0 - last.x0) < 0.01
            and 1.0 <= rect.y0 - last.y1 <= STRIPE[1] * size + 0.01
        )
        if not joined:
            count += 1
        last = rect
    return count


def content(document: pymupdf.Document) -> list[bytes]:
    """Reads the drawing commands of every page, the same for the same drawing.

    The bytes of the file differ from run to run (document id, font subsets), the commands not.

    :param document: The PDF.
    :return: The content stream of each page.
    """
    return [page.read_contents() for page in document]


def staffed_day(db: Session, group: Group, project: PlanningProject) -> dict[str, object]:
    """Adds a day of five shifts in five areas, filled in every way the overview counts.

    - ``Kasse``: needs 3, one person firm: 2 missing;
    - ``Ausschank``: needs 2, two people: full;
    - ``Grill``: needs 3, a placeholder of 2 and one "vorläufig": full;
    - ``Kuchen``: needs 1, nobody: 1 missing;
    - ``Spülen``: needs 6, one person of every answer and one without a request: 1 missing.

    :param db: Database session.
    :param group: The group.
    :param project: The project.
    :return: The people by their answer (``none`` for no request).
    """
    day = create_day(db, group, project, DayValues(FEST, ShiftDayKind.EVENT))

    def shift(name: str, needed: int):  # noqa: ANN202 - the shift model
        """Adds an area with one shift.

        :param name: Name of the area.
        :param needed: Places needed.
        :return: The shift.
        """
        area = create_area(db, group, project, AreaValues(name))
        return create_shift(
            db, group, project, ShiftValues(area.id, day.id, time(10), time(14), False, needed)
        )

    def person(name: str):  # noqa: ANN202 - the person model
        """Adds a person of the card index.

        :param name: Last name.
        :return: The person.
        """
        return create_person(db, group, PersonValues(first_name="Mia", last_name=name))

    cash, bar, grill, _cake, wash = (
        shift("Kasse", 3),
        shift("Ausschank", 2),
        shift("Grill", 3),
        shift("Kuchen", 1),
        shift("Spülen", 6),
    )
    people = {
        answer: person(f"Antwort{answer.capitalize()}")
        for answer in ("none", "open", "asked", "yes", "no")
    }
    for answer, status in (
        ("open", RequestStatus.OPEN),
        ("asked", RequestStatus.ASKED),
        ("yes", RequestStatus.YES),
        ("no", RequestStatus.NO),
    ):
        add_requests(db, group, project, [people[answer].id], status=status)
    firm = [person(f"Fest{number}") for number in range(4)]
    add_requests(db, group, project, [each.id for each in firm], status=RequestStatus.YES)
    add_assignment(db, group, cash, AssignmentValues(person_id=firm[0].id))
    add_assignment(db, group, bar, AssignmentValues(person_id=firm[1].id))
    add_assignment(db, group, bar, AssignmentValues(person_id=firm[2].id))
    add_assignment(
        db, group, grill, AssignmentValues(placeholder="Brassband Musterhausen", places=2)
    )
    add_assignment(db, group, grill, AssignmentValues(person_id=firm[3].id, tentative=True))
    for each in people.values():
        add_assignment(db, group, wash, AssignmentValues(person_id=each.id))
    db.commit()
    return people


def test_without_marks_the_pdf_draws_the_same_as_before(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Marks switched off draw exactly what the PDF drew before #614: no bar, no legend."""
    staffed_day(db_session, group, project)

    before = draw(db_session, group, project)
    off = draw(db_session, group, project, marks=PlanMarks())

    assert content(off) == content(before)
    page = off[0]
    assert not filled(page, GAP_RGB) and not filled(page, UNASKED_RGB)
    text = page.get_text()
    assert "fehlen" not in text and "noch nicht gefragt" not in text


def test_red_bar_only_where_people_are_missing_with_their_number(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Kasse (2 missing), Kuchen and Spülen (1 each) are red; full, placeholder and "?" are not."""
    staffed_day(db_session, group, project)

    document = draw(db_session, group, project, marks=PlanMarks(gaps=True))

    page = document[0]
    text = page.get_text()
    assert bars(page, GAP_RGB) == 3
    assert "? ? 2 fehlen" in text and text.count("? 1 fehlt") == 2
    assert not filled(page, UNASKED_RGB)
    # The "?" line of each of the three shifts stands on a dark red highlight, in white
    assert len(filled(page, GAP_MARK_RGB)) == 3 + 1  # three lines and the legend
    assert "Schicht mit fehlenden Plätzen" in text and "noch nicht gefragt" not in text
    missing = [span for span in spans(document) if re.search(r"\d fehl", span["text"])]
    assert len(missing) == 3 and all(span["color"] == 0xFFFFFF for span in missing)


def test_yellow_bar_for_people_without_request_or_still_open(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """No request and "offen" are yellow; angefragt, zugesagt, abgesagt and placeholders not."""
    people = staffed_day(db_session, group, project)

    document = draw(
        db_session, group, project, marks=PlanMarks(asked=asked_people(db_session, project))
    )

    page = document[0]
    assert bars(page, UNASKED_RGB) == 2
    assert not filled(page, GAP_RGB)
    # The last name of each highlight in the table ("Mia Antwort…") is the person it marks, the
    # highlight covers the whole name
    marked = {
        word[4]
        for rect in filled(page, UNASKED_RGB)
        for word in page.get_text("words")
        if abs((word[1] + word[3]) / 2 - (rect.y0 + rect.y1) / 2) < 3
        and rect.x0 <= word[0]
        and word[2] <= rect.x1
        and word[4].startswith("Antwort")
    }
    assert marked == {"AntwortNone", "AntwortOpen"}
    assert set(people) == {"none", "open", "asked", "yes", "no"}
    assert "noch nicht gefragt" in page.get_text()


def test_marks_keep_a_full_day_on_one_page(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Red and yellow on every shift of a full A3 day and a normal A4 day add no page."""
    fill_day(db_session, group, project, FEST, areas=12, blocks=6, helpers=60)
    fill_day(db_session, group, project, FEST + timedelta(days=1), areas=8, blocks=5, helpers=40)
    for view in shift_plan(db_session, group, project).views:
        # Every shift misses 12 people, so every "?" line gets as wide as it can
        view.shift.needed = view.figures.filled + 12
    db_session.commit()
    marks = PlanMarks(gaps=True, asked=frozenset())

    for paper, day in ((Paper.A3, FEST), (Paper.A4, FEST + timedelta(days=1))):
        plan = shift_plan(db_session, group, project)
        grids = [plan.grid(each) for each in plan.days if each.day == day]
        plain = render_shift_plan(grids, project.name, group.name, FEST, paper=paper)
        marked = render_shift_plan(grids, project.name, group.name, FEST, paper=paper, marks=marks)
        assert pymupdf.open(stream=plain, filetype="pdf").page_count == 1
        document = pymupdf.open(stream=marked, filetype="pdf")
        assert document.page_count == 1, paper
        shifts = sum(len(views) for _slot, cells in grids[0].rows for views in cells.values())
        assert bars(document[0], GAP_RGB, size=20) == shifts
        # One highlight per line of a "?" line, more where it wraps, and the legend
        assert len(filled(document[0], GAP_MARK_RGB)) >= shifts + 1
        assert filled(document[0], UNASKED_RGB)
        assert min(span["size"] for span in spans(document)) >= MIN_SIZE - 0.01


def test_page_print_view_and_api_mark_yellow_only_for_helper_rights(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
) -> None:
    """Page, print view and API mark red for all readers, yellow with organisation.helfer."""
    staffed_day(db_session, group, project)
    member = add_member(db_session, group, make_user(db_session, "Max Mitglied"), Role.MEMBER)
    editor = add_member(db_session, group, make_user(db_session, "Ella Orga"), Role.EDITOR)
    api_member(db_session, group, Role.MEMBER)
    api_member(db_session, group, Role.EDITOR, subject="sub-api-editor")
    db_session.commit()
    params = {"day": FEST.isoformat(), "marks": "both"}

    def colours(data: bytes) -> tuple[bool, bool]:
        """Tells which marks a PDF has.

        :param data: The PDF.
        :return: Red and yellow found.
        """
        page = pymupdf.open(stream=data, filetype="pdf")[0]
        return bool(filled(page, GAP_RGB)), bool(filled(page, UNASKED_RGB))

    log_in(client, member.user, settings)
    pdf = client.get(f"{ORG}/projects/{project.id}/shifts.pdf", params=params)
    view = client.get(f"{ORG}/projects/{project.id}/shifts/print", params=params)
    plain = client.get(f"{ORG}/projects/{project.id}/shifts/print", params={"day": FEST})
    assert colours(pdf.content) == (True, False)
    assert 'class="gap"' in view.text and 'class="unasked"' not in view.text
    assert "Lücken markieren" in view.text and "noch nicht gefragt" not in view.text
    assert 'class="gap"' not in plain.text and "shift-legend" not in plain.text
    assert "marks=both" in plain.text

    api = f"{API}/projects/{project.id}/shift-plan.pdf"
    headers = bearer(idp.token())
    assert colours(client.get(api, params=params, headers=headers).content) == (True, False)
    assert colours(client.get(api, headers=headers).content) == (False, False)
    wrong = client.get(api, params={"marks": "red"}, headers=headers)
    assert wrong.status_code == 422
    with_rights = bearer(idp.token(sub="sub-api-editor"))
    assert colours(client.get(api, params=params, headers=with_rights).content) == (True, True)

    log_in(client, editor.user, settings)
    pdf = client.get(f"{ORG}/projects/{project.id}/shifts.pdf", params=params)
    view = client.get(f"{ORG}/projects/{project.id}/shifts/print", params=params)
    unasked = client.get(
        f"{ORG}/projects/{project.id}/shifts.pdf", params={**params, "marks": "unasked"}
    )
    assert colours(pdf.content) == (True, True)
    assert colours(unasked.content) == (False, True)
    assert view.text.count('class="unasked"') == 2 and "2 fehlen" in view.text
    assert "Lücken und ungefragte Personen markieren" in view.text
    assert "shift-legend" in view.text and "noch nicht gefragt" in view.text


def test_shift_plan_links_the_working_copy_from_the_open_view(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    client: TestClient,
    settings: Settings,
) -> None:
    """The plan prints the sheet to hang up; "Nur offene" prints the working copy with marks."""
    staffed_day(db_session, group, project)
    member = add_member(db_session, group, make_user(db_session, "Max Mitglied"), Role.MEMBER)
    db_session.commit()
    log_in(client, member.user, settings)

    plain = client.get(f"{ORG}/projects/{project.id}/shifts", params={"day": FEST})
    working = client.get(f"{ORG}/projects/{project.id}/shifts", params={"day": FEST, "open": 1})

    assert "marks=both" not in plain.text
    assert f"print?day={FEST.isoformat()}&amp;marks=both" in working.text
    assert f".pdf?day={FEST.isoformat()}&amp;marks=both" in working.text


def test_marks_follow_a_block_cut_over_pages(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """A block longer than a page keeps its red bar on every page and a yellow bar per name."""
    fill_day(db_session, group, project, FEST, areas=1, blocks=1, helpers=260, stacked=3)
    for view in shift_plan(db_session, group, project).views:
        view.shift.needed = view.figures.filled + 1
    db_session.commit()

    document = draw(db_session, group, project, marks=PlanMarks(gaps=True, asked=frozenset()))

    assert document.page_count > 1
    names = 0
    for page in document:
        assert bars(page, GAP_RGB, size=10) >= 1
        bottom = page.rect.height - MARGIN_MM * PT_PER_MM
        assert all(rect.y1 <= bottom + 0.5 for rect in filled(page, GAP_RGB) if rect.y0 < bottom)
        names += bars(page, UNASKED_RGB)
    assert names >= 260


def test_a_day_that_fits_only_without_the_number_drops_it(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When "2 fehlen" would push the day onto a second page, the PDF keeps the bars only."""

    staffed_day(db_session, group, project)
    fitting = shift_pdf._fitting_table

    def without_room_for_the_number(drawing, grid, columns):  # noqa: ANN001, ANN202
        """Lets nothing with the number missing fit, as on a day at its limit.

        :param drawing: The document.
        :param grid: The day.
        :param columns: Its content.
        :return: ``None`` while a line holds the number, else the real layout.
        """
        lines = [line for _time, cells in columns.cells for cell in cells for line in cell]
        if any(re.search(r"\d fehl", line.text) for line in lines):
            return None
        return fitting(drawing, grid, columns)

    monkeypatch.setattr(shift_pdf, "_fitting_table", without_room_for_the_number)

    document = draw(db_session, group, project, marks=PlanMarks(gaps=True))

    assert document.page_count == 1
    assert bars(document[0], GAP_RGB) == 3
    # The "?" lines keep their highlight without the number
    assert len(filled(document[0], GAP_MARK_RGB)) == 3 + 1
    assert not re.search(r"\d fehl", document[0].get_text())


def test_pages_stay_balanced_and_draw_the_same_with_keep_balanced(
    db_session: Session, group: Group, project: PlanningProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``keep_balanced`` leaves wrapped, balanced pages and the same text as without it (#781)."""
    fill_day(db_session, group, project, FEST, areas=12, blocks=6, helpers=60)
    fill_day(db_session, group, project, FEST + timedelta(days=1), areas=8, blocks=5, helpers=40)

    kept = draw(db_session, group, project, Paper.A3)
    monkeypatch.setattr(shift_pdf, "keep_balanced", lambda page: page)
    plain = draw(db_session, group, project, Paper.A3)

    assert kept.page_count == plain.page_count == 2
    for page in kept:
        assert page.is_wrapped
        assert page._count_q_balance() == (0, 0)
    assert [page.get_text() for page in kept] == [page.get_text() for page in plain]
