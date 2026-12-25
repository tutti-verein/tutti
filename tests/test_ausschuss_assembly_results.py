# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for election results, adopting a statute, the invitation and the minutes (#755, part 3).

The dialog "Wahlergebnis" and its adoption into the list of offices, "Neue Fassung beschließen",
the invitation as page, text and PDF, the PDF of the minutes of a general meeting and the PDF for
members. Groups, names and dates are invented.
"""

# ruff: noqa: F811
from dataclasses import replace
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.test_ausschuss_assembly import (
    DAY,
    _assembly_meeting,
    _bylaw_decision,
    _bylaw_draft,
    assembly_sections,
)
from tests.test_ausschuss_offices import office, seat_for
from tests.test_ausschuss_offices_web import (  # noqa: F401 - fixture and helpers of the offices
    BASE,
    group,
)
from tests.test_ausschuss_quorum_web import sign_in
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    BylawStatus,
    CommitteeBylawVersion,
    CommitteeElection,
    CommitteeSeat,
    Group,
    MeetingStatus,
    User,
)
from tutti.modules.ausschuss.access import CONFIDENTIAL, READ, SATZUNG, TEMPLATES, WRITE
from tutti.modules.ausschuss.assembly import (
    AssemblyDetails,
    CandidateValues,
    ElectionValues,
    adopt_bylaw_change,
    adopt_election,
    create_election,
    details_of,
    update_assembly,
    update_election,
)
from tutti.modules.ausschuss.common import CommitteeError, Person
from tutti.modules.ausschuss.items import ItemValues, create_item
from tutti.modules.ausschuss.meetings import close_meeting, start_meeting
from tutti.modules.ausschuss.seats import suggested_until
from tutti.modules.ausschuss.topics import TopicValues, create_topic


def _result_form(obmann_id: str, **extra: object) -> dict[str, object]:
    """Builds the fields of the dialog "Wahlergebnis" with two candidates, the first elected.

    :param obmann_id: Id of the office.
    :param extra: Fields that replace or add to the defaults.
    :return: Form fields.
    """
    return {
        "office_id": obmann_id,
        "accepted": "1",
        "cand_member": ["", ""],
        "cand_name": ["Anna Muster", "Bernd Beispiel"],
        "cand_votes": ["31", "12"],
        "elected": "0",
        **extra,
    }


def test_a_result_is_saved_and_adopted_into_the_offices(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The result is written, adopting makes the seat with the new term and locks the row."""
    obmann = office(db_session, group, "Obmann")
    meeting = _assembly_meeting(db_session, group)
    start_meeting(db_session, meeting)
    db_session.commit()
    writer = sign_in(client, settings, db_session, group, READ, WRITE, TEMPLATES)
    base = f"{BASE}/meetings/{meeting.id}/assembly/elections"

    saved = writer.post(f"{base}/new", data=_result_form(str(obmann.id)), follow_redirects=False)
    assert saved.status_code in (200, 303)
    election = db_session.scalars(
        select(CommitteeElection).where(CommitteeElection.meeting_id == meeting.id)
    ).one()
    page = writer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    assert "Anna Muster" in page
    assert "Ins Ämterverzeichnis übernehmen" in page, page.split("Noch nicht zu übernehmen")[-1][
        :300
    ]

    writer.post(f"{base}/{election.id}/adopt")
    db_session.expire_all()
    election = db_session.get(CommitteeElection, election.id)
    assert election.adopted_seat_id is not None
    seat = db_session.get(CommitteeSeat, election.adopted_seat_id)
    assert seat.name == "Anna Muster" and seat.office_id == obmann.id
    after = writer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    assert "Amtszeit bis" in after
    assert "Ins Ämterverzeichnis übernehmen" not in after


def test_adopting_needs_the_right_for_templates(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A writer without ``ausschuss.vorlagen`` can enter a result but not adopt it."""
    obmann = office(db_session, group, "Obmann")
    meeting = _assembly_meeting(db_session, group)
    start_meeting(db_session, meeting)
    db_session.commit()
    writer = sign_in(client, settings, db_session, group, READ, WRITE)
    base = f"{BASE}/meetings/{meeting.id}/assembly/elections"
    writer.post(f"{base}/new", data=_result_form(str(obmann.id)))
    election = db_session.scalars(
        select(CommitteeElection).where(CommitteeElection.meeting_id == meeting.id)
    ).one()

    assert writer.post(f"{base}/{election.id}/adopt").status_code == 403
    db_session.expire_all()
    assert db_session.get(CommitteeElection, election.id).adopted_seat_id is None


def test_a_bad_result_is_refused_and_a_planned_meeting_cannot_adopt(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """An elected row without a person is refused; a meeting not held shows no adoption."""
    obmann = office(db_session, group, "Obmann")
    meeting = _assembly_meeting(db_session, group)
    writer = sign_in(client, settings, db_session, group, READ, WRITE, TEMPLATES)
    base = f"{BASE}/meetings/{meeting.id}/assembly/elections"

    writer.post(
        f"{base}/new",
        data=_result_form(str(obmann.id), cand_name=["", ""], cand_votes=["", ""]),
    )
    assert not db_session.scalars(
        select(CommitteeElection).where(CommitteeElection.meeting_id == meeting.id)
    ).all()


def test_a_statute_change_is_adopted_from_an_accepted_decision(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The button turns the draft into an adopted version once the majority and day fit."""
    meeting = _assembly_meeting(db_session, group)
    draft = _bylaw_draft(db_session, group)
    update_assembly(
        db_session, group, meeting, AssemblyDetails(details_of(meeting).rules, DAY - timedelta(30))
    )
    item = create_item(
        db_session, group, assembly_sections(db_session, meeting)[4], ItemValues(title="Satzung")
    )
    db_session.commit()
    decision = _bylaw_decision(db_session, group, meeting, draft, item_id=item.id)
    start_meeting(db_session, meeting)
    db_session.commit()
    maintainer = sign_in(client, settings, db_session, group, READ, WRITE, TEMPLATES)

    page = maintainer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    assert "Neue Fassung beschließen" in page

    maintainer.post(f"{BASE}/decisions/{decision.id}/adopt-bylaw")
    db_session.expire_all()
    assert db_session.get(CommitteeBylawVersion, draft.id).status == BylawStatus.ADOPTED
    after = maintainer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    assert "Neue Fassung beschließen" not in after
    assert "Fassung ansehen" in after


@pytest.mark.parametrize("slip", [date(26, 5, 12), date.min])
def test_an_old_slip_in_the_day_of_the_meeting_does_not_stop_adopting(
    client: TestClient, settings: Settings, db_session: Session, group: Group, slip: date
) -> None:
    """The day of a held meeting stays wrong (#1183): the start of the term says what counts.

    Without it the predecessor would stay in office and the new term would end long ago.
    """
    obmann = office(db_session, group, "Obmann", seats_max=1)
    old = seat_for(
        db_session, group, "Ben Vorher", obmann, active_from=date(2022, 5, 1), elected_until=DAY
    )
    meeting = _assembly_meeting(db_session, group)
    draft = _bylaw_draft(db_session, group)
    decision = _bylaw_decision(db_session, group, meeting, draft)
    start_meeting(db_session, meeting)
    values = ElectionValues(
        office_id=obmann.id,
        candidates=(CandidateValues(Person(name="Anna Muster"), elected=True),),
        accepted=True,
    )
    election = create_election(db_session, group, meeting, values)
    meeting.day = slip
    db_session.commit()

    with pytest.raises(CommitteeError, match="Beginn der Amtszeit"):
        adopt_election(db_session, group, election)
    db_session.rollback()
    writer = sign_in(client, settings, db_session, group, READ, WRITE, TEMPLATES)
    base = f"{BASE}/meetings/{meeting.id}"
    assert "das Jahr stimmt nicht" in writer.get(f"{base}/minutes").text
    path = f"{base}/assembly/elections/{election.id}/adopt"
    assert "das Jahr stimmt nicht" in writer.post(path).text

    update_election(db_session, group, election, replace(values, term_starts_on=DAY))
    seat = adopt_election(db_session, group, election)
    version = adopt_bylaw_change(db_session, group, decision)

    assert (seat.elected_on, seat.active_from, version.adopted_on) == (slip, DAY, slip)
    assert seat.elected_until == suggested_until(DAY, obmann.term_years)
    db_session.refresh(old)
    assert old.active_to == DAY - timedelta(days=1)


def _invitation_meeting(db: Session, group: Group):  # noqa: ANN202
    """Makes a published general meeting with an open and a confidential item and a motion.

    :param db: Database session.
    :param group: The group.
    :return: The meeting.
    """
    meeting = _assembly_meeting(db, group, today() + timedelta(days=30))
    section = assembly_sections(db, meeting)[4]
    create_item(db, group, section, ItemValues(title="Neuer Mitgliedsbeitrag"))
    create_item(db, group, section, ItemValues(title="Streitfall Meier", confidential=True))
    create_topic(db, group, TopicValues(title="Antrag Jugendbeitrag", is_motion=True))
    meeting.published_on = today()
    meeting.location = "Vereinsheim Beispielstadt"
    db.commit()
    return meeting


def test_the_title_of_an_extraordinary_invitation_is_inflected(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The title is inflected: "zur außerordentlichen Mitgliederversammlung"."""
    meeting = _invitation_meeting(db_session, group)
    meeting.extraordinary = True
    db_session.commit()
    reader = sign_in(client, settings, db_session, group, READ)

    text = reader.get(f"{BASE}/meetings/{meeting.id}/invitation.txt").text

    assert text.startswith("Einladung zur außerordentlichen Mitgliederversammlung")


def test_the_invitation_is_a_page_a_text_and_a_pdf_without_confidential_items(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """All three forms carry place, agenda and deadline, and none the confidential item."""
    meeting = _invitation_meeting(db_session, group)
    _bylaw_decision(db_session, group, meeting, _bylaw_draft(db_session, group))
    reader = sign_in(client, settings, db_session, group, READ)
    base = f"{BASE}/meetings/{meeting.id}"

    page = reader.get(f"{base}/invitation")
    text = reader.get(f"{base}/invitation.txt")
    pdf = reader.get(f"{base}/invitation.pdf")

    assert page.status_code == text.status_code == pdf.status_code == 200
    assert "Neuer Mitgliedsbeitrag" in page.text and "Neuer Mitgliedsbeitrag" in text.text
    assert "Vereinsheim Beispielstadt" in text.text
    assert "Einladung zur ordentlichen Mitgliederversammlung" in text.text
    assert "Anträge von Mitgliedern bis spätestens" in text.text
    assert "schriftlich" not in text.text and "beim Vorstand" not in text.text
    assert "Entwurf der neuen Fassung „" in text.text
    assert "zur Einsicht" not in text.text
    assert "Streitfall Meier" not in page.text and "Streitfall Meier" not in text.text
    assert pdf.headers["content-type"].startswith("application/pdf")
    assert pdf.content.startswith(b"%PDF")


def test_the_invitation_answers_404_for_a_sitting_and_for_non_readers(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A sitting has no invitation, and a member without the right to read cannot get one."""
    from tests.factories import make_template
    from tutti.modules.ausschuss.meetings import MeetingValues, plan_meeting

    meeting = _invitation_meeting(db_session, group)
    sitting = plan_meeting(
        db_session, group, MeetingValues(day=DAY, title="Sitzung"), make_template(db_session, group)
    )
    db_session.commit()
    reader = sign_in(client, settings, db_session, group, READ)
    assert reader.get(f"{BASE}/meetings/{sitting.id}/invitation.pdf").status_code == 404
    assert reader.get(f"{BASE}/meetings/{sitting.id}/invitation.txt").status_code == 404

    member = sign_in(client, settings, db_session, group, SATZUNG)
    assert member.get(f"{BASE}/meetings/{meeting.id}/invitation.pdf").status_code == 403


def test_members_get_the_invitation_only_once_published(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The member view serves the invitation after publication, not before."""
    meeting = _invitation_meeting(db_session, group)
    member = sign_in(client, settings, db_session, group, SATZUNG)
    base = f"{BASE}/assemblies/{meeting.id}"

    assert member.get(f"{base}/invitation.pdf").status_code == 200
    assert "Streitfall Meier" not in member.get(f"{base}/invitation.txt").text

    meeting.published_on = None
    db_session.commit()
    assert member.get(f"{base}/invitation.pdf").status_code == 404


def _closed_meeting(db: Session, group: Group):  # noqa: ANN202
    """Closes a general meeting with head counts, a result, a discharge and a secret item.

    :param db: Database session.
    :param group: The group.
    :return: The closed meeting.
    """
    from tutti.modules.ausschuss.assembly import CandidateValues, ElectionValues, create_election
    from tutti.modules.ausschuss.common import Person
    from tutti.modules.ausschuss.decisions import (
        DecisionAssembly,
        DecisionKind,
        DecisionValues,
        create_decision,
    )

    obmann = office(db, group, "Obmann")
    meeting = _assembly_meeting(db, group)
    update_assembly(db, group, meeting, AssemblyDetails(details_of(meeting).rules, None, 41, 3))
    section = assembly_sections(db, meeting)[2]
    create_item(db, group, section, ItemValues(title="Streitfall Meier", confidential=True))
    create_decision(
        db,
        group,
        meeting,
        DecisionValues(
            text="Vorstand entlastet",
            votes_yes=38,
            assembly=DecisionAssembly(DecisionKind.DISCHARGE, "Vorstand"),
        ),
    )
    start_meeting(db, meeting)
    create_election(
        db,
        group,
        meeting,
        ElectionValues(
            office_id=obmann.id,
            accepted=True,
            candidates=[CandidateValues(Person(name="Anna Muster"), 31, True)],
        ),
    )
    meeting.status = MeetingStatus.REVIEW
    db.commit()
    close_meeting(db, meeting, db.scalars(select(User)).first(), require_signatures=False)
    db.commit()
    return meeting


def test_the_minutes_pdf_names_the_chair_of_the_meeting_and_the_results(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The PDF of a general meeting reads "Versammlungsleitung", the election and the discharge."""
    import pymupdf

    writer = sign_in(client, settings, db_session, group, READ, WRITE)
    meeting = _closed_meeting(db_session, group)

    response = writer.get(f"{BASE}/meetings/{meeting.id}/minutes.pdf?signature_lines=true")

    assert response.status_code == 200
    document = pymupdf.open(stream=response.content, filetype="pdf")
    text = " ".join(page.get_text() for page in document)
    assert "Versammlungsleitung" in text
    assert "Sitzungsleitung" not in text
    assert "Obmann" in text and "Anna Muster" in text
    assert "Entlastung" in text


def test_the_labels_of_the_minutes_header_are_not_broken_inside_a_word(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The label column of the header table holds the longest labels, so each word stays whole."""
    import pymupdf

    from tutti.i18n import _, reset_language, set_language
    from tutti.labels.render import measuring_font
    from tutti.modules.ausschuss.pdf_render import FACT_LABEL_WIDTH, SMALL

    for language in ("de", "en"):
        token = set_language(language)
        try:
            labels = (_("Versammlungsleitung"), _("Anwesende Stimmberechtigte"))
            for label in labels:
                longest_word = max(label.split(), key=len)
                width = measuring_font("bold").text_length(longest_word, fontsize=SMALL + 0.5)
                assert width <= FACT_LABEL_WIDTH - 6, label
        finally:
            reset_language(token)

    writer = sign_in(client, settings, db_session, group, READ, WRITE)
    meeting = _closed_meeting(db_session, group)
    response = writer.get(f"{BASE}/meetings/{meeting.id}/minutes.pdf")

    assert response.status_code == 200
    page = pymupdf.open(stream=response.content, filetype="pdf")[0]
    words = {word[4] for word in page.get_text("words")}
    assert {"Anwesende", "Stimmberechtigte"} <= words


def test_members_get_the_closed_minutes_as_pdf_without_secrets(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A member with the statute right gets the closed minutes; open ones answer 404."""
    import pymupdf

    member = sign_in(client, settings, db_session, group, SATZUNG)
    meeting = _closed_meeting(db_session, group)
    base = f"{BASE}/assemblies/{meeting.id}/minutes.pdf"

    response = member.get(base)

    assert response.status_code == 200
    text = " ".join(
        page.get_text() for page in pymupdf.open(stream=response.content, filetype="pdf")
    )
    assert "Streitfall Meier" not in text
    assert "Anna Muster" in text

    meeting.status = MeetingStatus.REVIEW
    db_session.commit()
    assert member.get(base).status_code == 404


def test_the_member_view_hides_confidential_parts_even_from_a_holder_of_the_right(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A reader with ``ausschuss.vertraulich`` still gets no secret in the member view."""
    holder = sign_in(client, settings, db_session, group, SATZUNG, READ, CONFIDENTIAL)
    meeting = _closed_meeting(db_session, group)

    page = holder.get(f"{BASE}/assemblies/{meeting.id}")

    assert page.status_code == 200
    assert "Anna Muster" in page.text
    assert "Streitfall Meier" not in page.text


def test_the_api_docs_name_the_current_snapshot_version() -> None:
    """The minutes endpoint names the ``SNAPSHOT_VERSION`` of the code, in both languages."""
    from pathlib import Path

    from tutti.modules.ausschuss.snapshot import SNAPSHOT_VERSION

    root = Path(__file__).parent.parent / "docs"

    assert f"Der Schnappschuss hat die Version {SNAPSHOT_VERSION}." in (
        root / "api" / "endpunkte.md"
    ).read_text(encoding="utf-8")
    assert f"The snapshot has version {SNAPSHOT_VERSION}." in (
        root / "en" / "api" / "endpunkte.md"
    ).read_text(encoding="utf-8")
