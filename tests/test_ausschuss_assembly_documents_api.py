# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the invitation and the minutes PDF of a general meeting in the API (#971).

``GET …/committee/meetings/{id}/invitation`` and ``….pdf`` for readers of the committee,
``GET …/committee/assemblies/{id}/invitation``, ``….pdf`` and ``…/minutes.pdf`` for readers of the
regulations: the same text as the page, nothing confidential, 404 for sittings, unpublished
meetings and open minutes, 403 without the right. Groups, names and dates are invented.
"""

# ruff: noqa: F811
import pymupdf
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_template
from tests.test_ausschuss_assembly import (  # noqa: F401 - fixtures and helpers of the assemblies
    BASE,
    DAY,
    _assembly_meeting,
    _satzung_only,
    group,
    idp,
    maintainer,
    reader,
)
from tests.test_ausschuss_assembly_results import _closed_meeting, _invitation_meeting
from tests.test_ausschuss_offices_web import BASE as WEB  # noqa: N811 - the pages
from tests.test_ausschuss_quorum_web import sign_in
from tutti.config import Settings
from tutti.models import Group, MeetingStatus
from tutti.modules.ausschuss.access import READ
from tutti.modules.ausschuss.meetings import MeetingValues, plan_meeting


def status_of(client: TestClient, url: str, headers: dict) -> int:
    """Reads a route and gives its status.

    :param client: Test client.
    :param url: Path of the route.
    :param headers: Authorization header.
    :return: The HTTP status.
    """
    return client.get(url, headers=headers).status_code


def test_the_invitation_comes_as_data_and_text_without_confidential_items(
    client: TestClient, db_session: Session, group: Group, reader: dict
) -> None:
    """A reader gets facts, agenda and the finished text; the secret point is nowhere."""
    meeting = _invitation_meeting(db_session, group)

    response = client.get(f"{BASE}/meetings/{meeting.id}/invitation", headers=reader)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["location"] == "Vereinsheim Beispielstadt"
    assert body["extraordinary"] is False
    points = [point for section in body["sections"] for point in section["points"]]
    assert "Neuer Mitgliedsbeitrag" in points
    assert "Streitfall Meier" not in response.text
    assert body["text"].startswith("Einladung zur ordentlichen Mitgliederversammlung")
    assert "Neuer Mitgliedsbeitrag" in body["text"]
    assert body["filename"].endswith("_Einladung_Mitgliederversammlung.pdf")


def test_the_invitation_text_equals_the_text_file_of_the_page(
    client: TestClient, settings: Settings, db_session: Session, group: Group, reader: dict
) -> None:
    """The ``text`` of the API is exactly what the page serves as text file."""
    meeting = _invitation_meeting(db_session, group)
    api = client.get(f"{BASE}/meetings/{meeting.id}/invitation", headers=reader).json()
    page = sign_in(client, settings, db_session, group, READ)

    served = page.get(f"{WEB}/meetings/{meeting.id}/invitation.txt")

    assert served.status_code == 200
    assert api["text"] == served.text


def test_the_invitation_pdf_is_a_pdf_with_the_agenda(
    client: TestClient, db_session: Session, group: Group, reader: dict
) -> None:
    meeting = _invitation_meeting(db_session, group)

    response = client.get(f"{BASE}/meetings/{meeting.id}/invitation.pdf", headers=reader)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/pdf")
    text = " ".join(
        page.get_text() for page in pymupdf.open(stream=response.content, filetype="pdf")
    )
    assert "Neuer Mitgliedsbeitrag" in text
    assert "Streitfall Meier" not in text


def test_a_sitting_has_no_invitation_and_a_member_without_the_right_gets_403(
    client: TestClient, db_session: Session, group: Group, reader: dict, idp: FakeIdp
) -> None:
    sitting = plan_meeting(
        db_session, group, MeetingValues(day=DAY, title="Sitzung"), make_template(db_session, group)
    )
    meeting = _invitation_meeting(db_session, group)
    db_session.commit()
    satzung = _satzung_only(db_session, group, idp)

    for suffix in ("invitation", "invitation.pdf"):
        assert (
            client.get(f"{BASE}/meetings/{sitting.id}/{suffix}", headers=reader).status_code == 404
        )
        assert (
            client.get(f"{BASE}/meetings/{meeting.id}/{suffix}", headers=satzung).status_code == 403
        )


def test_the_invitation_of_another_group_answers_404(
    client: TestClient, db_session: Session, group: Group, reader: dict
) -> None:
    from tests.factories import make_group  # noqa: PLC0415

    other = make_group(db_session, "anders")
    other.enabled_modules = [*other.enabled_modules, "ausschuss"]
    foreign = _invitation_meeting(db_session, other)

    for suffix in ("invitation", "invitation.pdf"):
        assert (
            client.get(f"{BASE}/meetings/{foreign.id}/{suffix}", headers=reader).status_code == 404
        )
    for suffix in ("invitation", "invitation.pdf", "minutes.pdf"):
        assert (
            client.get(f"{BASE}/assemblies/{foreign.id}/{suffix}", headers=reader).status_code
            == 404
        )


def test_the_invitation_needs_a_token(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    meeting = _invitation_meeting(db_session, group)

    assert client.get(f"{BASE}/meetings/{meeting.id}/invitation").status_code == 401
    assert client.get(f"{BASE}/assemblies/{meeting.id}/invitation.pdf").status_code == 401


def test_a_reader_of_the_regulations_gets_the_invitation_once_published(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """From the day of publication on, as data and as PDF; before that 404."""
    meeting = _invitation_meeting(db_session, group)
    headers = _satzung_only(db_session, group, idp)
    base = f"{BASE}/assemblies/{meeting.id}"

    data = client.get(f"{base}/invitation", headers=headers)
    pdf = client.get(f"{base}/invitation.pdf", headers=headers)

    assert data.status_code == pdf.status_code == 200
    assert "Streitfall Meier" not in data.text
    assert "Neuer Mitgliedsbeitrag" in data.json()["text"]

    meeting.published_on = None
    db_session.commit()
    assert status_of(client, f"{base}/invitation", headers) == 404
    assert status_of(client, f"{base}/invitation.pdf", headers) == 404


def test_the_closed_minutes_are_a_pdf_without_secrets_and_open_ones_are_404(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    headers = _satzung_only(db_session, group, idp)
    meeting = _closed_meeting(db_session, group)
    url = f"{BASE}/assemblies/{meeting.id}/minutes.pdf"

    response = client.get(url, headers=headers)

    assert response.status_code == 200, response.text
    text = " ".join(
        page.get_text() for page in pymupdf.open(stream=response.content, filetype="pdf")
    )
    assert "Anna Muster" in text
    assert "Streitfall Meier" not in text

    meeting.status = MeetingStatus.REVIEW
    db_session.commit()
    assert client.get(url, headers=headers).status_code == 404


def test_a_sitting_is_no_assembly_for_the_member_routes(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    sitting = plan_meeting(
        db_session, group, MeetingValues(day=DAY, title="Sitzung"), make_template(db_session, group)
    )
    db_session.commit()
    headers = _satzung_only(db_session, group, idp)

    for suffix in ("invitation", "invitation.pdf", "minutes.pdf"):
        assert (
            client.get(f"{BASE}/assemblies/{sitting.id}/{suffix}", headers=headers).status_code
            == 404
        )
