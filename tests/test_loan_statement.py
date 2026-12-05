# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the combined slip of a person (#434): content, rights, API and "Meine Ausrüstung".

``loans/statement.py`` collects every open loan of one person, one section per kind,
``loans/statement_render.py`` draws it as PDF. Whoever lends gets it from the page of a person
(#433) with the kinds they may lend; a member gets their own under "Meine Ausrüstung" with the
kinds whose objects they may see by name (#424). The tests read the text of the PDF with PyMuPDF
and cover the sections, the details below an object (#422), the terms of each scope once (#419),
the lines to sign (#420), 404 / 403 / 409, the rate limit and the buttons. Nothing is stored.
Groups and people are invented (Beispielstadt).
"""

import re
from datetime import timedelta

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from tests.api_helpers import FakeIdp, use_fake_idp
from tests.factories import add_member, make_group, make_inventory_item, make_score_set, make_user
from tests.helpers import log_in
from tests.test_inventar_pages import member_with
from tests.test_links import own_app
from tests.test_loan_people import ITEM, SCORES, auth, lend
from tutti.access import load_group_context
from tutti.clock import today
from tutti.config import Settings
from tutti.loans import slip as slip_module
from tutti.loans.service import loan_kinds, own_loan_kinds
from tutti.loans.statement import (
    STATEMENT_TITLE,
    Statement,
    StatementLine,
    StatementSection,
    join_words,
)
from tutti.loans.statement_render import render_statement
from tutti.loans.terms import store_terms
from tutti.models import Group, InventoryItem, Loan, Membership, Role, User
from tutti.modules.inventar.access import ISSUE, OWN, READ, WRITE

WEB = "/g/beispiel/loans/people"
API = "/api/v1/g/beispiel/loans/people"
MINE = "/g/beispiel/inventory/mine/statement.pdf"
MINE_API = "/api/v1/g/beispiel/inventory/mine/statement"
NOTEN_TERMS = "Noten bitte in der Mappe lassen."
INSTRUMENT_TERMS = "Instrumente nur im Koffer transportieren."
CLOTHING_TERMS = "Uniformen nur chemisch reinigen."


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


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with scores and inventory and terms for three scopes.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    for scope, text in (
        ("noten", NOTEN_TERMS),
        ("inventar.instrument", INSTRUMENT_TERMS),
        ("inventar.clothing", CLOTHING_TERMS),
    ):
        store_terms(db_session, created, scope, text, None, None)
    db_session.commit()
    return created


@pytest.fixture
def board(db_session: Session, group: Group) -> User:
    """Creates a member with every standard role, who lends scores and items.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Vera Vorstand")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def erika_user(db_session: Session, group: Group) -> User:
    """Creates the member Erika, who may see her own items and read the scores.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    return member_with(db_session, group, ["noten.lesen", OWN], "Erika Muster")


def instrument(db: Session, group: Group, name: str, serial: str = "") -> InventoryItem:
    """Creates an instrument with maker and serial number, the facts below it on the sheet.

    :param db: Database session.
    :param group: The group.
    :param name: Name of the item.
    :param serial: Serial number, empty for none.
    :return: The item.
    """
    created = make_inventory_item(db, group, name)
    created.manufacturer = "Beispielwerk"
    created.serial_number = serial or None
    db.commit()
    return created


@pytest.fixture
def erika_loans(
    db_session: Session, group: Group, erika_user: User, board: User
) -> dict[str, Loan]:
    """Lends Erika a score set, two instruments (two days, two issuers) and a uniform jacket.

    Paul, a person without account, has a drum, and the member Max has a horn; neither may show
    up on Erika's sheet.

    :param db_session: Database session of the test.
    :param group: The group.
    :param erika_user: Erika, who gets the loans.
    :param board: The member who issued the tuba.
    :return: The loans by a short name.
    """
    db = db_session
    erika = membership_of_group(group, erika_user)
    max_member = add_member(db, group, make_user(db, "Max Beispiel"), Role.MEMBER)
    return {
        "scores": lend(
            db,
            group,
            SCORES,
            make_score_set(db, group, "Böhmischer Traum", archive_number="A-12").id,
            membership=erika,
            name="Erika Muster",
            due_on=today() + timedelta(days=30),
        ),
        "tuba": lend(
            db,
            group,
            ITEM,
            instrument(db, group, "Tuba", "T-4711").id,
            membership=erika,
            name="Erika Muster",
            issued_by=board,
        ),
        "trumpet": lend(
            db,
            group,
            ITEM,
            instrument(db, group, "Trompete").id,
            membership=erika,
            name="Erika Alt",
            issued_on=today() - timedelta(days=3),
        ),
        "jacket": lend(
            db,
            group,
            ITEM,
            make_inventory_item(db, group, "Jacke", area="clothing", details={"size": "52"}).id,
            membership=erika,
            name="Erika Muster",
        ),
        "paul": lend(
            db,
            group,
            ITEM,
            make_inventory_item(db, group, "Trommel").id,
            name="Paul Gast",
            contact="0151 000000",
        ),
        "max": lend(
            db,
            group,
            ITEM,
            make_inventory_item(db, group, "Horn").id,
            membership=max_member,
            name="Max Beispiel",
        ),
    }


def pdf_text(content: bytes) -> str:
    """Reads the text of all pages of a PDF, white space collapsed.

    :param content: The PDF.
    :return: The text.
    """
    document = pymupdf.open("pdf", content)
    return re.sub(r"\s+", " ", " ".join(page.get_text() for page in document))


def member_url(group: Group, user: User) -> str:
    """Builds the web address of the combined slip of a member.

    :param group: The group.
    :param user: The member.
    :return: The path.
    """
    return f"{WEB}/members/{membership_of_group(group, user).id}/statement.pdf"


def membership_of_group(group: Group, user: User) -> Membership:
    """Finds the membership of a user in the group, in the session the group was loaded in.

    :param group: The group.
    :param user: The user.
    :return: The membership.
    """
    db = object_session(group)
    assert db is not None
    return db.scalars(
        select(Membership).where(Membership.group_id == group.id, Membership.user_id == user.id)
    ).one()


# --- content ----------------------------------------------------------------------------------


def test_statement_lists_every_open_loan_per_kind_with_details_and_terms_once(
    client: TestClient,
    settings: Settings,
    group: Group,
    board: User,
    erika_user: User,
    erika_loans: dict[str, Loan],
) -> None:
    """Scores and items of every day stand on one sheet, terms of each scope once."""
    log_in(client, board, settings)

    response = client.get(member_url(group, erika_user))

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "private, no-store"
    disposition = response.headers["content-disposition"]
    assert f"Gesamtschein-{today().isoformat()}.pdf" in disposition
    assert "Erika" not in disposition
    text = pdf_text(response.content)
    assert STATEMENT_TITLE in text
    assert "Stadtkapelle Beispielstadt" in text
    # The current name, not the one stored on a loan
    assert "Erika Muster" in text and "Erika Alt" not in text
    assert f"Stand {today().strftime('%d.%m.%Y')}" in text
    assert "Anzahl 4 (1 Notensatz, 3 Gegenstände)" in text
    assert "Notensätze (1)" in text and "Gegenstände (3)" in text
    # Sections in registry order, lines by the day of issue (the jacket was made after the
    # trumpet but issued earlier)
    assert text.index("Notensätze (1)") < text.index("Gegenstände (3)")
    assert text.index("Tuba") < text.index("Jacke") < text.index("Trompete")
    for label in ("A-12 Böhmischer Traum", "Tuba", "Trompete", "Jacke"):
        assert label in text, label
    assert "Beispielwerk · Seriennr. T-4711" in text
    assert "Größe 52" in text
    assert "Trommel" not in text and "Horn" not in text
    for terms in (NOTEN_TERMS, INSTRUMENT_TERMS, CLOTHING_TERMS):
        assert text.count(terms) == 1, terms
    assert text.count("Leihbedingungen – Instrumente") == 1
    # No QR code and no lines to sign by default
    assert not pymupdf.open("pdf", response.content)[0].get_images()
    assert "Unterschrift" not in text


def test_signature_lines_follow_the_switches_of_the_group(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    board: User,
    erika_user: User,
    erika_loans: dict[str, Loan],
) -> None:
    """The lines to sign need ``slip_signatures``, the guardian line also ``slip_guardian_line``."""
    log_in(client, board, settings)
    url = member_url(group, erika_user)
    group.slip_guardian_line = True
    db_session.commit()

    without = pdf_text(client.get(url).content)
    group.slip_signatures = True
    group.slip_guardian_line = False
    db_session.commit()
    signed = pdf_text(client.get(url).content)
    group.slip_guardian_line = True
    db_session.commit()
    guardian = pdf_text(client.get(url).content)

    assert "Empfangsbestätigung" not in without and "Erziehungsberechtigte" not in without
    assert "Empfangsbestätigung" in signed
    assert (
        "die oben aufgeführten Notensätze und Gegenstände erhalten und die Leihbedingungen zur "
        "Kenntnis genommen zu haben" in signed
    )
    assert "Unterschrift Empfänger" in signed and "Unterschrift Ausgebender" in signed
    assert "Erziehungsberechtigte" not in signed
    assert "Unterschrift Erziehungsberechtigte/r" in guardian


def test_scores_are_left_out_for_whoever_may_not_lend_them(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    erika_user: User,
    erika_loans: dict[str, Loan],
) -> None:
    """An Inventarwart who may only read scores gets the items alone, without score terms."""
    keeper = member_with(db_session, group, ["noten.lesen", READ, WRITE, ISSUE], "Ines Inventar")
    log_in(client, keeper, settings)

    text = pdf_text(client.get(member_url(group, erika_user)).content)

    assert "Gegenstände (3)" in text
    assert "Notensätze" not in text and "Böhmischer Traum" not in text
    assert NOTEN_TERMS not in text


def test_person_without_account_is_reached_through_a_loan_with_contact(
    client: TestClient,
    settings: Settings,
    board: User,
    erika_loans: dict[str, Loan],
) -> None:
    """The anchor names the person; the contact is printed, the file name has no name."""
    log_in(client, board, settings)

    response = client.get(f"{WEB}/loans/{erika_loans['paul'].id}/statement.pdf")

    text = pdf_text(response.content)
    assert response.status_code == 200
    assert "Paul Gast" in text and "Kontakt 0151 000000" in text
    assert "Trommel" in text and "Tuba" not in text
    assert "Paul" not in response.headers["content-disposition"]


def test_anchor_of_a_member_prints_the_member(
    client: TestClient,
    settings: Settings,
    group: Group,
    board: User,
    erika_user: User,
    erika_loans: dict[str, Loan],
) -> None:
    """A loan of a current member gives the same sheet as the member's own address."""
    log_in(client, board, settings)

    by_anchor = pdf_text(client.get(f"{WEB}/loans/{erika_loans['tuba'].id}/statement.pdf").content)

    assert by_anchor == pdf_text(client.get(member_url(group, erika_user)).content)


def test_returned_loans_are_not_on_the_sheet(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    board: User,
    erika_user: User,
    erika_loans: dict[str, Loan],
) -> None:
    """Only what is still out counts."""
    erika_loans["trumpet"].returned_on = today()
    db_session.commit()
    log_in(client, board, settings)

    text = pdf_text(client.get(member_url(group, erika_user)).content)

    assert "Trompete" not in text and "Gegenstände (2)" in text


def test_long_list_runs_over_pages_and_counts_what_is_left_out() -> None:
    """A section beyond ``MAX_LINES`` names the rest, every page has a numbered footer."""
    lines = tuple(
        StatementLine(f"Gegenstand {number}", "", today(), "gut", None) for number in range(60)
    )
    statement = Statement(
        group_name="Stadtkapelle Beispielstadt",
        logo=None,
        recipient="Erika Muster",
        contact="",
        created_on=today(),
        sections=(StatementSection("Gegenstand", "Gegenstände", lines, more=3),),
    )

    document = pymupdf.open("pdf", render_statement(statement))

    assert document.page_count > 1
    text = " ".join(page.get_text() for page in document)
    assert "… und 3 weitere" in text
    assert "Anzahl 63 Gegenstände" in re.sub(r"\s+", " ", text)
    assert f"Seite {document.page_count} von {document.page_count}" in text


def test_terms_cover_the_loans_beyond_max_lines(
    client: TestClient,
    settings: Settings,
    group: Group,
    board: User,
    erika_user: User,
    erika_loans: dict[str, Loan],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Loans the sheet only counts still bring the terms of their area."""
    monkeypatch.setattr(slip_module, "MAX_LINES", 1)
    log_in(client, board, settings)

    response = client.get(member_url(group, erika_user))

    assert response.status_code == 200
    text = pdf_text(response.content)
    assert "Gegenstände (3)" in text
    # Only the tuba is listed, the uniform jacket and the trumpet are counted
    assert "Tuba" in text and "Jacke" not in text and "Trompete" not in text
    assert "… und 2 weitere" in text
    for terms in (NOTEN_TERMS, INSTRUMENT_TERMS, CLOTHING_TERMS):
        assert text.count(terms) == 1, terms


def test_join_words_lists_in_german() -> None:
    """One, two and three words."""
    assert join_words([]) == ""
    assert join_words(["Noten"]) == "Noten"
    assert join_words(["A", "B"]) == "A und B"
    assert join_words(["A", "B", "C"]) == "A, B und C"


# --- rights -----------------------------------------------------------------------------------


def test_nothing_open_answers_409(
    client: TestClient, settings: Settings, idp: FakeIdp, group: Group, board: User
) -> None:
    """A member without open loans has no sheet, web and API."""
    log_in(client, board, settings)
    own = membership_of_group(group, board)

    assert client.get(f"{WEB}/members/{own.id}/statement.pdf").status_code == 409
    answer = client.get(f"{API}/members/{own.id}/statement", headers=auth(idp, board))
    assert answer.status_code == 409


def test_outsider_and_foreign_ids_get_404(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    board: User,
    erika_user: User,
    erika_loans: dict[str, Loan],
) -> None:
    """Non-members learn nothing; ids of another group are not found in this one."""
    outsider = make_user(db_session, "Otto Außen")
    other = make_group(db_session, "fremd")
    stranger = add_member(db_session, other, make_user(db_session, "Fremde"), Role.MEMBER)
    foreign = lend(db_session, other, SCORES, make_score_set(db_session, other, "Fremd").id)
    erika = membership_of_group(group, erika_user)

    log_in(client, outsider, settings)
    assert client.get(member_url(group, erika_user)).status_code == 404
    assert client.get(f"{WEB}/loans/{erika_loans['paul'].id}/statement.pdf").status_code == 404
    assert client.get(MINE).status_code == 404
    headers = auth(idp, board)
    assert client.get(f"{API}/members/{stranger.id}/statement", headers=headers).status_code == 404
    assert client.get(f"{API}/loans/{foreign.id}/statement", headers=headers).status_code == 404
    assert client.get(f"{API}/members/{erika.id}/statement", headers=headers).status_code == 200


def test_member_who_may_lend_nothing_gets_403(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    group: Group,
    erika_user: User,
    erika_loans: dict[str, Loan],
) -> None:
    """Erika may see her own things, but not print the sheet of a person: the same as the pages.

    An anchor of a kind whose module she may not read answers 404, like the page of the person.
    """
    log_in(client, erika_user, settings)
    erika = membership_of_group(group, erika_user)
    headers = auth(idp, erika_user)
    scores = erika_loans["scores"].id
    item = erika_loans["paul"].id

    assert client.get(member_url(group, erika_user)).status_code == 403
    assert client.get(f"{WEB}/loans/{scores}/statement.pdf").status_code == 403
    assert client.get(f"{API}/members/{erika.id}/statement", headers=headers).status_code == 403
    assert client.get(f"{API}/loans/{scores}/statement", headers=headers).status_code == 403
    for path in (f"/loans/{scores}", f"/loans/{item}"):
        page = client.get(WEB + path).status_code
        assert client.get(f"{WEB}{path}/statement.pdf").status_code == page, path


def test_anchor_of_a_kind_without_permission_gets_403(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    erika_loans: dict[str, Loan],
) -> None:
    """The anchor is checked like any loan: a score loan needs the permission to lend scores."""
    keeper = member_with(db_session, group, ["noten.lesen", READ, WRITE, ISSUE], "Ines Inventar")
    log_in(client, keeper, settings)

    assert client.get(f"{WEB}/loans/{erika_loans['scores'].id}/statement.pdf").status_code == 403


def test_statement_is_rate_limited_with_the_slips(
    settings: Settings,
    db_session: Session,
    group: Group,
    board: User,
    erika_user: User,
    erika_loans: dict[str, Loan],
) -> None:
    """With ``slips=1/60`` a second sheet of the same user answers 429, also the member's own."""
    application = own_app(
        settings, db_session, FakeIdp(), rate_limits_enabled=True, rate_limits="slips=1/60"
    )
    url = member_url(group, erika_user)

    with TestClient(application) as limited:
        log_in(limited, board, settings)
        answers = [limited.get(url).status_code for _ in range(2)]
        log_in(limited, erika_user, settings)
        own = [limited.get(MINE).status_code for _ in range(2)]

    assert answers == [200, 429]
    assert own == [200, 429]


# --- API --------------------------------------------------------------------------------------


def test_api_returns_the_same_sheet_as_the_page(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    group: Group,
    board: User,
    erika_user: User,
    erika_loans: dict[str, Loan],
) -> None:
    """Member and anchor routes of the API answer with the PDF."""
    erika = membership_of_group(group, erika_user)
    headers = auth(idp, board)

    by_member = client.get(f"{API}/members/{erika.id}/statement", headers=headers)
    by_anchor = client.get(f"{API}/loans/{erika_loans['paul'].id}/statement", headers=headers)

    assert by_member.status_code == by_anchor.status_code == 200
    assert by_member.headers["content-type"] == "application/pdf"
    assert "Gegenstände (3)" in pdf_text(by_member.content)
    assert "Paul Gast" in pdf_text(by_anchor.content)


# --- Meine Ausrüstung -------------------------------------------------------------------------


def test_member_prints_only_their_own_loans(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    erika_user: User,
    erika_loans: dict[str, Loan],
) -> None:
    """Under "Meine Ausrüstung" Erika gets her items and scores, nothing of Paul or Max."""
    log_in(client, erika_user, settings)

    response = client.get(MINE)
    api = client.get(MINE_API, headers=auth(idp, erika_user))

    text = pdf_text(response.content)
    assert response.status_code == api.status_code == 200
    assert "Erika Muster" in text and "Anzahl 4 (1 Notensatz, 3 Gegenstände)" in text
    assert "Trommel" not in text and "Horn" not in text and "Paul" not in text
    assert pdf_text(api.content) == text


def test_member_without_score_reading_gets_no_score_part(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
) -> None:
    """Scores need ``noten.lesen`` on the own sheet, as for the profile before leaving (#424)."""
    lisa = member_with(db_session, group, [OWN], "Lisa Beispiel")
    lisa_membership = membership_of_group(group, lisa)
    lend(
        db_session,
        group,
        SCORES,
        make_score_set(db_session, group, "Abendlied").id,
        membership=lisa_membership,
        name="Lisa Beispiel",
    )
    log_in(client, lisa, settings)

    # Her only open loan is a score set she may not see by name
    assert client.get(MINE).status_code == 409
    lend(
        db_session,
        group,
        ITEM,
        make_inventory_item(db_session, group, "Klarinette").id,
        membership=lisa_membership,
        name="Lisa Beispiel",
    )
    text = pdf_text(client.get(MINE).content)
    assert "Klarinette" in text and "Abendlied" not in text and "Notensätze" not in text


def test_member_needs_own_permission_for_the_sheet(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
) -> None:
    """Without ``inventar.eigene`` "Meine Ausrüstung" and its sheet are closed (403)."""
    reader = member_with(db_session, group, ["noten.lesen"], "Rolf Leser")
    log_in(client, reader, settings)

    assert client.get(MINE).status_code == 403
    assert client.get(MINE_API, headers=auth(idp, reader)).status_code == 403


def test_member_without_open_loans_gets_409_and_no_button(
    client: TestClient, settings: Settings, idp: FakeIdp, erika_user: User
) -> None:
    """Nothing open: no button on the page and 409 for the sheet."""
    log_in(client, erika_user, settings)

    page = client.get("/g/beispiel/inventory/mine")

    assert page.status_code == 200
    assert "statement.pdf" not in page.text
    assert client.get(MINE).status_code == 409
    assert client.get(MINE_API, headers=auth(idp, erika_user)).status_code == 409


def test_my_equipment_offers_the_sheet_also_for_scores_alone(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    erika_user: User,
) -> None:
    """A member with only a score set out still gets the button."""
    lend(
        db_session,
        group,
        SCORES,
        make_score_set(db_session, group, "Abendlied").id,
        membership=membership_of_group(group, erika_user),
        name="Erika Muster",
    )
    log_in(client, erika_user, settings)

    page = client.get("/g/beispiel/inventory/mine")

    assert 'href="/g/beispiel/inventory/mine/statement.pdf"' in page.text
    assert "Gesamtschein drucken" in page.text


def test_person_page_offers_the_sheet_only_with_open_loans(
    client: TestClient,
    settings: Settings,
    group: Group,
    board: User,
    erika_user: User,
    erika_loans: dict[str, Loan],
) -> None:
    """The page of a person links the sheet while something is open, by membership or anchor."""
    log_in(client, board, settings)
    erika = membership_of_group(group, erika_user)
    own = membership_of_group(group, board)

    with_loans = client.get(f"{WEB}/members/{erika.id}").text
    by_anchor = client.get(f"{WEB}/loans/{erika_loans['paul'].id}").text
    empty = client.get(f"{WEB}/members/{own.id}").text

    assert f'href="{WEB}/members/{erika.id}/statement.pdf"' in with_loans
    assert f'href="{WEB}/loans/{erika_loans["paul"].id}/statement.pdf"' in by_anchor
    assert "statement.pdf" not in empty


def test_own_loan_kinds_follow_own_permission_and_module_switch(
    db_session: Session, group: Group, erika_user: User, board: User
) -> None:
    """Items with ``inventar.eigene`` without reading the inventory, scores with ``noten.lesen``."""
    erika = load_group_context(group.slug, erika_user, db_session)
    keys = [kind.key for kind in own_loan_kinds(erika)]

    assert keys == [SCORES, ITEM]
    assert loan_kinds(erika) == []
    group.enabled_modules = [key for key in group.enabled_modules if key != "inventar"]
    db_session.commit()
    assert [kind.key for kind in own_loan_kinds(erika)] == [SCORES]
    # A switched-off module drops its kind even with the own permission
    group.enabled_modules = [key for key in group.enabled_modules if key != "noten"]
    db_session.commit()
    assert own_loan_kinds(erika) == []
