# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the PDF of the agenda and the minutes of a committee meeting (#599).

The central test of the issue: the version without confidential items holds no text of a
confidential item, task, decision or document name, whoever asks for it. Further: the two versions
differ in the file name, the watermark "Entwurf" stands on minutes that are not closed only, the
options work, long agendas run over pages, English groups get English texts and the routes answer
200, 403 and 404 as the rights say.
"""

from datetime import date

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import (
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_group,
)
from tests.helpers import log_in
from tests.test_ausschuss_meeting_pages import sign_in, with_permissions
from tutti.access import load_group_context
from tutti.config import Settings
from tutti.groups.roles import COMMITTEE_KEY, standard_role
from tutti.i18n import reset_language, set_language
from tutti.models import AttendanceStatus, CommitteeMeeting, Group, MeetingStatus, Role
from tutti.modules.ausschuss.access import CONFIDENTIAL, READ
from tutti.modules.ausschuss.common import Person
from tutti.modules.ausschuss.decisions import DecisionValues, create_decision
from tutti.modules.ausschuss.meetings import (
    close_meeting,
    expect_seats,
    remove_attendance,
    set_attendance,
)
from tutti.modules.ausschuss.offices import OfficeValues, create_office
from tutti.modules.ausschuss.pdf import (
    ConfidentialRequired,
    PdfOptions,
    agenda_pdf,
    minutes_pdf,
    pdf_filename,
)
from tutti.modules.ausschuss.seats import SeatValues, create_seat
from tutti.modules.ausschuss.tasks import AssigneeValues, TaskValues, create_task

WEB = "/g/beispiel/committee/meetings"
API = "/api/v1/g/beispiel/committee/meetings"
SECRET = "Gehalt der Dirigentin"
SECRET_PREPARATION = "Vorschlag Abfindung Kassier"
SECRET_RESULT = "Einigung auf Pauschale"
SECRET_TASK = "Vertrag Dirigentin prüfen"
SECRET_DECISION = "Kündigung Hausmeister beschlossen"
PUBLIC = "Probenraum"
PUBLIC_TASK = "Schlüssel besorgen"
PUBLIC_DECISION = "Probenraum wird gemietet"
LAST_PUBLIC = "Jahresplanung"
EMPTY_RUBRIC = "Leere Rubrik Marketing"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module Ausschuss switched on.

    :return: The group.
    """
    group = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    group.enabled_modules = [*group.enabled_modules, "ausschuss"]
    db_session.commit()
    return group


@pytest.fixture
def meeting(db_session: Session, group: Group) -> CommitteeMeeting:
    """Creates a meeting with public and confidential items, tasks, decisions and an empty rubric.

    The order is public, confidential, public, so the numbers of the version without confidential
    items show whether the gap is closed.

    :return: The meeting, status ``planned``.
    """
    meeting = make_committee_meeting(db_session, group, date(2027, 5, 12), title="Sitzung Mai")
    section = make_committee_section(db_session, group, meeting, "Vorstand")
    public = make_committee_item(db_session, group, section, PUBLIC)
    public.preparation = "Das **Angebot** liegt vor.\n\n- Miete 200 Euro\n- Kaution 400 Euro"
    public.result = "Wir mieten den Raum."
    secret = make_committee_item(db_session, group, section, SECRET, confidential=True)
    secret.preparation = SECRET_PREPARATION
    secret.result = SECRET_RESULT
    make_committee_item(db_session, group, section, LAST_PUBLIC)
    make_committee_section(db_session, group, meeting, EMPTY_RUBRIC)
    create_decision(
        db_session, group, meeting, DecisionValues(text=PUBLIC_DECISION, item_id=public.id)
    )
    create_decision(
        db_session, group, meeting, DecisionValues(text=SECRET_DECISION, item_id=secret.id)
    )
    create_task(
        db_session,
        group,
        meeting,
        TaskValues(
            title=PUBLIC_TASK,
            item_id=public.id,
            due_on=date(2027, 6, 1),
            assignees=(AssigneeValues(person=Person(name="Anna Beispiel")),),
        ),
    )
    create_task(db_session, group, meeting, TaskValues(title=SECRET_TASK, item_id=secret.id))
    db_session.commit()
    return meeting


@pytest.fixture
def full_ctx(db_session: Session, group: Group):  # noqa: ANN201
    """Gives the context of a member with the right for confidential items.

    :return: The group context.
    """
    user, _membership = with_permissions(db_session, group, "Vera Vertraut", READ, CONFIDENTIAL)
    return load_group_context(group.slug, user, db_session)


@pytest.fixture
def plain_ctx(db_session: Session, group: Group):  # noqa: ANN201
    """Gives the context of a member who reads but holds no right for confidential items.

    :return: The group context.
    """
    user, _membership = with_permissions(db_session, group, "Lena Lesend", READ)
    return load_group_context(group.slug, user, db_session)


def text_of(content: bytes) -> str:
    """Reads all text of a PDF, with its metadata.

    :param content: The PDF file.
    :return: Page text and metadata as one string.
    """
    document = pymupdf.open(stream=content, filetype="pdf")
    return " ".join(page.get_text() for page in document) + " " + str(document.metadata)


def collapse(text: str) -> str:
    """Joins the lines of extracted text, so a title wrapped over lines is still found.

    :param text: Extracted text.
    :return: The text with every run of white space as one space.
    """
    return " ".join(text.split())


def close(db: Session, meeting: CommitteeMeeting, ctx) -> None:  # noqa: ANN001
    """Takes the meeting through review to ``final``, writing its snapshot.

    :param db: Database session.
    :param meeting: The meeting.
    :param ctx: Context whose user closes.
    """
    meeting.status = MeetingStatus.REVIEW
    close_meeting(db, meeting, ctx.user, require_signatures=False)
    db.commit()


def test_the_minutes_open_with_title_rubrics_items_and_both_tables(
    db_session: Session, settings: Settings, meeting: CommitteeMeeting, full_ctx
) -> None:
    """The PDF has the title, numbered rubric and items, the formatted text and the tables."""
    close(db_session, meeting, full_ctx)

    content, _name = minutes_pdf(
        db_session, full_ctx, meeting, confidential=True, settings=settings
    )

    document = pymupdf.open(stream=content, filetype="pdf")
    assert document.page_count >= 1
    text = collapse(text_of(content))
    for expected in (
        "Sitzung Mai",
        "1 Vorstand",
        "1.1",
        PUBLIC,
        "Angebot",  # bold word of the preparation
        "Miete 200 Euro",  # list item
        "Wir mieten den Raum.",
        "Aufgaben",
        PUBLIC_TASK,
        "Anna Beispiel",
        "01.06.2027",
        "Beschlüsse",
        PUBLIC_DECISION,
        "2027-001",
    ):
        assert expected in text


def test_the_version_without_confidential_items_holds_no_confidential_text(
    db_session: Session, settings: Settings, meeting: CommitteeMeeting, full_ctx
) -> None:
    """Title, preparation, result, task and decision of the confidential item are in the full
    version and nowhere in the other, for the agenda and the minutes, open and closed."""
    secrets = (SECRET, SECRET_PREPARATION, SECRET_RESULT, SECRET_TASK, SECRET_DECISION)
    for closed in (False, True):
        if closed:
            close(db_session, meeting, full_ctx)
        for make in (agenda_pdf, minutes_pdf):
            full = collapse(
                text_of(
                    make(db_session, full_ctx, meeting, confidential=True, settings=settings)[0]
                )
            )
            plain = collapse(
                text_of(
                    make(db_session, full_ctx, meeting, confidential=False, settings=settings)[0]
                )
            )
            assert SECRET in full
            assert all(secret not in plain for secret in secrets)
            assert PUBLIC in plain


def test_the_numbers_of_the_version_without_confidential_items_have_no_gap(
    db_session: Session, settings: Settings, meeting: CommitteeMeeting, full_ctx
) -> None:
    """The item after the confidential one is 1.2 there and 1.3 in the full version."""
    full = collapse(
        text_of(minutes_pdf(db_session, full_ctx, meeting, confidential=True, settings=settings)[0])
    )
    plain = collapse(
        text_of(
            minutes_pdf(db_session, full_ctx, meeting, confidential=False, settings=settings)[0]
        )
    )

    assert "1.3 " + LAST_PUBLIC in full
    assert "1.2 " + LAST_PUBLIC in plain
    assert "1.3" not in plain


def test_the_full_version_without_the_right_is_refused_by_the_function(
    db_session: Session, settings: Settings, meeting: CommitteeMeeting, plain_ctx
) -> None:
    """The functions never trust the parameter: ``confidential=True`` needs the right."""
    with pytest.raises(ConfidentialRequired):
        minutes_pdf(db_session, plain_ctx, meeting, confidential=True, settings=settings)
    with pytest.raises(ConfidentialRequired):
        agenda_pdf(db_session, plain_ctx, meeting, confidential=True, settings=settings)
    content, _name = minutes_pdf(
        db_session, plain_ctx, meeting, confidential=False, settings=settings
    )
    assert SECRET not in text_of(content)


def test_the_file_name_tells_the_versions_apart(
    db_session: Session, settings: Settings, meeting: CommitteeMeeting, full_ctx
) -> None:
    """``2027_05_12_Ausschusssitzung.pdf`` for the full one, ``…_ohne_Vertrauliches.pdf`` else."""
    assert pdf_filename(meeting, confidential=True) == "2027_05_12_Ausschusssitzung.pdf"
    assert (
        minutes_pdf(db_session, full_ctx, meeting, confidential=True, settings=settings)[1]
        == "2027_05_12_Ausschusssitzung.pdf"
    )
    assert (
        agenda_pdf(db_session, full_ctx, meeting, confidential=False, settings=settings)[1]
        == "2027_05_12_Ausschusssitzung_ohne_Vertrauliches.pdf"
    )


def test_the_watermark_stands_on_minutes_that_are_not_closed_only(
    db_session: Session, settings: Settings, meeting: CommitteeMeeting, full_ctx
) -> None:
    """ "ENTWURF" is on every page until the status is ``final``; an agenda has none."""
    opened = text_of(
        minutes_pdf(db_session, full_ctx, meeting, confidential=True, settings=settings)[0]
    )
    agenda = text_of(
        agenda_pdf(db_session, full_ctx, meeting, confidential=True, settings=settings)[0]
    )
    close(db_session, meeting, full_ctx)
    closed = text_of(
        minutes_pdf(db_session, full_ctx, meeting, confidential=True, settings=settings)[0]
    )

    assert "ENTWURF" in opened
    assert "ENTWURF" not in agenda
    assert "ENTWURF" not in closed


def test_the_options_work(
    db_session: Session, settings: Settings, meeting: CommitteeMeeting, full_ctx
) -> None:
    """Empty rubrics, the preparation and the lines to sign follow the options."""

    def draw(**options: bool) -> str:
        content = minutes_pdf(
            db_session,
            full_ctx,
            meeting,
            confidential=True,
            options=PdfOptions(**options),
            settings=settings,
        )[0]
        return collapse(text_of(content))

    default = draw()
    assert EMPTY_RUBRIC in default
    assert "Miete 200 Euro" in default
    assert "Unterschriften" not in default

    assert EMPTY_RUBRIC not in draw(hide_empty=True)
    assert "Miete 200 Euro" not in draw(omit_preparation=True)
    assert "Wir mieten den Raum." in draw(omit_preparation=True)
    signed = draw(signature_lines=True)
    assert "Unterschriften" in signed and "Sitzungsleitung" in signed


def test_a_long_agenda_runs_over_pages_and_keeps_every_item(
    db_session: Session, group: Group, settings: Settings, full_ctx
) -> None:
    """Many items and a long text make several pages with the page number, nothing is lost."""
    meeting = make_committee_meeting(db_session, group, date(2027, 6, 9), title="Lange Sitzung")
    section = make_committee_section(db_session, group, meeting, "Alles")
    for number in range(1, 81):
        item = make_committee_item(db_session, group, section, f"Punkt Nummer {number}")
        item.preparation = "Ein Satz, der lang genug ist, um umgebrochen zu werden. " * 6
    db_session.commit()

    content, _name = agenda_pdf(
        db_session, full_ctx, meeting, confidential=False, settings=settings
    )

    document = pymupdf.open(stream=content, filetype="pdf")
    assert document.page_count >= 4
    text = collapse(text_of(content))
    assert "Punkt Nummer 1 " in text and "Punkt Nummer 80" in text
    assert f"Seite {document.page_count} von {document.page_count}" in text


def test_a_word_wider_than_the_page_is_wrapped(
    db_session: Session, group: Group, settings: Settings, full_ctx
) -> None:
    """A long word without spaces (an address) breaks letter by letter and stays whole."""
    meeting = make_committee_meeting(db_session, group, date(2027, 6, 9), title="Sitzung")
    section = make_committee_section(db_session, group, meeting, "Alles")
    item = make_committee_item(db_session, group, section, "Link")
    word = "https://example.org/" + "a" * 160
    item.preparation = word
    db_session.commit()

    content, _name = agenda_pdf(
        db_session, full_ctx, meeting, confidential=False, settings=settings
    )

    document = pymupdf.open(stream=content, filetype="pdf")
    assert "".join(text_of(content).split()).count("a" * 160) == 1
    assert all(block[2] <= document[0].rect.width for block in document[0].get_text("blocks"))


def test_an_english_reader_gets_english_texts(
    db_session: Session, meeting: CommitteeMeeting, settings: Settings, full_ctx
) -> None:
    """Head, labels and table headings follow the language of the request."""
    token = set_language("en")
    try:
        agenda = collapse(
            text_of(
                agenda_pdf(db_session, full_ctx, meeting, confidential=False, settings=settings)[0]
            )
        )
        minutes = collapse(
            text_of(
                minutes_pdf(db_session, full_ctx, meeting, confidential=False, settings=settings)[0]
            )
        )
    finally:
        reset_language(token)

    assert "Agenda" in agenda and "Preparation" in agenda and "Tagesordnung" not in agenda
    assert "Minutes" in minutes and "Decisions" in minutes and "Beschlüsse" not in minutes


# --- Routes ---------------------------------------------------------------------------------


def test_the_pages_answer_the_pdf_with_its_file_name(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
) -> None:
    """A reader gets the version without confidential items, named for it, never cached."""
    sign_in(client, settings, db_session, group, READ)

    for kind in ("agenda", "minutes"):
        response = client.get(f"{WEB}/{meeting.id}/{kind}.pdf")

        assert response.status_code == 200
        assert response.headers["content-type"] == "application/pdf"
        assert (
            "2027_05_12_Ausschusssitzung_ohne_Vertrauliches.pdf"
            in response.headers["content-disposition"]
        )
        assert response.headers["cache-control"] == "private, no-store"
        assert SECRET not in text_of(response.content)


def test_the_full_version_needs_the_right_on_the_pages(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
) -> None:
    """``confidential=1`` is 403 without ``ausschuss.vertraulich`` and works with it."""
    sign_in(client, settings, db_session, group, READ)
    refused = client.get(f"{WEB}/{meeting.id}/minutes.pdf?confidential=true")
    assert refused.status_code == 403

    other = TestClient(client.app)
    user, _membership = with_permissions(db_session, group, "Vera", READ, CONFIDENTIAL)
    log_in(other, user, settings)
    allowed = other.get(f"{WEB}/{meeting.id}/minutes.pdf?confidential=true&hide_empty=1")
    assert allowed.status_code == 200
    assert "2027_05_12_Ausschusssitzung.pdf" in allowed.headers["content-disposition"]
    assert SECRET in collapse(text_of(allowed.content))


def test_the_pages_refuse_without_the_read_right_and_for_other_groups(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
) -> None:
    """403 without ``ausschuss.lesen``, 404 for a meeting of another group, 404 module off."""
    foreign = make_group(db_session, "fremd", "Brassband Musterhausen")
    foreign.enabled_modules = [*foreign.enabled_modules, "ausschuss"]
    foreign_meeting = make_committee_meeting(db_session, foreign, date(2027, 5, 12))
    sign_in(client, settings, db_session, group, READ)

    assert client.get(f"{WEB}/{foreign_meeting.id}/minutes.pdf").status_code == 404

    group.enabled_modules = [module for module in group.enabled_modules if module != "ausschuss"]
    db_session.commit()
    assert client.get(f"{WEB}/{meeting.id}/agenda.pdf").status_code == 404

    group.enabled_modules = [*group.enabled_modules, "ausschuss"]
    db_session.commit()
    nobody = TestClient(client.app)
    log_in(nobody, with_permissions(db_session, group, "Nina")[0], settings)
    assert nobody.get(f"{WEB}/{meeting.id}/agenda.pdf").status_code == 403


def test_the_api_answers_the_pdf_and_the_same_rights(
    client: TestClient,
    app,  # noqa: ANN001
    settings: Settings,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
) -> None:
    """The API gives the file; the full version is 403 without the right, 200 with it."""
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    member = api_member(db_session, group, Role.MEMBER, subject="sub-read")
    reader = bearer(fake.token(sub="sub-read", email="read@example.org"))
    role = with_permissions(db_session, group, "Rolle", READ)[1].roles
    member.roles = role
    db_session.commit()

    plain = client.get(f"{API}/{meeting.id}/minutes.pdf", headers=reader)
    assert plain.status_code == 200
    assert plain.headers["content-type"] == "application/pdf"
    assert SECRET not in text_of(plain.content)
    assert (
        client.get(f"{API}/{meeting.id}/minutes.pdf?confidential=true", headers=reader).status_code
        == 403
    )

    member.roles = [standard_role(db_session, group.id, COMMITTEE_KEY)]
    db_session.commit()
    full = client.get(f"{API}/{meeting.id}/agenda.pdf?confidential=true", headers=reader)
    assert full.status_code == 200
    assert SECRET in collapse(text_of(full.content))


def test_minutes_from_a_snapshot_of_the_first_layout_are_drawn(
    db_session: Session, settings: Settings, group: Group, full_ctx
) -> None:
    """A snapshot without blocks, preparation and topics (version 1) gives a PDF all the same."""
    from tests.test_ausschuss_minutes import _version_one_snapshot

    old = make_committee_meeting(db_session, group, date(2030, 5, 12), title="Alte Sitzung")
    old.status = MeetingStatus.FINAL
    old.snapshot = _version_one_snapshot(old)
    db_session.commit()

    content, _name = minutes_pdf(db_session, full_ctx, old, confidential=False, settings=settings)

    text = collapse(text_of(content))
    for expected in ("Vorstand", "Kasse", "Kaufen", "Aufgabe"):
        assert expected in text
    assert "Entwurf" not in text


def test_markdown_of_a_preparation_is_drawn_with_lists_quotes_code_and_links(
    db_session: Session, settings: Settings, group: Group, full_ctx
) -> None:
    """Nested and numbered lists (with their start), a quote, a code block and a link stay
    readable in the PDF; the link shows its text and its address."""
    meeting = make_committee_meeting(db_session, group, date(2027, 7, 1), title="Markdown")
    section = make_committee_section(db_session, group, meeting, "Vorstand")
    item = make_committee_item(db_session, group, section, "Formatierung")
    item.preparation = (
        "Einleitung\n\n"
        "- Erster Punkt\n"
        "  - Unterpunkt tief\n"
        "- Zweiter Punkt\n\n"
        "3. Dritter Schritt\n"
        "4. Vierter Schritt\n\n"
        "> Zitat der Satzung\n\n"
        "```\nCODE_ZEILE = 1\n```\n\n"
        "Siehe [Angebot online](https://example.org/angebot)."
    )
    db_session.commit()

    content, _name = agenda_pdf(
        db_session, full_ctx, meeting, confidential=False, settings=settings
    )

    document = pymupdf.open(stream=content, filetype="pdf")
    text = collapse(" ".join(page.get_text() for page in document))
    for expected in (
        "Erster Punkt",
        "Unterpunkt tief",
        "Zweiter Punkt",
        "3. Dritter Schritt",
        "4. Vierter Schritt",
        "Zitat der Satzung",
        "CODE_ZEILE = 1",
    ):
        assert expected in text
    assert "```" not in text and "[Angebot online]" not in text
    # On paper a link shows its address after the text
    assert "Angebot online (https://example.org/angebot)" in text


def test_the_agenda_names_the_line_up_of_the_meeting_day(
    db_session: Session, settings: Settings, group: Group, plain_ctx
) -> None:
    """The agenda of 2015 opened today does not say that today's committee was invited (#1088)."""
    meeting = make_committee_meeting(db_session, group, date(2015, 5, 12))
    for name, period in (
        ("Damals Dabei", {"active_to": date(2018, 1, 1)}),
        ("Heute Neu", {"active_from": date(2024, 1, 1)}),
    ):
        create_seat(db_session, group, SeatValues(Person(name=name), **period))
    db_session.commit()

    content, _name = agenda_pdf(
        db_session, plain_ctx, meeting, confidential=False, settings=settings
    )

    text = text_of(content)
    assert "Damals Dabei" in text and "Heute Neu" not in text


def test_the_agenda_invites_the_people_of_the_attendance_list(
    db_session: Session, settings: Settings, group: Group, plain_ctx
) -> None:
    """With offices only members of the committee are invited, not the auditors (#1452)."""
    offices = {
        name: create_office(db_session, group, OfficeValues(name, in_committee=belongs)).id
        for name, belongs in (("Kassier", True), ("Kassenprüfer", False))
    }
    for name, office_id in (
        ("Kira Kasse", offices["Kassier"]),
        ("Paul Prüfer", offices["Kassenprüfer"]),
        ("Ohne Amt", None),
    ):
        create_seat(db_session, group, SeatValues(Person(name=name), office_id=office_id))
    meeting = make_committee_meeting(db_session, group, date(2027, 6, 1))
    db_session.commit()

    def shown() -> set[str]:
        """Reads which of the people the agenda names."""
        content, _name = agenda_pdf(
            db_session, plain_ctx, meeting, confidential=False, settings=settings
        )
        text = text_of(content)
        names = ("Kira Kasse", "Paul Prüfer", "Ohne Amt", "Gerda Gast")
        assert all(text.count(name) <= 1 for name in names)
        return {name for name in names if name in text}

    # Without a list, as an imported meeting, the committee of that day
    assert shown() == {"Kira Kasse"}
    [expected] = expect_seats(db_session, group, meeting)
    assert expected.name == "Kira Kasse" and shown() == {"Kira Kasse"}
    # Added by hand and taken off the list
    for name in ("Paul Prüfer", "Gerda Gast"):
        set_attendance(db_session, group, meeting, Person(name=name), AttendanceStatus.GUEST)
    assert shown() == {"Kira Kasse", "Paul Prüfer", "Gerda Gast"}
    remove_attendance(db_session, expected)
    assert shown() == {"Paul Prüfer", "Gerda Gast"}
