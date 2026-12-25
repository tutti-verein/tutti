# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the printed loan slip (#340): route, API, logo, layout, QR code and its return page.

``loans/slip.py`` collects the open loans of one handover (same kind, recipient and day), ``loans/
slip_render.py`` draws them as PDF. The tests cover the content for scores and inventory, the
grouping, the rights (404 / 403 / 409), the logo, long lists and texts, the link on the scan page,
the page behind the QR code that takes a handover back and the facts below each item (#422).
Groups and people are invented (Beispielstadt, Musterhausen).
"""

import io
import re
import uuid
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import (
    add_member,
    make_group,
    make_inventory_item,
    make_score_set,
    make_user,
)
from tests.helpers import log_in
from tests.test_links import own_app
from tutti.access import load_group_context
from tutti.clock import today
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.loans import routes as loan_routes
from tutti.loans import slip as slip_module
from tutti.loans import slip_render
from tutti.loans.service import LoanError, loan_in_group, return_loan
from tutti.loans.slip import (
    LOGO_MAX_PIXELS,
    MAX_LINES,
    Slip,
    SlipLine,
    build_slip,
    logo_png,
    open_handover,
)
from tutti.loans.slip_render import (
    FOOTER_SPACE,
    MARGIN,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    QR_EDGE,
    RETURN_HEADING,
    SIZES,
    render_slip,
)
from tutti.models import (
    AccountState,
    Group,
    Loan,
    ObjectEvent,
    RecipientKind,
    Role,
    ShareLevel,
    UsageDaily,
    User,
)
from tutti.modules.inventar.loans import slip_details as inventory_slip_details
from tutti.modules.inventar.service import create_category
from tutti.modules.inventar.sets import add_part
from tutti.modules.inventar.sharing import set_grant
from tutti.modules.noten.loans import LOAN_KIND as SCORE_LOAN_KIND

SCORE_KIND = "noten.score_set"
ITEM_KIND = "inventar.item"
WEB = "/g/beispiel"
API = "/api/v1/g/beispiel"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` (Stadtkapelle Beispielstadt) with the inventory switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def keeper(client: TestClient, settings: Settings, db_session: Session, group: Group) -> User:
    """Logs in a member with every right of the group.

    :param client: Test client.
    :param settings: App settings.
    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Iris Beispiel")
    add_member(db_session, group, user, Role.EDITOR)
    log_in(client, user, settings)
    return user


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


def pdf_text(content: bytes) -> str:
    """Reads the text of all pages of a PDF.

    :param content: The PDF.
    :return: The text, pages joined.
    """
    document = pymupdf.open("pdf", content)
    return "\n".join(page.get_text() for page in document)


def flat(text: str) -> str:
    """Collapses white space, so wrapped lines can be searched.

    :param text: Text of a PDF.
    :return: The text with single spaces.
    """
    return " ".join(text.split())


def put_loan(
    db: Session,
    group: Group,
    object_id: uuid.UUID,
    *,
    kind: str = SCORE_KIND,
    name: str = "Frieda Muster",
    returned: bool = False,
    issued_on: date | None = None,
    contact: str | None = None,
    note: str | None = None,
    membership_id: uuid.UUID | None = None,
    issued_by_id: uuid.UUID | None = None,
) -> Loan:
    """Creates a loan directly in the database.

    :param db: Database session, committed at the end.
    :param group: Group that lends.
    :param object_id: Id of the lent object.
    :param kind: Kind of the loan.
    :param name: Recipient as written.
    :param returned: Whether the loan was taken back already.
    :param issued_on: Day of the handover, two days ago when left out.
    :param contact: Contact of a recipient without account.
    :param note: Note of the loan.
    :param membership_id: Membership of the recipient; makes the recipient a member.
    :param issued_by_id: User who issued the loan.
    :return: The loan.
    """
    loan = Loan(
        id=uuid.uuid4(),
        group_id=group.id,
        kind=kind,
        object_id=object_id,
        recipient_kind=RecipientKind.MEMBER if membership_id else RecipientKind.TEXT,
        recipient_membership_id=membership_id,
        recipient_name=name,
        recipient_contact=contact,
        issued_on=issued_on or today() - timedelta(days=2),
        issued_by_id=issued_by_id,
        note=note,
        returned_on=today() - timedelta(days=1) if returned else None,
    )
    db.add(loan)
    db.commit()
    return loan


def png_bytes() -> bytes:
    """Makes a small invented logo.

    :return: PNG bytes.
    """
    buffer = io.BytesIO()
    Image.new("RGB", (120, 60), (200, 30, 30)).save(buffer, format="PNG")
    return buffer.getvalue()


def store_logo_file(settings: Settings, group: Group, name: str, content: bytes) -> None:
    """Writes a logo into the store and points the group at it.

    :param settings: App settings, for the store.
    :param group: Group that gets the logo.
    :param name: File name, its extension decides the format.
    :param content: File content.
    """
    file_store(settings).write_bytes(f"{group.id}/{name}", content)
    group.logo_path = name


def test_score_slip_is_a_pdf_with_every_fact_of_the_loan(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Lending a score set to free text gives an inline, uncached Leihschein with all data."""
    score_set = make_score_set(db_session, group, "Böhmischer Traum", archive_number="A-12")
    client.post(
        f"{WEB}/loans",
        data={
            "kind": SCORE_KIND,
            "object_id": str(score_set.id),
            "recipient": "Frieda Muster",
            "contact": "frieda@example.org",
            "condition": "used",
            "note": "Posaune 3 fehlt",
        },
    )
    loan = db_session.scalars(select(Loan)).one()

    response = client.get(f"{WEB}/loans/{loan.id}/slip.pdf")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["content-disposition"] == (
        f'inline; filename="Leihschein-{today().isoformat()}.pdf"'
    )
    text = flat(pdf_text(response.content))
    for expected in (
        "Leihschein",
        "Stadtkapelle Beispielstadt",
        "Frieda Muster",
        "frieda@example.org",
        "Böhmischer Traum",
        "Gebraucht",
        "Posaune 3 fehlt",
    ):
        assert expected in text


def test_inventory_slip_covers_the_set_but_not_other_handovers(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """An Ausgabeschein lists the main item and its part, not other days or other recipients."""
    main = make_inventory_item(db_session, group, "Euphonium Hauptstück")
    part = add_part(db_session, main, make_inventory_item(db_session, group, "Euphonium Koffer"))
    db_session.commit()
    day_before = make_inventory_item(db_session, group, "Klarinette Gestern")
    other_person = make_inventory_item(db_session, group, "Trompete Anderer")
    yesterday = (today() - timedelta(days=1)).isoformat()
    for item, name, extra in (
        (main, "Frieda Muster", {"with_parts": "true"}),
        (day_before, "Frieda Muster", {"issued_on": yesterday}),
        (other_person, "Karl Beispiel", {}),
    ):
        client.post(
            f"{WEB}/loans",
            data={"kind": ITEM_KIND, "object_id": str(item.id), "recipient": name, **extra},
        )
    # Both other handovers exist, so their absence from the slip is meaningful
    assert db_session.scalars(select(Loan).where(Loan.object_id == day_before.id)).one()
    assert db_session.scalars(select(Loan).where(Loan.object_id == other_person.id)).one()
    main_loan = db_session.scalars(select(Loan).where(Loan.object_id == main.id)).one()
    assert db_session.scalars(select(Loan).where(Loan.object_id == part.id)).one()

    response = client.get(f"{WEB}/loans/{main_loan.id}/slip.pdf")

    assert response.status_code == 200
    assert "Ausgabeschein-" in response.headers["content-disposition"]
    text = flat(pdf_text(response.content))
    assert "Ausgabeschein" in text
    assert "Euphonium Hauptstück" in text
    assert "Euphonium Koffer" in text
    assert "Klarinette Gestern" not in text
    assert "Trompete Anderer" not in text


def test_slip_answers_404_403_and_409_by_rights_and_state(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
) -> None:
    """Non-member 404, member without lending right 403, foreign loan 404, returned loan 409."""
    score_set = make_score_set(db_session, group)
    loan = put_loan(db_session, group, score_set.id)
    old_set = make_score_set(db_session, group, "Alt")
    returned = put_loan(db_session, group, old_set.id, returned=True)
    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    foreign = put_loan(db_session, other, make_score_set(db_session, other, "Fremd").id)
    outsider = make_user(db_session, "Nina Fremd")
    reader = make_user(db_session, "Max Leser")
    add_member(db_session, group, reader, Role.MEMBER)
    keeper_user = make_user(db_session, "Iris Beispiel")
    add_member(db_session, group, keeper_user, Role.EDITOR)

    log_in(client, outsider, settings)
    assert client.get(f"{WEB}/loans/{loan.id}/slip.pdf").status_code == 404

    log_in(client, reader, settings)
    assert client.get(f"{WEB}/loans/{loan.id}/slip.pdf").status_code == 403

    log_in(client, keeper_user, settings)
    assert client.get(f"{WEB}/loans/{foreign.id}/slip.pdf").status_code == 404
    assert client.get(f"{WEB}/loans/{returned.id}/slip.pdf").status_code == 409
    assert client.get(f"{WEB}/loans/{loan.id}/slip.pdf").status_code == 200


def test_api_slip_returns_the_pdf_and_refuses_without_the_right(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """The API route gives the PDF with a lending right and 403 without it."""
    loan = put_loan(db_session, group, make_score_set(db_session, group, "Böhmischer Traum").id)
    editor = make_user(db_session, "Iris Beispiel")
    add_member(db_session, group, editor, Role.EDITOR)
    reader = make_user(db_session, "Max Leser")
    add_member(db_session, group, reader, Role.MEMBER)

    def header(user: User) -> dict[str, str]:
        return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))

    allowed = client.get(f"{API}/loans/{loan.id}/slip", headers=header(editor))
    refused = client.get(f"{API}/loans/{loan.id}/slip", headers=header(reader))

    assert allowed.status_code == 200
    assert allowed.headers["content-type"] == "application/pdf"
    assert "Böhmischer Traum" in pdf_text(allowed.content)
    assert refused.status_code == 403


def test_png_logo_is_drawn_and_svg_logo_is_drawn_through_its_print_png(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
) -> None:
    """A PNG logo is converted and drawn; an SVG logo is drawn from its print PNG (#681)."""
    loan = put_loan(db_session, group, make_score_set(db_session, group).id)
    store = file_store(settings)

    store_logo_file(settings, group, "logo-test.png", png_bytes())
    db_session.commit()
    converted = logo_png(store, group)
    with_logo = client.get(f"{WEB}/loans/{loan.id}/slip.pdf")

    assert converted is not None
    assert converted.startswith(b"\x89PNG")
    assert with_logo.status_code == 200
    assert pymupdf.open("pdf", with_logo.content)[0].get_images()

    store_logo_file(
        settings,
        group,
        "logo-test.svg",
        b'<svg xmlns="http://www.w3.org/2000/svg" width="20" height="10">'
        b'<rect width="20" height="10" fill="#ff0000"/></svg>',
    )
    db_session.commit()
    from_svg = client.get(f"{WEB}/loans/{loan.id}/slip.pdf")

    assert logo_png(store, group) is not None
    assert from_svg.status_code == 200
    assert pymupdf.open("pdf", from_svg.content)[0].get_images()

    store_logo_file(settings, group, "logo-test2.svg", b'<svg xmlns="http://www.w3.org/2000/svg">')
    db_session.commit()
    without = client.get(f"{WEB}/loans/{loan.id}/slip.pdf")

    assert logo_png(store, group) is None
    assert without.status_code == 200
    assert not pymupdf.open("pdf", without.content)[0].get_images()


def make_slip(lines: tuple[SlipLine, ...], recipient: str = "Frieda Muster") -> Slip:
    """Builds a slip without database.

    :param lines: The objects.
    :param recipient: Name of the recipient.
    :return: The slip.
    """
    return Slip(
        title="Leihschein",
        group_name="Stadtkapelle Beispielstadt",
        logo=None,
        recipient=recipient,
        contact="",
        issued_on=today(),
        issued_by="Iris Beispiel",
        lines=lines,
        notes=(),
        created_on=today(),
        return_url=f"http://testserver{WEB}/loans/{uuid.UUID(int=1)}/handover",
    )


def test_many_lines_run_over_several_pages_with_a_page_footer() -> None:
    """60 objects need more than one page and every page says "Seite n von N"."""
    lines = tuple(SlipLine(f"A-{number} Stück {number}", "", None) for number in range(60))

    document = pymupdf.open("pdf", render_slip(make_slip(lines)))

    assert document.page_count > 1
    assert f"Seite 1 von {document.page_count}" in document[0].get_text()
    assert f"Seite {document.page_count} von {document.page_count}" in document[-1].get_text()


def test_very_long_text_stays_inside_the_page() -> None:
    """A recipient and an object name of hundreds of characters never reach beyond the page edge."""
    long_text = "Überlänge" * 80
    slip = make_slip(
        (SlipLine(long_text, long_text, None), SlipLine("Kurz", "", None)), recipient=long_text
    )

    document = pymupdf.open("pdf", render_slip(slip))

    assert document.page_count >= 1
    for page in document:
        for x0, _y0, x1, _y1, *_rest in page.get_text("blocks"):
            assert x0 >= MARGIN - 1
            assert x1 <= PAGE_WIDTH - MARGIN + 1


def test_scan_page_links_the_slip_of_an_open_issue_only(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The scan page links the slip of an open issue of the group, not of foreign or random ids."""
    item = make_inventory_item(db_session, group, "Tuba")
    response = client.post(
        f"{WEB}/inventory/scan",
        data={
            "mode": "issue",
            "step": "confirm",
            "item": [str(item.id)],
            "recipient": "Frieda Muster",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    location = response.headers["location"]
    loan = db_session.scalars(select(Loan).where(Loan.object_id == item.id)).one()
    assert location == f"{WEB}/inventory/scan?mode=issue&slip={loan.id}"
    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    foreign = put_loan(db_session, other, uuid.uuid4(), kind=ITEM_KIND)

    shown = client.get(location)
    foreign_page = client.get(f"{WEB}/inventory/scan?mode=issue&slip={foreign.id}")
    random_page = client.get(f"{WEB}/inventory/scan?mode=issue&slip={uuid.uuid4()}")

    assert f"/loans/{loan.id}/slip.pdf" in shown.text
    assert "slip.pdf" not in foreign_page.text
    assert "slip.pdf" not in random_page.text


def titled_loans(
    db: Session, group: Group, titles: tuple[str, ...], **loan_args: Any
) -> list[Loan]:
    """Creates one open loan per invented score set title.

    :param db: Database session.
    :param group: Lending group.
    :param titles: Titles of the score sets.
    :param loan_args: Further arguments of ``put_loan``, the same for every loan.
    :return: The loans in the order of the titles.
    """
    return [
        put_loan(db, group, make_score_set(db, group, title).id, **loan_args) for title in titles
    ]


def line_slip(due_days: tuple[int, ...]) -> str:
    """Draws a slip with one object per planned return and reads its text.

    :param due_days: Days from today for each object.
    :return: The text of the PDF with white space collapsed.
    """
    lines = tuple(
        SlipLine(f"Stück {number}", "", today() + timedelta(days=days))
        for number, days in enumerate(due_days)
    )
    return flat(pdf_text(render_slip(make_slip(lines))))


def rows_slip(rows: int) -> pymupdf.Document:
    """Draws a slip with a number of objects without a planned return.

    :param rows: Number of objects.
    :return: The drawn PDF.
    """
    lines = tuple(SlipLine(f"Stück {number}", "", None) for number in range(rows))
    return pymupdf.open("pdf", render_slip(make_slip(lines)))


def qr_pages(document: pymupdf.Document) -> list[int]:
    """Finds the pages that carry the QR code, drawn as a block of black rectangles.

    :param document: The drawn slip.
    :return: Indexes of the pages with a drawing at least half as large as ``QR_EDGE`` each way.
    """
    return [
        index
        for index, page in enumerate(document)
        if any(
            drawing["rect"].width > QR_EDGE / 2 and drawing["rect"].height > QR_EDGE / 2
            for drawing in page.get_drawings()
        )
    ]


@pytest.mark.parametrize("rows", range(15, 26))
def test_return_block_is_never_split_over_two_pages(rows: int) -> None:
    """Near the page edge, the QR code and its heading "Rückgabe" share exactly one page."""
    document = rows_slip(rows)

    heading = [i for i, page in enumerate(document) if RETURN_HEADING in page.get_text()]
    code = qr_pages(document)
    assert len(code) == 1
    assert heading == code


def test_row_counts_of_the_return_block_test_cover_the_page_edge() -> None:
    """The tested row counts give one page and two pages, else the test above proves nothing."""
    assert {rows_slip(rows).page_count for rows in range(15, 26)} == {1, 2}


def test_pdf_offers_the_return_and_asks_for_no_signature_by_default() -> None:
    """The PDF says "Rückgabe" with the code; without the setting of #420 nobody signs it."""
    text = flat(pdf_text(render_slip(make_slip((SlipLine("Stück 1", "", None),)))))

    assert RETURN_HEADING in text
    assert "unterschrift" not in text.lower()


def test_qr_code_carries_the_return_address_of_the_slip(monkeypatch: pytest.MonkeyPatch) -> None:
    """The code is drawn with exactly ``Slip.return_url``, nothing else."""
    drawn: list[str] = []
    monkeypatch.setattr(slip_render, "draw_qr", lambda _page, _box, url: drawn.append(url))
    slip = make_slip((SlipLine("Stück 1", "", None),))

    render_slip(slip)

    assert drawn == [slip.return_url]


def test_header_says_see_list_for_different_returns_and_the_day_for_equal_ones() -> None:
    """Mixed planned returns give "siehe Liste" in the head, one common day is printed instead."""
    mixed = line_slip((3, 9))
    same = line_slip((5, 5))

    assert "siehe Liste" in mixed
    assert "siehe Liste" not in same
    assert (today() + timedelta(days=5)).strftime("%d.%m.%Y") in same


def test_same_note_on_several_loans_of_a_handover_is_printed_once(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Three loans of one handover with the same note give the note exactly once in the PDF."""
    loans = titled_loans(
        db_session, group, ("Titel Eins", "Titel Zwei", "Titel Drei"), note="Mappe liegt lose"
    )

    response = client.get(f"{WEB}/loans/{loans[0].id}/slip.pdf")

    text = flat(pdf_text(response.content))
    assert response.status_code == 200
    assert "Titel Drei" in text
    assert text.count("Mappe liegt lose") == 1


def test_object_that_cannot_be_found_any_more_is_named_deleted(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A loan whose object is unknown to ``describe`` still prints, as "<Label> (gelöscht)"."""
    loan = put_loan(db_session, group, uuid.uuid4())

    response = client.get(f"{WEB}/loans/{loan.id}/slip.pdf")

    assert response.status_code == 200
    assert "(gelöscht)" in flat(pdf_text(response.content))


def test_member_recipient_groups_by_membership_not_by_display_name(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Two issues on one day to a member share a slip; a namesake member is not on it."""
    first = add_member(db_session, group, make_user(db_session, "Max Leser"), Role.MEMBER)
    namesake = add_member(db_session, group, make_user(db_session, "Max Leser"), Role.MEMBER)
    mine = titled_loans(
        db_session, group, ("Titel Eins", "Titel Zwei"), name="Max Leser", membership_id=first.id
    )
    titled_loans(db_session, group, ("Titel Fremd",), name="Max Leser", membership_id=namesake.id)

    text = flat(pdf_text(client.get(f"{WEB}/loans/{mine[0].id}/slip.pdf").content))

    assert "Titel Eins" in text
    assert "Titel Zwei" in text
    assert "Titel Fremd" not in text


def test_same_name_with_other_contact_is_not_on_the_same_slip(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Two people called alike but reachable differently get separate slips."""
    mine = titled_loans(db_session, group, ("Titel Eins",), contact="a@example.org")
    titled_loans(db_session, group, ("Titel Fremd",), contact="b@example.org")

    text = flat(pdf_text(client.get(f"{WEB}/loans/{mine[0].id}/slip.pdf").content))

    assert "Titel Eins" in text
    assert "Titel Fremd" not in text


def test_same_recipient_issued_by_someone_else_is_not_on_the_same_slip(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The same recipient on the same day, issued by two people, gets two slips."""
    other = make_user(db_session, "Karl Ausgeber")
    mine = titled_loans(db_session, group, ("Titel Eins",), issued_by_id=keeper.id)
    titled_loans(db_session, group, ("Titel Fremd",), issued_by_id=other.id)

    text = flat(pdf_text(client.get(f"{WEB}/loans/{mine[0].id}/slip.pdf").content))

    assert "Titel Eins" in text
    assert "Titel Fremd" not in text


def test_slip_is_rate_limited_to_429(settings: Settings, db_session: Session, group: Group) -> None:
    """With ``slips=1/60`` the second request of a user answers 429."""
    user = make_user(db_session, "Iris Beispiel")
    add_member(db_session, group, user, Role.EDITOR)
    loan = put_loan(db_session, group, make_score_set(db_session, group).id)
    application = own_app(
        settings, db_session, FakeIdp(), rate_limits_enabled=True, rate_limits="slips=1/60"
    )

    with TestClient(application) as limited:
        log_in(limited, user, settings)
        answers = [limited.get(f"{WEB}/loans/{loan.id}/slip.pdf").status_code for _ in range(2)]

    assert answers == [200, 429]


def test_api_slip_answers_404_for_foreign_loans_and_outsiders_and_409_for_returned(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """Foreign loan 404, non-member 404, returned loan 409, the open one 200."""
    editor = make_user(db_session, "Iris Beispiel")
    add_member(db_session, group, editor, Role.EDITOR)
    outsider = make_user(db_session, "Nina Fremd")
    open_loan = put_loan(db_session, group, make_score_set(db_session, group, "Offen").id)
    returned = put_loan(
        db_session, group, make_score_set(db_session, group, "Alt").id, returned=True
    )
    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    foreign = put_loan(db_session, other, make_score_set(db_session, other, "Fremd").id)

    def status_of(loan: Loan, user: User) -> int:
        header = bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))
        return client.get(f"{API}/loans/{loan.id}/slip", headers=header).status_code

    assert status_of(foreign, editor) == 404
    assert status_of(open_loan, outsider) == 404
    assert status_of(returned, editor) == 409
    assert status_of(open_loan, editor) == 200


def test_slip_comes_from_a_read_only_account_but_not_from_one_in_deletion(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Reading goes on in a read-only account (200), an account marked for deletion answers 404."""
    loan = put_loan(db_session, group, make_score_set(db_session, group).id)

    group.account.state = AccountState.READ_ONLY
    db_session.commit()
    read_only = client.get(f"{WEB}/loans/{loan.id}/slip.pdf")
    group.account.state = AccountState.DELETION
    db_session.commit()
    deleted = client.get(f"{WEB}/loans/{loan.id}/slip.pdf")

    assert read_only.status_code == 200
    assert deleted.status_code == 404


def test_logo_with_too_many_pixels_is_left_out(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """A tiny PNG that unpacks to more than LOGO_MAX_PIXELS gives no logo, the slip is still 200."""
    side = 6000
    assert side * side > LOGO_MAX_PIXELS
    buffer = io.BytesIO()
    Image.new("L", (side, side), 255).save(buffer, format="PNG")
    store_logo_file(settings, group, "logo-big.png", buffer.getvalue())
    db_session.commit()
    loan = put_loan(db_session, group, make_score_set(db_session, group).id)

    response = client.get(f"{WEB}/loans/{loan.id}/slip.pdf")

    assert logo_png(file_store(settings), group) is None
    assert response.status_code == 200
    assert not pymupdf.open("pdf", response.content)[0].get_images()


def test_broken_logo_file_gives_no_logo(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """A file called .png that is no image gives None and a slip without picture."""
    store_logo_file(settings, group, "logo-broken.png", b"\x89PNG\r\n\x1a\nnot really a picture")
    db_session.commit()
    loan = put_loan(db_session, group, make_score_set(db_session, group).id)

    response = client.get(f"{WEB}/loans/{loan.id}/slip.pdf")

    assert logo_png(file_store(settings), group) is None
    assert response.status_code == 200
    assert not pymupdf.open("pdf", response.content)[0].get_images()


def test_more_loans_than_max_lines_are_named_in_one_line(
    client: TestClient,
    db_session: Session,
    group: Group,
    keeper: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With MAX_LINES 3 and five loans the slip lists three and says "… und 2 weitere"."""
    monkeypatch.setattr(slip_module, "MAX_LINES", 3)
    titles = ("Titel Eins", "Titel Zwei", "Titel Drei", "Titel Vier", "Titel Fuenf")
    loans = titled_loans(db_session, group, titles)

    response = client.get(f"{WEB}/loans/{loans[0].id}/slip.pdf")

    text = flat(pdf_text(response.content))
    assert response.status_code == 200
    assert "… und 2 weitere" in text
    for shown in titles[:3]:
        assert shown in text
    for hidden in titles[3:]:
        assert hidden not in text


def test_scan_page_to_return_shows_no_slip_link(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The slip link belongs to the page to issue; ``mode=return`` with an open id shows none."""
    item = make_inventory_item(db_session, group, "Tuba")
    client.post(
        f"{WEB}/inventory/scan",
        data={"mode": "issue", "step": "confirm", "item": [str(item.id)], "recipient": "Frieda"},
    )
    loan = db_session.scalars(select(Loan).where(Loan.object_id == item.id)).one()

    issuing = client.get(f"{WEB}/inventory/scan?mode=issue&slip={loan.id}")
    returning = client.get(f"{WEB}/inventory/scan?mode=return&slip={loan.id}")

    assert f"/loans/{loan.id}/slip.pdf" in issuing.text
    assert returning.status_code == 200
    assert "slip.pdf" not in returning.text


def test_build_slip_gives_the_return_address_of_the_page_for_the_handover(
    db_session: Session, settings: Settings, group: Group, keeper: User
) -> None:
    """``Slip.return_url`` is ``<BASE_URL>/g/<slug>/loans/<id>/handover``, a slash at the end of
    ``BASE_URL`` is dropped."""
    loan = put_loan(db_session, group, make_score_set(db_session, group).id)
    ctx = SimpleNamespace(group=group)
    expected = f"http://testserver/g/beispiel/loans/{loan.id}/handover"

    assert slip_module.return_url("http://testserver", ctx, loan) == expected  # type: ignore[arg-type]
    assert slip_module.return_url("http://testserver/", ctx, loan) == expected  # type: ignore[arg-type]


def test_web_slip_uses_the_base_url_of_the_settings_for_the_code(
    settings: Settings,
    db_session: Session,
    group: Group,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The route builds the slip with ``BASE_URL`` of the running app, not a fixed host."""
    user = make_user(db_session, "Iris Beispiel")
    add_member(db_session, group, user, Role.EDITOR)
    loan = put_loan(db_session, group, make_score_set(db_session, group).id)
    seen: list[str] = []
    real = loan_routes.render_slip
    monkeypatch.setattr(
        loan_routes, "render_slip", lambda slip: (seen.append(slip.return_url), real(slip))[1]
    )
    application = own_app(settings, db_session, FakeIdp(), base_url="https://tutti.example.org/")

    with TestClient(application) as own:
        log_in(own, user, settings)
        response = own.get(f"{WEB}/loans/{loan.id}/slip.pdf")

    assert response.status_code == 200
    assert seen == [f"https://tutti.example.org/g/beispiel/loans/{loan.id}/handover"]


def test_build_slip_return_url_matches_the_test_base_url(
    db_session: Session, group: Group, keeper: User, settings: Settings
) -> None:
    """``build_slip`` with the test settings (``http://testserver``) carries the page address."""
    loan = put_loan(db_session, group, make_score_set(db_session, group).id)
    ctx = load_group_context(group.slug, keeper, db_session)

    slip = build_slip(db_session, ctx, file_store(settings), loan.id, settings.base_url)

    assert slip.return_url == f"http://testserver{WEB}/loans/{loan.id}/handover"


def handover_url(loan: Loan) -> str:
    """Gives the address of the page the QR code of a slip opens.

    :param loan: The loan the slip was printed for.
    :return: Path of the page.
    """
    return f"{WEB}/loans/{loan.id}/handover"


def take_boxes(html: str) -> list[str]:
    """Finds the tick boxes of the rows on the page that takes a handover back.

    :param html: The page.
    :return: The ``<input>`` tags named ``take``.
    """
    return re.findall(r'<input[^>]*name="take"[^>]*>', html, flags=re.DOTALL)


def test_handover_page_lists_everything_still_out_with_all_boxes_ticked(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Three open loans of one handover give 200, every title and three ticked boxes."""
    loans = titled_loans(db_session, group, ("Titel Eins", "Titel Zwei", "Titel Drei"))

    response = client.get(handover_url(loans[0]), follow_redirects=False)

    assert response.status_code == 200
    for title in ("Titel Eins", "Titel Zwei", "Titel Drei"):
        assert title in response.text
    boxes = take_boxes(response.text)
    assert len(boxes) == 3
    assert all("checked" in box for box in boxes)


def test_handover_page_leaves_out_other_handovers(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Another recipient and another day do not appear on the page of this handover."""
    mine = titled_loans(db_session, group, ("Titel Eins", "Titel Zwei"))
    titled_loans(db_session, group, ("Titel Anderer",), name="Karl Beispiel")
    titled_loans(db_session, group, ("Titel Gestern",), issued_on=today() - timedelta(days=5))

    text = client.get(handover_url(mine[0])).text

    assert "Titel Zwei" in text
    assert "Titel Anderer" not in text
    assert "Titel Gestern" not in text


def test_handover_with_one_open_loan_opens_the_usual_return_form(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """One open loan left: 303 to its return form, also from the link of the returned one."""
    first = put_loan(
        db_session, group, make_score_set(db_session, group, "Zurück").id, returned=True
    )
    second = put_loan(db_session, group, make_score_set(db_session, group, "Noch da").id)

    from_open = client.get(handover_url(second), follow_redirects=False)
    from_returned = client.get(handover_url(first), follow_redirects=False)

    assert from_open.status_code == 303
    assert from_open.headers["location"] == f"{WEB}/loans/{second.id}/return"
    assert from_returned.status_code == 303
    assert from_returned.headers["location"] == f"{WEB}/loans/{second.id}/return"


def test_handover_with_nothing_open_goes_to_the_list_and_says_so(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """All back: 303 to the list of loans with the message that everything is back."""
    loan = put_loan(db_session, group, make_score_set(db_session, group).id, returned=True)

    response = client.get(handover_url(loan), follow_redirects=False)
    page = client.get(response.headers["location"])

    assert response.status_code == 303
    assert response.headers["location"] == f"{WEB}/loans"
    assert "Alles von diesem Schein ist schon zurück." in page.text


def test_link_of_a_returned_loan_still_shows_the_rest_of_the_handover(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """After taking back the first loan, its slip link lists the other two and not the first."""
    loans = titled_loans(db_session, group, ("Titel Eins", "Titel Zwei", "Titel Drei"))
    taken = client.post(
        handover_url(loans[0]),
        data={"row": [str(loans[0].id)], "take": [str(loans[0].id)], "condition": [""]},
        follow_redirects=False,
    )
    assert taken.status_code == 303
    db_session.refresh(loans[0])
    assert loans[0].returned_on is not None

    response = client.get(handover_url(loans[0]), follow_redirects=False)

    assert response.status_code == 200
    assert "Titel Zwei" in response.text
    assert "Titel Drei" in response.text
    assert "Titel Eins" not in response.text
    assert len(take_boxes(response.text)) == 2


def test_taking_back_two_of_three_gives_each_its_own_state_and_the_note(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Two ticked rows come back with their own ``condition_in`` and the note, the third stays."""
    loans = titled_loans(db_session, group, ("Titel Eins", "Titel Zwei", "Titel Drei"))
    day = (today() - timedelta(days=1)).isoformat()

    response = client.post(
        handover_url(loans[0]),
        data={
            "returned_on": day,
            "note": "Alles abgegeben",
            "row": [str(entry.id) for entry in loans],
            "take": [str(loans[0].id), str(loans[2].id)],
            "condition": ["gut", "new", "defective"],
        },
        follow_redirects=False,
    )
    page = client.get(response.headers["location"])

    assert response.status_code == 303
    assert response.headers["location"] == f"{WEB}/loans"
    assert "2 Objekte zurückgenommen." in page.text
    for entry in loans:
        db_session.refresh(entry)
    first, second, third = loans
    assert (first.returned_on, third.returned_on) == (date.fromisoformat(day),) * 2
    assert (first.condition_in, third.condition_in) == ("good", "defective")
    assert "Alles abgegeben" in (first.note or "")
    assert "Alles abgegeben" in (third.note or "")
    assert second.returned_on is None
    assert second.condition_in is None
    assert "Alles abgegeben" not in (second.note or "")


def test_taking_back_one_object_says_objekt_in_the_singular(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """One ticked row gives the message "1 Objekt zurückgenommen."."""
    loans = titled_loans(db_session, group, ("Titel Eins", "Titel Zwei"))

    response = client.post(
        handover_url(loans[0]),
        data={
            "row": [str(entry.id) for entry in loans],
            "take": [str(loans[1].id)],
            "condition": ["", ""],
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert "1 Objekt zurückgenommen." in client.get(response.headers["location"]).text


def test_foreign_ids_in_take_are_ignored(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Loans of another handover or another group in ``take`` stay open, the own ones come back."""
    mine = titled_loans(db_session, group, ("Titel Eins", "Titel Zwei"))
    (elsewhere,) = titled_loans(db_session, group, ("Titel Anderer",), name="Karl Beispiel")
    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    (abroad,) = titled_loans(db_session, other, ("Titel Fremd",))

    response = client.post(
        handover_url(mine[0]),
        data={
            "row": [str(entry.id) for entry in mine],
            "take": [str(mine[0].id), str(elsewhere.id), str(abroad.id)],
            "condition": ["", ""],
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    for entry in (*mine, elsewhere, abroad):
        db_session.refresh(entry)
    assert mine[0].returned_on is not None
    assert mine[1].returned_on is None
    assert elsewhere.returned_on is None
    assert abroad.returned_on is None


def test_only_foreign_ids_in_take_count_as_nothing_chosen(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A ``take`` with only an id of another handover answers 422 and returns nothing."""
    mine = titled_loans(db_session, group, ("Titel Eins", "Titel Zwei"))
    (elsewhere,) = titled_loans(db_session, group, ("Titel Anderer",), name="Karl Beispiel")

    response = client.post(
        handover_url(mine[0]),
        data={"row": [str(entry.id) for entry in mine], "take": [str(elsewhere.id)]},
    )

    assert response.status_code == 422
    assert "Wähle mindestens eine Zeile." in response.text
    for entry in (*mine, elsewhere):
        db_session.refresh(entry)
        assert entry.returned_on is None


def test_nothing_ticked_answers_422_and_keeps_the_entries(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """No ticked row: 422 with the message, the page again with the typed state, nothing back."""
    loans = titled_loans(db_session, group, ("Titel Eins", "Titel Zwei"))

    response = client.post(
        handover_url(loans[0]),
        data={
            "row": [str(entry.id) for entry in loans],
            "condition": ["needs_repair", ""],
            "note": "Vermerk",
        },
    )

    assert response.status_code == 422
    assert "Wähle mindestens eine Zeile." in response.text
    assert '<option value="needs_repair" selected>Reparaturbedürftig</option>' in response.text
    assert "Vermerk" in response.text
    for entry in loans:
        db_session.refresh(entry)
        assert entry.returned_on is None


def test_return_before_the_issue_answers_422_and_returns_nothing(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A day before the issue: 422 with the message, none of the ticked loans comes back."""
    loans = titled_loans(db_session, group, ("Titel Eins", "Titel Zwei"))
    before = (loans[0].issued_on - timedelta(days=1)).isoformat()

    response = client.post(
        handover_url(loans[0]),
        data={
            "returned_on": before,
            "row": [str(entry.id) for entry in loans],
            "take": [str(entry.id) for entry in loans],
            "condition": ["", ""],
        },
    )

    assert response.status_code == 422
    assert "Die Rückgabe kann nicht vor der Ausgabe liegen." in response.text
    for entry in loans:
        db_session.refresh(entry)
        assert entry.returned_on is None
        assert entry.condition_in is None


def test_handover_page_answers_404_403_and_404_for_foreign_loans(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """GET and POST: non-member 404, member without lending right 403, loan of another group 404."""
    loans = titled_loans(db_session, group, ("Titel Eins", "Titel Zwei"))
    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    (foreign,) = titled_loans(db_session, other, ("Titel Fremd",))
    outsider = make_user(db_session, "Nina Fremd")
    reader = make_user(db_session, "Max Leser")
    add_member(db_session, group, reader, Role.MEMBER)
    keeper_user = make_user(db_session, "Iris Beispiel")
    add_member(db_session, group, keeper_user, Role.EDITOR)
    form = {"row": [str(loans[0].id)], "take": [str(loans[0].id)], "condition": [""]}

    log_in(client, outsider, settings)
    assert client.get(handover_url(loans[0])).status_code == 404
    assert client.post(handover_url(loans[0]), data=form).status_code == 404

    log_in(client, reader, settings)
    assert client.get(handover_url(loans[0])).status_code == 403
    assert client.post(handover_url(loans[0]), data=form).status_code == 403

    log_in(client, keeper_user, settings)
    assert client.get(handover_url(foreign)).status_code == 404
    assert client.post(handover_url(foreign), data=form).status_code == 404
    assert client.get(f"{WEB}/loans/{uuid.uuid4()}/handover").status_code == 404
    for entry in (*loans, foreign):
        db_session.refresh(entry)
        assert entry.returned_on is None


def test_locked_loan_is_reloaded_after_a_return_committed_elsewhere(
    db_session: Session, group: Group, keeper: User
) -> None:
    """``loan_in_group`` with the lock reloads a loan the session holds, so a parallel return shows.

    The handover page loads the loans unlocked first. If another request takes one back before
    the lock, the identity map would still hold ``returned_on = None`` and ``return_loan`` would
    pass twice; ``populate_existing`` on the locked query prevents that.

    The test session lives in one outer transaction, a second connection would not see its
    rows. So the other request is simulated by a plain ``UPDATE`` that bypasses the ORM: the
    database changes, the object in the identity map stays stale, as after a foreign commit.
    """
    (loan,) = titled_loans(db_session, group, ("Titel Eins",))
    ctx = load_group_context(group.slug, keeper, db_session)
    (listed,) = open_handover(db_session, ctx, loan)
    assert listed.returned_on is None
    day = today() - timedelta(days=1)

    db_session.execute(
        update(Loan).where(Loan.id == loan.id).values(returned_on=day),
        execution_options={"synchronize_session": False},
    )
    assert listed.returned_on is None  # stale, as in a session that did not see the commit

    locked, _kind = loan_in_group(db_session, ctx, loan.id)

    assert locked is listed
    assert locked.returned_on == day
    with pytest.raises(LoanError, match="schon abgeschlossen"):
        return_loan(db_session, ctx, locked)


def test_failing_second_row_rolls_back_the_first_return_of_the_handover(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """An unknown state on the second ticked row answers 422 and takes back neither loan.

    The first row is valid and gets returned inside the transaction; the error of the second
    must roll it back with its "returned" event and the ``loans_returned`` figure.
    """
    loans = titled_loans(db_session, group, ("Titel Eins", "Titel Zwei"))

    response = client.post(
        handover_url(loans[0]),
        data={
            "row": [str(entry.id) for entry in loans],
            "take": [str(entry.id) for entry in loans],
            "condition": ["gut", "Kratzer"],
        },
    )

    assert response.status_code == 422
    assert "Unbekannter Zustand" in response.text
    for entry in loans:
        db_session.refresh(entry)
        assert entry.returned_on is None
        assert entry.condition_in is None
    events = db_session.scalars(
        select(ObjectEvent)
        .where(
            ObjectEvent.object_id.in_([entry.object_id for entry in loans]),
            ObjectEvent.event == "returned",
        )
        .order_by(ObjectEvent.seq)
    ).all()
    assert events == []
    returned_figures = db_session.scalar(
        select(func.count())
        .select_from(UsageDaily)
        .where(UsageDaily.group_id == group.id, UsageDaily.metric == "noten.loans_returned")
    )
    assert returned_figures == 0


def test_more_than_max_lines_entries_in_take_answer_422_and_return_nothing(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """``MAX_LINES + 1`` ids in ``take`` are refused with 422, even with a valid own row ticked."""
    loans = titled_loans(db_session, group, ("Titel Eins", "Titel Zwei"))
    take = [str(loans[0].id)] + [str(uuid.uuid4()) for _ in range(MAX_LINES)]

    response = client.post(
        handover_url(loans[0]),
        data={"row": [str(entry.id) for entry in loans], "take": take, "condition": ["", ""]},
    )

    assert response.status_code == 422
    for entry in loans:
        db_session.refresh(entry)
        assert entry.returned_on is None


def small_spans(content: bytes) -> list[str]:
    """Collects the texts in the small size of the slip above the footer: the lines of facts.

    :param content: The PDF.
    :return: Texts of the spans, pages in order.
    """
    found = []
    for page in pymupdf.open("pdf", content):
        for block in page.get_text("dict")["blocks"]:
            for row in block.get("lines", []):
                for span in row["spans"]:
                    above_footer = span["bbox"][3] < PAGE_HEIGHT - MARGIN - SIZES["small"]
                    if round(span["size"]) == SIZES["small"] and above_footer:
                        found.append(span["text"])
    return found


def test_inventory_slip_shows_maker_serial_number_and_size_below_the_label(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Instrument, part of its set and uniform parts each get their facts, purchase data never."""
    horn = make_inventory_item(db_session, group, "Tenorhorn")
    horn.manufacturer, horn.model, horn.serial_number = "Musterklang", "TH-300", "MK-48213"
    horn.purchase_shop = "Musikhaus Beispielstadt"
    case = add_part(db_session, horn, make_inventory_item(db_session, group, "Tenorhorn Koffer"))
    case.manufacturer = "Koffermacher Muster"
    jackets = create_category(db_session, group, "clothing", "Jacken")
    jacket = make_inventory_item(
        db_session, group, "Uniformjacke", area="clothing", details={"size": "50"}
    )
    jacket.category_id = jackets.id
    tie = make_inventory_item(db_session, group, "Krawatte", area="clothing", details={"size": "M"})
    db_session.commit()
    for item, extra in ((horn, {"with_parts": "true"}), (jacket, {}), (tie, {})):
        client.post(
            f"{WEB}/loans",
            data={
                "kind": ITEM_KIND,
                "object_id": str(item.id),
                "recipient": "Frieda Muster",
                **extra,
            },
        )
    loan = db_session.scalars(select(Loan).where(Loan.object_id == horn.id)).one()

    response = client.get(f"{WEB}/loans/{loan.id}/slip.pdf")

    assert response.status_code == 200
    assert small_spans(response.content) == [
        "Musterklang TH-300 · Seriennr. MK-48213",
        "Koffermacher Muster",
        "Größe 50",
        "Größe M",
    ]
    assert "Musikhaus Beispielstadt" not in pdf_text(response.content)


def test_item_without_facts_gets_no_second_line(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """An instrument without maker, model and serial number shows its label alone."""
    bare = make_inventory_item(db_session, group, "Notenständer", area="other")
    plain_horn = make_inventory_item(db_session, group, "Flügelhorn")
    plain_horn.manufacturer, plain_horn.serial_number = "  ", ""
    db_session.commit()
    for item in (bare, plain_horn):
        client.post(
            f"{WEB}/loans",
            data={"kind": ITEM_KIND, "object_id": str(item.id), "recipient": "Frieda Muster"},
        )
    loan = db_session.scalars(select(Loan).where(Loan.object_id == bare.id)).one()

    response = client.get(f"{WEB}/loans/{loan.id}/slip.pdf")

    assert response.status_code == 200
    assert "Flügelhorn" in pdf_text(response.content)
    assert small_spans(response.content) == []
    assert inventory_slip_details(db_session, group.id, [bare.id, plain_horn.id]) == {}


def test_slip_details_leave_out_items_of_other_groups(db_session: Session, group: Group) -> None:
    """An item another group does not share gives no facts, an id the group sees does."""
    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    foreign = make_inventory_item(db_session, other, "Fremde Tuba")
    foreign.serial_number = "FR-1"
    own = make_inventory_item(db_session, group, "Eigene Tuba")
    own.serial_number = "EI-2"
    db_session.commit()

    found = inventory_slip_details(db_session, group.id, [foreign.id, own.id])

    assert found == {own.id: "Seriennr. EI-2"}


def test_scores_have_no_facts_below_the_label() -> None:
    """The kind of the scores announces no facts, its slip stays as it was."""
    assert SCORE_LOAN_KIND.slip_details is None


def test_long_facts_are_wrapped_shortened_and_stay_on_a4_over_several_pages() -> None:
    """Facts of hundreds of characters take two small lines at most, inside the page edges."""
    long_facts = "Musterklang " + "Überlänge" * 60 + " · Seriennr. " + "9" * 90
    lines = tuple(
        SlipLine(f"IN-{number:04} Tenorhorn", "", None, details=long_facts) for number in range(60)
    )

    content = render_slip(make_slip(lines))
    document = pymupdf.open("pdf", content)

    assert document.page_count > 1
    assert len(small_spans(content)) == 2 * len(lines)
    assert all(text.endswith("…") for text in small_spans(content)[1::2])
    # Lowest baseline of the list, a descender may reach a few points below it
    content_bottom = PAGE_HEIGHT - MARGIN - FOOTER_SPACE
    for page in document:
        for x0, y0, x1, y1, *_rest in page.get_text("blocks"):
            assert x0 >= MARGIN - 1
            assert x1 <= PAGE_WIDTH - MARGIN + 1
            if y0 < content_bottom:
                assert y1 <= content_bottom + 3


def test_partner_group_slip_shows_the_facts_of_shared_items_but_no_purchase_data(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A partner group issuing shared items gets maker, serial number and size."""
    youth = make_group(db_session, "jugend", "Jugendkapelle Beispielstadt", account=group.account)
    youth.enabled_modules = [*youth.enabled_modules, "inventar"]
    horn = make_inventory_item(db_session, group, "Tenorhorn")
    horn.manufacturer, horn.model, horn.serial_number = "Musterklang", "TH-300", "MK-48213"
    horn.purchase_shop, horn.invoice_number = "Musikhaus Beispielstadt", "MB-2026-17"
    horn.purchase_cost = Decimal("2450.00")
    hats = create_category(db_session, group, "clothing", "Hüte")
    hat = make_inventory_item(
        db_session, group, "Uniformhut", area="clothing", details={"size": "58"}
    )
    hat.category_id = hats.id
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    partner = make_user(db_session, "Jonas Muster")
    add_member(db_session, youth, partner, Role.EDITOR)
    db_session.commit()
    log_in(client, partner, settings)
    for item in (horn, hat):
        issued = client.post(
            "/g/jugend/loans",
            data={"kind": ITEM_KIND, "object_id": str(item.id), "recipient": "Frieda Muster"},
            follow_redirects=False,
        )
        assert issued.status_code == 303
    loan = db_session.scalars(select(Loan).where(Loan.object_id == horn.id)).one()
    assert loan.group_id == youth.id

    response = client.get(f"/g/jugend/loans/{loan.id}/slip.pdf")

    assert response.status_code == 200
    assert small_spans(response.content) == [
        "Musterklang TH-300 · Seriennr. MK-48213",
        "Größe 58",
    ]
    text = flat(pdf_text(response.content))
    for purchase in ("Musikhaus Beispielstadt", "MB-2026-17", "2450", "2.450"):
        assert purchase not in text


def test_slip_pages_stay_balanced_and_draw_the_same_with_keep_balanced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``keep_balanced`` leaves wrapped, balanced pages and the same text as without it (#781)."""
    lines = tuple(SlipLine(f"A-{number} Stück {number}", "", None) for number in range(60))
    slip = make_slip(lines)

    kept = pymupdf.open("pdf", render_slip(slip))
    monkeypatch.setattr(slip_render, "keep_balanced", lambda page: page)
    plain = pymupdf.open("pdf", render_slip(slip))

    assert kept.page_count == plain.page_count > 1
    for page in kept:
        assert page.is_wrapped
        assert page._count_q_balance() == (0, 0)
    assert [page.get_text() for page in kept] == [page.get_text() for page in plain]
