# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the pages of signing the minutes (#756, part 2: the web interface).

Covers the page to sign (the own line, a line of somebody else, a person without an account on
the device of the keeper, only ``ausschuss.eigene``), the checksum and the 409 hint, the
confirmation without a drawing, the verification page (green and red, escaped drawing, revoked
signatures and earlier versions), the PDF (note, watermark, drawing), the badge and the dialogs,
"Für mich", the settings of the group and the routes. Groups, names and dates are invented.
"""

import re
from datetime import date

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from tests.factories import (
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_group,
    make_user,
)
from tests.helpers import HTMX, log_in
from tests.test_ausschuss_meeting_pages import SECRET, with_permissions
from tutti.access import load_group_context
from tutti.config import Settings
from tutti.history.service import record_event
from tutti.home_blocks.service import home_blocks
from tutti.models import (
    CommitteeMeeting,
    CommitteeSettings,
    CommitteeSignature,
    Group,
    MeetingStatus,
    Membership,
)
from tutti.modules.ausschuss.access import CONFIDENTIAL, OWN, READ, RELEASE, TEMPLATES, WRITE
from tutti.modules.ausschuss.history import MEETING_KIND
from tutti.modules.ausschuss.meetings import (
    close_meeting,
    reopen_meeting,
    start_meeting,
    submit_for_review,
)
from tutti.modules.ausschuss.pdf import minutes_pdf
from tutti.modules.ausschuss.personal import personal_tiles
from tutti.modules.ausschuss.signature_drawing import safe_drawing
from tutti.modules.ausschuss.signing import valid_signatures
from tutti.modules.ausschuss.snapshot import snapshot_checksum
from tutti.personal_tasks.service import personal_tasks

BASE = "/g/beispiel/committee/meetings"
DRAWING = "M 10 10 L 40 52.5 C 60 10 80 90 100 40 Q 120 5 140 40 Z"
PEN = "M 20.0 120.0 L 60.5 80.0 L 120.0 150.5 L 200.0 70.0 L 260.0 130.0"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module Ausschuss switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = [*group.enabled_modules, "ausschuss"]
    db_session.commit()
    return group


_NAMES = iter(range(1000))


def sign_in(
    client: TestClient, settings: Settings, db: Session, group: Group, *keys: str
) -> Membership:
    """Logs in a new member with exactly the given permissions, as often as a test needs.

    :param client: Test client.
    :param settings: Settings of the app.
    :param db: Database session.
    :param group: The group.
    :param keys: Permission keys.
    :return: The membership of the logged-in user.
    """
    user, membership = with_permissions(db, group, f"Gast {next(_NAMES)}", *keys)
    log_in(client, user, settings)
    return membership


def closed(
    db: Session,
    group: Group,
    *,
    chair: Membership | str | None,
    keeper: Membership | str | None,
    closer: bool = True,
) -> CommitteeMeeting:
    """Creates minutes with one open and one confidential item and closes them into ``signing``.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param chair: A member or a free-text name for the chair line.
    :param keeper: A member or a free-text name for the line of the keeper.
    :param closer: Whether to close; ``False`` leaves the minutes in ``review``.
    :return: The meeting.
    """
    meeting = make_committee_meeting(db, group, date(2027, 5, 12), title="Sitzung Mai")
    section = make_committee_section(db, group, meeting, "Vorstand")
    make_committee_item(db, group, section, "Probenraum")
    make_committee_item(db, group, section, SECRET, confidential=True)
    for prefix, person in (("chair", chair), ("minutes_by", keeper)):
        if isinstance(person, Membership):
            setattr(meeting, f"{prefix}_membership_id", person.id)
        elif person is not None:
            setattr(meeting, f"{prefix}_name", person)
    start_meeting(db, meeting)
    submit_for_review(db, meeting)
    if closer:
        close_meeting(db, meeting, make_user(db), require_signatures=True)
    db.commit()
    return meeting


def checksum_of(db: Session, meeting: CommitteeMeeting) -> str:
    """Reads the checksum of the stored snapshot fresh.

    :param db: Database session.
    :param meeting: The meeting.
    :return: The SHA-256 a signature has to send.
    """
    db.refresh(meeting)
    return snapshot_checksum(meeting.snapshot)


def post_sign(client: TestClient, db: Session, meeting: CommitteeMeeting, role: str, **fields: str):  # noqa: ANN201
    """Posts the form of a signature with the right checksum unless one is given.

    :param client: Logged-in client.
    :param db: Database session.
    :param meeting: The meeting.
    :param role: ``chair`` or ``minutes``.
    :param fields: Overrides of the form fields (``kind``, ``svg``, ``snapshot_sha256``).
    :return: The response, redirects not followed.
    """
    data = {
        "role": role,
        "kind": "drawn",
        "svg": DRAWING,
        "snapshot_sha256": checksum_of(db, meeting),
        **fields,
    }
    return client.post(f"{BASE}/{meeting.id}/sign", data=data, follow_redirects=False)


# --- The page to sign --------------------------------------------------------------------------


def test_own_line_shows_the_snapshot_and_a_button_for_that_line_only(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """With ``ausschuss.eigene`` alone the snapshot is read without the confidential items."""
    user, chair = with_permissions(db_session, group, "Leitung", OWN)
    meeting = closed(db_session, group, chair=chair, keeper="Frau Schrift")
    log_in(client, user, settings)

    page = client.get(f"{BASE}/{meeting.id}/sign")

    assert page.status_code == 200
    assert "Probenraum" in page.text
    assert SECRET not in page.text
    assert "Vertrauliche Punkte siehst du nicht" in page.text
    assert "Unterzeichnen als Sitzungsleitung" in page.text
    assert "Unterzeichnen als Protokollführung" not in page.text
    assert "unterzeichnet an diesem Gerät" not in page.text
    assert checksum_of(db_session, meeting) in page.text
    assert "committee-signature.js" in page.text
    assert "data-signature-pad" in page.text
    assert "Ich bestätige das Protokoll" not in page.text


def test_a_reader_with_the_confidential_right_sees_everything_but_has_no_button(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Reading is not signing: the button is only for the person asked."""
    _, chair = with_permissions(db_session, group, "Leitung", OWN)
    meeting = closed(db_session, group, chair=chair, keeper="Frau Schrift")
    sign_in(client, settings, db_session, group, READ, CONFIDENTIAL)

    page = client.get(f"{BASE}/{meeting.id}/sign")

    assert page.status_code == 200
    assert SECRET in page.text
    assert "Unterzeichnen als" not in page.text
    assert (
        client.post(
            f"{BASE}/{meeting.id}/sign",
            data={
                "role": "chair",
                "snapshot_sha256": checksum_of(db_session, meeting),
                "svg": DRAWING,
            },
        ).status_code
        == 403
    )


def test_without_a_line_it_is_404_and_without_any_right_403(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Whoever has nothing to sign does not learn that the minutes exist."""
    _, chair = with_permissions(db_session, group, "Leitung", OWN)
    meeting = closed(db_session, group, chair=chair, keeper="Frau Schrift")
    review = closed(db_session, group, chair=chair, keeper="Frau Schrift", closer=False)
    foreign = make_group(db_session, "fremd")
    foreign.enabled_modules = [*foreign.enabled_modules, "ausschuss"]
    db_session.commit()

    sign_in(client, settings, db_session, group, OWN)
    assert client.get(f"{BASE}/{meeting.id}/sign").status_code == 404
    assert client.get(f"{BASE}/{meeting.id}/verify").status_code == 404
    assert (
        client.post(
            f"{BASE}/{meeting.id}/sign",
            data={"role": "chair", "snapshot_sha256": "a" * 64, "svg": DRAWING},
        ).status_code
        == 404
    )

    sign_in(client, settings, db_session, group, READ)
    assert client.get(f"{BASE}/{review.id}/sign").status_code == 404
    assert client.get(f"/g/fremd/committee/meetings/{meeting.id}/sign").status_code == 404

    sign_in(client, settings, db_session, group)
    assert client.get(f"{BASE}/{meeting.id}/sign").status_code == 403


def test_signing_with_a_drawing_and_the_last_signature_finishes_the_minutes(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Chair and keeper sign on their own accounts; after the second the minutes are final."""
    chair_user, chair = with_permissions(db_session, group, "Leitung", OWN)
    keeper_user, keeper = with_permissions(db_session, group, "Schrift", OWN)
    meeting = closed(db_session, group, chair=chair, keeper=keeper)

    log_in(client, chair_user, settings)
    first = post_sign(client, db_session, meeting, "chair", svg=PEN)
    assert first.status_code == 303
    page = client.get(f"{BASE}/{meeting.id}/sign")
    assert "(1 von 2)" in page.text
    assert "Das Protokoll ist abgeschlossen." not in page.text
    assert "Unterzeichnen als Sitzungsleitung" not in page.text
    again = post_sign(client, db_session, meeting, "chair")
    assert again.status_code == 409
    assert "schon unterschrieben" in again.text

    log_in(client, keeper_user, settings)
    second = post_sign(client, db_session, meeting, "minutes")
    assert second.status_code == 303
    db_session.expire_all()
    assert meeting.status == MeetingStatus.FINAL
    done = client.get(f"{BASE}/{meeting.id}/sign")
    assert "Das Protokoll ist abgeschlossen." in done.text
    stored = {each.role.value: each for each in valid_signatures(db_session, meeting)}
    assert stored["chair"].drawing == PEN
    assert stored["chair"].signed_by_id == chair_user.id
    assert stored["minutes"].on_device_name is None


def test_nobody_signs_for_a_person_with_an_account(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The keeper cannot sign the line of the chair when the chair has an account."""
    _, chair = with_permissions(db_session, group, "Leitung", OWN)
    keeper_user, keeper = with_permissions(db_session, group, "Schrift", OWN)
    meeting = closed(db_session, group, chair=chair, keeper=keeper)
    log_in(client, keeper_user, settings)

    page = client.get(f"{BASE}/{meeting.id}/sign")
    refused = post_sign(client, db_session, meeting, "chair")

    assert "Unterzeichnen als Protokollführung" in page.text
    assert "Unterzeichnen als Sitzungsleitung" not in page.text
    assert refused.status_code == 403
    assert db_session.scalars(select(CommitteeSignature)).all() == []


def test_a_person_without_an_account_signs_on_the_device_of_the_keeper(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The line says whose device it is; the group can switch that off."""
    keeper_user, keeper = with_permissions(db_session, group, "Frau Schrift", OWN)
    meeting = closed(db_session, group, chair="Ben Vorsitz", keeper=keeper)
    log_in(client, keeper_user, settings)

    page = client.get(f"{BASE}/{meeting.id}/sign")
    assert "Ben Vorsitz unterzeichnet an diesem Gerät" in page.text
    assert "Gib das Gerät an Ben Vorsitz" in page.text

    assert post_sign(client, db_session, meeting, "chair").status_code == 303
    db_session.expire_all()
    signature = db_session.scalars(select(CommitteeSignature)).one()
    assert signature.on_device_name == "Frau Schrift"
    assert signature.signed_by_id is None and signature.name == "Ben Vorsitz"
    shown = client.get(f"{BASE}/{meeting.id}/verify").text
    assert "am Gerät von Frau Schrift" in shown

    db_session.add(CommitteeSettings(group_id=group.id, sign_on_device=False))
    db_session.commit()
    other = closed(db_session, group, chair="Ben Vorsitz", keeper=keeper)
    off = client.get(f"{BASE}/{other.id}/sign")
    assert "unterzeichnet an diesem Gerät" not in off.text
    assert "kann niemand unterzeichnen" in off.text
    assert post_sign(client, db_session, other, "chair").status_code == 403


def test_a_keeper_without_an_account_leaves_nobody_to_sign_for_a_free_name(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The page warns that the minutes have to be reopened and the person changed."""
    user, chair = with_permissions(db_session, group, "Leitung", READ, RELEASE)
    meeting = closed(db_session, group, chair=chair, keeper="Frau Frei")
    log_in(client, user, settings)

    page = client.get(f"{BASE}/{meeting.id}/sign")
    minutes = client.get(f"{BASE}/{meeting.id}/minutes")

    assert "Für Frau Frei kann niemand unterzeichnen" in page.text
    assert "Öffne das Protokoll wieder und ändere die Person" in page.text
    assert "Für Frau Frei kann niemand unterzeichnen" in minutes.text


def test_a_changed_snapshot_answers_409_with_the_new_version(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A signature never covers a text the person did not see."""
    user, chair = with_permissions(db_session, group, "Leitung", OWN)
    meeting = closed(db_session, group, chair=chair, keeper="Frau Schrift")
    log_in(client, user, settings)
    stale = checksum_of(db_session, meeting)
    snapshot = dict(meeting.snapshot)
    snapshot["items"] = [{**item, "title": "Geändertes Thema"} for item in snapshot["items"]]
    db_session.execute(
        update(CommitteeMeeting).where(CommitteeMeeting.id == meeting.id).values(snapshot=snapshot)
    )
    db_session.commit()

    answer = post_sign(client, db_session, meeting, "chair", snapshot_sha256=stale)

    assert answer.status_code == 409
    assert "Das Protokoll hat sich geändert" in answer.text
    assert "Geändertes Thema" in answer.text
    assert checksum_of(db_session, meeting) in answer.text
    assert db_session.scalars(select(CommitteeSignature)).all() == []


def test_a_confirmation_without_a_drawing_only_where_the_group_allows_it(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The button shows and the service accepts it once the group switched it on."""
    user, chair = with_permissions(db_session, group, "Leitung", OWN)
    meeting = closed(db_session, group, chair=chair, keeper="Frau Schrift")
    log_in(client, user, settings)
    assert "Ich bestätige das Protokoll" not in client.get(f"{BASE}/{meeting.id}/sign").text
    refused = post_sign(client, db_session, meeting, "chair", kind="confirmed", svg="")
    assert refused.status_code == 303
    assert db_session.scalars(select(CommitteeSignature)).all() == []

    db_session.add(CommitteeSettings(group_id=group.id, sign_without_drawing=True))
    db_session.commit()
    assert "Ich bestätige das Protokoll" in client.get(f"{BASE}/{meeting.id}/sign").text
    assert (
        post_sign(client, db_session, meeting, "chair", kind="confirmed", svg="").status_code == 303
    )
    db_session.expire_all()
    signature = db_session.scalars(select(CommitteeSignature)).one()
    assert signature.drawing is None
    assert "bestätigt ohne Zeichnung" in client.get(f"{BASE}/{meeting.id}/verify").text


@pytest.mark.parametrize(
    "drawing",
    ["", "<svg onload=alert(1)>", "M 0 0 L 1e5 0", "M 0 0 l 5 5", "M 0 0 L 5", "L 1 1"],
)
def test_a_drawing_that_is_no_plain_path_is_refused(
    client: TestClient, settings: Settings, db_session: Session, group: Group, drawing: str
) -> None:
    """Nothing but ``M L C Q Z`` with plain numbers is stored."""
    user, chair = with_permissions(db_session, group, "Leitung", OWN)
    meeting = closed(db_session, group, chair=chair, keeper="Frau Schrift")
    log_in(client, user, settings)

    answer = post_sign(client, db_session, meeting, "chair", svg=drawing)

    assert answer.status_code == 303
    assert db_session.scalars(select(CommitteeSignature)).all() == []


# --- The verification page ---------------------------------------------------------------------


def signed_pair(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> CommitteeMeeting:
    """Creates minutes signed by both lines and logs in a reader.

    :return: The final meeting.
    """
    chair_user, chair = with_permissions(db_session, group, "Leitung", OWN)
    keeper_user, keeper = with_permissions(db_session, group, "Schrift", OWN)
    meeting = closed(db_session, group, chair=chair, keeper=keeper)
    log_in(client, chair_user, settings)
    post_sign(client, db_session, meeting, "chair", svg=PEN)
    log_in(client, keeper_user, settings)
    post_sign(client, db_session, meeting, "minutes", kind="drawn")
    db_session.expire_all()
    assert meeting.status == MeetingStatus.FINAL
    return meeting


def test_verification_is_green_and_red_after_a_change_in_the_database(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The stored snapshot is compared with the checksum each signature carries."""
    meeting = signed_pair(client, settings, db_session, group)
    sha = checksum_of(db_session, meeting)

    green = client.get(f"{BASE}/{meeting.id}/verify")

    assert green.status_code == 200
    assert "Unverändert." in green.text
    assert "Prüfsumme passt zum gespeicherten Stand" in green.text
    assert sha in green.text
    assert f'data-copy="{sha}"' in green.text
    assert sha[:12] + "…" in green.text
    assert f'd="{PEN}"' in green.text
    assert 'class="nw-signature-view"' in green.text

    snapshot = dict(meeting.snapshot)
    snapshot["items"] = [{**item, "result": "Nachträglich geändert"} for item in snapshot["items"]]
    db_session.execute(
        update(CommitteeMeeting).where(CommitteeMeeting.id == meeting.id).values(snapshot=snapshot)
    )
    db_session.commit()

    red = client.get(f"{BASE}/{meeting.id}/verify")
    assert "Der gespeicherte Stand passt nicht zur Prüfsumme." in red.text
    assert "Das Protokoll passt nicht zur Prüfsumme der Unterschrift." in red.text
    assert "Verändert" in red.text
    assert "Unverändert." not in red.text


def test_a_drawing_changed_in_the_database_never_becomes_markup(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The page writes only checked path data, escaped; anything else shows no drawing."""
    meeting = signed_pair(client, settings, db_session, group)
    evil = '"><script>alert(1)</script><path d="'
    db_session.execute(
        update(CommitteeSignature).where(CommitteeSignature.role == "chair").values(drawing=evil)
    )
    db_session.commit()

    page = client.get(f"{BASE}/{meeting.id}/verify")

    assert page.status_code == 200
    assert "<script>alert" not in page.text
    assert "alert(1)" not in page.text
    assert safe_drawing(evil) == ""
    assert page.text.count("nw-signature-view") == 1
    escaped = client.get(f"{BASE}/{meeting.id}/sign")
    assert "<script>alert" not in escaped.text


def test_reopening_revokes_the_signatures_and_keeps_the_earlier_version(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The verification page lists the lapsed signatures with the reason and links the old text."""
    meeting = signed_pair(client, settings, db_session, group)
    old_sha = checksum_of(db_session, meeting)
    releaser, _ = with_permissions(db_session, group, "Freigabe", READ, WRITE, RELEASE)
    log_in(client, releaser, settings)
    reopened = client.post(
        f"{BASE}/{meeting.id}/minutes/status",
        data={"status": "review", "reason": "Tippfehler im Beschluss"},
        follow_redirects=False,
    )
    assert reopened.status_code == 303
    db_session.expire_all()
    assert meeting.status == MeetingStatus.REVIEW
    assert client.get(f"{BASE}/{meeting.id}/verify").status_code == 404

    version = db_session.execute(
        text("select id from committee_meeting_versions where meeting_id = :id"),
        {"id": meeting.id},
    ).scalar_one()
    assert client.get(f"{BASE}/{meeting.id}/versions/{version}").status_code == 200

    close_meeting(db_session, meeting, make_user(db_session), require_signatures=True)
    db_session.commit()
    page = client.get(f"{BASE}/{meeting.id}/verify")
    assert "Tippfehler im Beschluss" in page.text
    assert "Verfallen" in page.text
    assert f"{BASE}/{meeting.id}/versions/{version}" in page.text
    assert old_sha[:12] in page.text
    assert "Noch offen: Sitzungsleitung, Protokollführung" in page.text
    old = client.get(f"{BASE}/{meeting.id}/versions/{version}")
    assert "Probenraum" in old.text and "Frühere Fassung" in old.text
    assert (
        client.get(f"{BASE}/{meeting.id}/versions/00000000-0000-0000-0000-000000000000").status_code
        == 404
    )


# --- PDF ---------------------------------------------------------------------------------------


def pdf_text(content: bytes) -> str:
    """Reads the text of all pages of a PDF.

    :param content: The PDF.
    :return: The text, upper case kept.
    """
    document = pymupdf.open(stream=content, filetype="pdf")
    return "\n".join(page.get_text() for page in document)


def test_pdf_has_a_watermark_while_unsigned_and_the_note_once_signed(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """ "Nicht unterzeichnet" until the last signature, then the note with the checksum."""
    reader, _ = with_permissions(db_session, group, "Leser", READ)
    chair_user, chair = with_permissions(db_session, group, "Leitung", OWN)
    keeper_user, keeper = with_permissions(db_session, group, "Schrift", OWN)
    meeting = closed(db_session, group, chair=chair, keeper=keeper)
    log_in(client, reader, settings)
    url = f"{BASE}/{meeting.id}/minutes.pdf?signature_lines=1"

    unsigned = pdf_text(client.get(url).content)
    assert "NICHT UNTERZEICHNET" in unsigned
    assert "ENTWURF" not in unsigned
    assert "Unterzeichnet von" not in unsigned

    log_in(client, chair_user, settings)
    post_sign(client, db_session, meeting, "chair", svg=PEN)
    log_in(client, keeper_user, settings)
    post_sign(client, db_session, meeting, "minutes")
    log_in(client, reader, settings)
    sha = checksum_of(db_session, meeting)

    response = client.get(url)
    signed = pdf_text(response.content)
    assert "NICHT UNTERZEICHNET" not in signed
    assert "Unterzeichnet von" in signed
    assert sha in signed.replace("\n", "")
    assert "unterzeichnet am" in signed
    document = pymupdf.open(stream=response.content, filetype="pdf")
    drawn = sum(len(page.get_drawings()) for page in document)

    # Without the option the signed minutes print the lines with the signatures anyway
    assert "Unterzeichnet von" in pdf_text(client.get(f"{BASE}/{meeting.id}/minutes.pdf").content)

    mail = minutes_pdf(
        db_session,
        load_group_context(group.slug, reader, db_session),
        meeting,
        confidential=False,
        settings=settings,
    )
    mail_document = pymupdf.open(stream=mail[0], filetype="pdf")
    assert sum(len(page.get_drawings()) for page in mail_document) < drawn
    assert "Unterzeichnet von" in pdf_text(mail[0])


# --- Badge, dialogs and "Für mich" --------------------------------------------------------------


def test_the_badge_and_the_dialogs_explain_signing(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The close dialog names who signs afterwards, the reopen dialog warns about the signatures."""
    user, writer = with_permissions(db_session, group, "Freigabe", READ, WRITE, RELEASE)
    chair_user, chair = with_permissions(db_session, group, "Leitung", OWN)
    review = closed(db_session, group, chair=chair, keeper=writer, closer=False)
    log_in(client, user, settings)

    before = client.get(f"{BASE}/{review.id}/minutes")
    assert "Danach wird das Protokoll unterzeichnet" in before.text
    assert "Sitzungsleitung: " in before.text

    close_meeting(db_session, review, make_user(db_session), require_signatures=True)
    db_session.commit()
    waiting = client.get(f"{BASE}/{review.id}/minutes")
    assert "Wartet auf Unterschriften (0 von 2)" in waiting.text
    assert 'href="/g/beispiel/committee/meetings/' + str(review.id) + '/sign"' in waiting.text
    assert "Beim Wieder-Öffnen verfallen alle Unterschriften" not in waiting.text

    log_in(client, chair_user, settings)
    post_sign(client, db_session, review, "chair")
    log_in(client, user, settings)
    one = client.get(f"{BASE}/{review.id}/minutes")
    assert "Wartet auf Unterschriften (1 von 2)" in one.text
    assert "Beim Wieder-Öffnen verfallen alle Unterschriften (1)" in one.text
    assert "Wartet auf Unterschriften (1 von 2)" in client.get(f"{BASE}/{review.id}").text


def test_the_close_dialog_warns_when_a_free_name_cannot_be_signed_for(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A keeper that is only a name leaves nobody to sign for a chair without an account."""
    user, _ = with_permissions(db_session, group, "Freigabe", READ, WRITE, RELEASE)
    review = closed(db_session, group, chair="Ben Vorsitz", keeper="Frau Frei", closer=False)
    log_in(client, user, settings)

    page = client.get(f"{BASE}/{review.id}/minutes")

    assert "Für Ben Vorsitz, Frau Frei kann niemand unterzeichnen" in page.text
    assert "Ändere vor dem Abschluss die Person" in page.text


def test_waiting_for_a_signature_shows_up_for_me_also_with_own_alone(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The overview, the page of the own committee tasks and the shared list link to the page."""
    user, chair = with_permissions(db_session, group, "Leitung", OWN)
    meeting = closed(db_session, group, chair=chair, keeper="Frau Schrift")
    log_in(client, user, settings)
    link = f"/g/beispiel/committee/meetings/{meeting.id}/sign"

    mine = client.get("/g/beispiel/committee/mine")
    assert "Wartet auf Unterschrift" in mine.text
    assert link in mine.text

    tasks = client.get("/g/beispiel/mine/tasks")
    assert tasks.status_code == 200
    assert link in tasks.text
    assert "Protokoll unterzeichnen: Sitzung Mai" in tasks.text

    context = load_group_context(group.slug, user, db_session)
    assert [tile.path for tile in personal_tiles(db_session, context)] == [
        f"/committee/meetings/{meeting.id}/sign"
    ]
    assert [task.status for task in personal_tasks(db_session, context)] == ["signing"]
    # On the start page it has a block of its own and is no task as well (#1365)
    blocks = {each.place.key: each for each in home_blocks(db_session, context)}
    assert blocks["tasks"].total == 0
    assert [entry.path for entry in blocks["signatures"].entries] == [
        f"/committee/meetings/{meeting.id}/sign"
    ]
    assert link in client.get("/g/beispiel").text

    post_sign(client, db_session, meeting, "chair")
    assert link not in client.get("/g/beispiel").text
    assert link not in client.get("/g/beispiel/committee/mine").text


# --- Settings ------------------------------------------------------------------------------------


def test_the_settings_of_the_group_are_saved_on_the_page_of_the_offices(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Two checkboxes; unticked means off; only ``ausschuss.vorlagen`` saves."""
    sign_in(client, settings, db_session, group, READ)
    assert client.post("/g/beispiel/committee/signing-settings", data={}).status_code == 403

    sign_in(client, settings, db_session, group, READ, TEMPLATES)
    page = client.get("/g/beispiel/committee/offices")
    assert 'name="sign_without_drawing"' in page.text
    assert re.search(r'name="sign_on_device"[^>]* checked', page.text)

    saved = client.post(
        "/g/beispiel/committee/signing-settings",
        data={"sign_without_drawing": "1"},
        follow_redirects=False,
    )
    assert saved.status_code == 303
    db_session.expire_all()
    row = db_session.get(CommitteeSettings, group.id)
    assert (row.sign_without_drawing, row.sign_on_device) == (True, False)
    page = client.get("/g/beispiel/committee/offices")
    assert re.search(r'name="sign_without_drawing"[^>]* checked', page.text)
    assert not re.search(r'name="sign_on_device"[^>]* checked', page.text)


# --- The drawing field -------------------------------------------------------------------------


def test_the_script_of_the_drawing_field_is_a_file_and_the_pages_carry_no_inline_script(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The CSP forbids inline scripts: the field is drawn by ``committee-signature.js``."""
    user, chair = with_permissions(db_session, group, "Leitung", OWN)
    meeting = closed(db_session, group, chair=chair, keeper="Frau Schrift")
    log_in(client, user, settings)

    page = client.get(f"{BASE}/{meeting.id}/sign").text
    script = client.get("/static/js/committee-signature.js")

    assert script.status_code == 200
    assert "pointerdown" in script.text
    assert not re.search(r"<script(?![^>]*\bsrc=)", page)
    assert " style=" not in page.split("<main", 1)[-1]
    assert "onclick=" not in page
    css = client.get("/static/css/layout.css").text
    assert "touch-action: none" in css


# --- History of signing (#756) -----------------------------------------------------------------


def test_the_history_names_who_signed_and_whose_signatures_lapsed(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The events ``signed`` and ``reopened`` show role and person of the signatures."""
    chair_user, chair = with_permissions(db_session, group, "Leitung", OWN)
    keeper_user, keeper = with_permissions(db_session, group, "Schrift", OWN)
    meeting = closed(db_session, group, chair=chair, keeper="Frau Ohne Konto")
    log_in(client, chair_user, settings)
    post_sign(client, db_session, meeting, "chair", svg=PEN)
    log_in(client, keeper_user, settings)
    releaser, _ = with_permissions(db_session, group, "Freigabe", READ, WRITE, RELEASE)
    log_in(client, releaser, settings)
    client.post(
        f"{BASE}/{meeting.id}/minutes/status",
        data={"status": "review", "reason": "Tippfehler"},
        follow_redirects=False,
    )

    history = client.get(f"{BASE}/{meeting.id}/history", headers=HTMX)

    assert history.status_code == 200
    assert "Sitzungsleitung: Leitung" in history.text
    assert "Verfallen: Sitzungsleitung, Leitung" in history.text


def test_the_history_names_the_status_before_and_after(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """``status`` names both sides, ``reopened`` still shows the lapsed signatures (#1258)."""
    chair_user, chair = with_permissions(db_session, group, "Leitung", OWN)
    _, keeper = with_permissions(db_session, group, "Schrift", OWN)
    meeting = closed(db_session, group, chair=chair, keeper=keeper)
    log_in(client, chair_user, settings)
    post_sign(client, db_session, meeting, "chair", svg=PEN)
    reopen_meeting(db_session, meeting, "Tippfehler")
    for odd in (["planned", 10**400], [["x"], {"a": 1}], "kaputt", None):
        record_event(
            db_session,
            group_id=group.id,
            kind=MEETING_KIND,
            object_id=meeting.id,
            event="status",
            data={"status": odd},
        )
    db_session.commit()
    reader, _ = with_permissions(db_session, group, "Freigabe", READ, RELEASE)
    log_in(client, reader, settings)

    def shown(language: str) -> list[str]:
        """Reads the lines of the history.

        :param language: Language of the page.
        :return: One text per line, newest event first.
        """
        page = client.get(
            f"{BASE}/{meeting.id}/history?per_page=100",
            headers={**HTMX, "Accept-Language": language},
        )
        assert page.status_code == 200
        return re.findall(r"<li>(.*?)</li>", page.text)

    german = shown("de")
    assert german[:4] == ["Status: geändert"] * 4
    assert german[4] == "Verfallen: Sitzungsleitung, Leitung"
    assert german[5] == "Status: In Durchsicht → Wartet auf Unterschriften"
    assert "Status: Geplant → Läuft" in german
    assert shown("en")[5] == "Status: Under review → Awaiting signatures"


def test_the_verification_page_marks_a_signature_changed_in_the_database(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Changing the drawing of one signature turns that signature red; the other stays green."""
    meeting = signed_pair(client, settings, db_session, group)
    db_session.execute(
        update(CommitteeSignature)
        .where(CommitteeSignature.role == "chair")
        .values(drawing="M 1 1 L 9 9 Z")
    )
    db_session.commit()

    page = client.get(f"{BASE}/{meeting.id}/verify")

    assert page.text.count("Verändert") == 1
    assert page.text.count("Unverändert</span>") == 1
    assert "Die Angaben der Unterschrift (Person, Zeichnung, Zeitpunkt)" in page.text
