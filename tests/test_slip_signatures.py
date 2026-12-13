# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the lines to sign on the loan slip (#420): setting, page, API, slip, export, import.

A group switches on a confirmation of receipt with lines for place and date, recipient and issuer
(``Group.slip_signatures``) and, on top, a line for a parent or guardian
(``Group.slip_guardian_line``). Only who runs the group changes the switches, every member reads
them. Groups, people and texts are invented (Beispielstadt, Musterhausen).
"""

from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, use_fake_idp
from tests.factories import add_member, make_group, make_score_set, make_user
from tests.helpers import log_in
from tests.test_account_inventory import import_groups
from tests.test_accounts import exported_archive, second_account
from tests.test_loan_slip import flat, make_slip, pdf_text, put_loan
from tests.test_loan_terms import context, header, member_with
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.account_import import import_archive
from tutti.loans.slip import Slip, SlipLine, SlipTerms
from tutti.loans.slip_render import (
    FOOTER_SPACE,
    GUARDIAN_LABEL,
    ISSUER_LABEL,
    MARGIN,
    PAGE_HEIGHT,
    PLACE_LABEL,
    RECIPIENT_LABEL,
    SIGNATURE_HEADING,
    Writer,
    _draw_signatures,
    _sign_column_width,
    render_slip,
)
from tutti.loans.terms import set_terms
from tutti.models import AccountState, Group, GroupRole, Role, RolePermission, User
from tutti.modules import group_admin_nav
from tutti.permissions import GROUP_ADMIN

SCORE_KIND = "noten.score_set"
WEB = "/g/beispiel"
API = "/api/v1/g/beispiel/slip-settings"
PAGE = f"{WEB}/admin/loan-terms"
FORM = f"{PAGE}/signatures"
LABELS = (PLACE_LABEL, RECIPIENT_LABEL, ISSUER_LABEL)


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
def board(db_session: Session, group: Group) -> User:
    """A member of the board, who runs the group.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    return member_with(db_session, group, "Vera Vorstand", ("board",))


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


def switches(db: Session, group: Group) -> tuple[bool, bool]:
    """Reads both switches of a group fresh from the database.

    :param db: Database session of the test.
    :param group: The group.
    :return: ``slip_signatures`` and ``slip_guardian_line``.
    """
    db.expire_all()
    return group.slip_signatures, group.slip_guardian_line


def administrator(db: Session, group: Group) -> User:
    """Adds a member whose only role runs the group, without any right in a module.

    :param db: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    role = GroupRole(group_id=group.id, name="Nur Verwaltung")
    role.permissions = [RolePermission(permission=GROUP_ADMIN)]
    db.add(role)
    user = make_user(db, "Gerd Geschäftsführer")
    membership = add_member(db, group, user, Role.MEMBER)
    membership.roles = [role]
    db.commit()
    return user


def signed(slip: Slip, *, guardian: bool = False) -> Slip:
    """Switches the lines to sign on for a slip built without database.

    :param slip: The slip.
    :param guardian: Whether the guardian line is on too.
    :return: The changed slip, objects named "Gegenstände".
    """
    return replace(slip, signatures=True, guardian_line=guardian, objects="Gegenstände")


def sign_rules(document: pymupdf.Document) -> int:
    """Counts the lines to sign: rules exactly as wide as one column of the block.

    :param document: A drawn slip.
    :return: Number of such rules on all pages.
    """
    width = _sign_column_width()
    count = 0
    for page in document:
        for drawing in page.get_drawings():
            for item in drawing["items"]:
                if item[0] == "l" and abs(abs(item[2].x - item[1].x) - width) < 0.5:
                    count += 1
    return count


def one_line() -> tuple[SlipLine, ...]:
    """Returns a slip with one line, due 30 days ahead, computed at call time."""
    return (SlipLine("IN-0012 Klarinette", "gut", today() + timedelta(days=30)),)


# --- slip without database


def test_slip_without_the_setting_has_no_lines_to_sign() -> None:
    """Off by default: no heading, no labels, no rules; a stored guardian line alone adds none."""
    for slip in (make_slip(one_line()), replace(make_slip(one_line()), guardian_line=True)):
        document = pymupdf.open("pdf", render_slip(slip))
        text = pdf_text(render_slip(slip))

        assert SIGNATURE_HEADING not in text
        assert "Unterschrift" not in text
        assert "Ort, Datum" not in text
        assert sign_rules(document) == 0


def test_setting_prints_the_confirmation_and_three_lines() -> None:
    """Sentence, then place and date, recipient and issuer, each under its own rule."""
    slip = signed(make_slip(one_line()))

    document = pymupdf.open("pdf", render_slip(slip))
    text = flat(pdf_text(render_slip(slip)))

    assert (
        "Mit meiner Unterschrift bestätige ich, die oben aufgeführten Gegenstände erhalten zu "
        "haben." in text
    )
    for label in LABELS:
        assert text.count(label) == 1, label
    assert GUARDIAN_LABEL not in text
    assert sign_rules(document) == 3
    # After the list, before the return block
    assert text.index("Klarinette") < text.index(SIGNATURE_HEADING) < text.index("Rückgabe Bitte")


def test_guardian_line_adds_a_fourth_line() -> None:
    """With the guardian line the slip has four lines to sign, the label in full."""
    slip = signed(make_slip(one_line()), guardian=True)

    document = pymupdf.open("pdf", render_slip(slip))
    text = flat(pdf_text(render_slip(slip)))

    assert "Unterschrift Erziehungsberechtigte/r (bei Minderjährigen)" in text
    assert "…" not in text
    assert sign_rules(document) == 4


def test_confirmation_names_the_terms_only_when_the_slip_prints_some() -> None:
    """With terms the sentence names them, without it does not; it uses the word of the kind."""
    plain = replace(signed(make_slip(one_line())), objects="Notensätze")
    with_terms = replace(plain, terms=(SlipTerms("Noten", "Sauber halten."),))

    assert plain.confirmation == (
        "Mit meiner Unterschrift bestätige ich, die oben aufgeführten Notensätze erhalten zu haben."
    )
    assert with_terms.confirmation == (
        "Mit meiner Unterschrift bestätige ich, die oben aufgeführten Notensätze erhalten und die "
        "Leihbedingungen zur Kenntnis genommen zu haben."
    )
    assert "zur Kenntnis genommen" in flat(pdf_text(render_slip(with_terms)))
    assert "Leihbedingungen" not in flat(pdf_text(render_slip(plain)))


def block_pages(document: pymupdf.Document) -> set[int]:
    """Finds the pages that hold any part of the block to sign.

    :param document: A drawn PDF.
    :return: Page numbers from 0 with the heading, the sentence or a label.
    """
    parts = (SIGNATURE_HEADING, "Mit meiner Unterschrift", *LABELS, "Erziehungsberechtigte")
    return {
        number
        for number, page in enumerate(document)
        if any(part in page.get_text() for part in parts)
    }


def test_block_to_sign_is_never_split_over_two_pages() -> None:
    """Started at every height near the page end, the whole block stays on one page."""
    slip = signed(make_slip(one_line()), guardian=True)
    bottom = PAGE_HEIGHT - MARGIN - FOOTER_SPACE
    pages = set()

    for offset in range(0, 260, 4):
        document = pymupdf.open()
        writer = Writer(document)
        writer.y = bottom - offset
        _draw_signatures(writer, slip)
        pages.add(document.page_count)

        found = block_pages(document)
        assert len(found) == 1, f"block split at offset {offset}"
        assert sign_rules(document) == 4
        assert writer.y <= bottom + 1

    # The sweep did move the block to a new page at some heights and kept it at others
    assert pages == {1, 2}


def test_long_list_and_terms_never_split_the_block_on_the_whole_slip() -> None:
    """Lists of 1 to 45 objects with terms push the block down the pages, never apart."""
    terms = (SlipTerms("Instrumente", "# Pflege\n" + "Nach dem Spielen trocknen. " * 30),)
    moved = False
    for count in range(1, 46, 2):
        lines = tuple(SlipLine(f"IN-{n:04} Tenorhorn", "gut", None) for n in range(count))
        slip = replace(signed(make_slip(lines), guardian=True), terms=terms)

        document = pymupdf.open("pdf", render_slip(slip))

        found = block_pages(document)
        assert len(found) == 1, f"block split with {count} lines"
        assert sign_rules(document) == 4
        moved = moved or min(found) > 0
    assert moved


# --- slip from the database


def test_slip_of_a_group_follows_its_setting(
    client: TestClient, settings: Settings, db_session: Session, group: Group, board: User
) -> None:
    """Off: no lines. On: lines with "Notensätze" for scores. Guardian line only with both."""
    log_in(client, board, settings)
    score_set = make_score_set(db_session, group, "Böhmischer Traum")
    loan = put_loan(db_session, group, score_set.id, kind=SCORE_KIND)
    url = f"{WEB}/loans/{loan.id}/slip.pdf"

    def drawn() -> str:
        response = client.get(url)
        assert response.status_code == 200
        return flat(pdf_text(response.content))

    group.slip_guardian_line = True
    db_session.commit()
    off = drawn()
    group.slip_signatures = True
    db_session.commit()
    both = drawn()
    group.slip_guardian_line = False
    db_session.commit()
    three = drawn()

    assert "Unterschrift" not in off
    assert "die oben aufgeführten Notensätze erhalten zu haben." in both
    assert GUARDIAN_LABEL in both
    for label in LABELS:
        assert label in three
    assert GUARDIAN_LABEL not in three


def test_slip_with_terms_names_them_in_the_confirmation(
    client: TestClient, settings: Settings, db_session: Session, group: Group, board: User
) -> None:
    """Terms of the scores on the slip: the sentence mentions that they were taken note of."""
    set_terms(db_session, context(db_session, group, board), "noten", "Noten sauber halten.")
    group.slip_signatures = True
    db_session.commit()
    log_in(client, board, settings)
    score_set = make_score_set(db_session, group, "Böhmischer Traum")
    loan = put_loan(db_session, group, score_set.id, kind=SCORE_KIND)

    response = client.get(f"{WEB}/loans/{loan.id}/slip.pdf")

    assert response.status_code == 200
    text = flat(pdf_text(response.content))
    assert "Notensätze erhalten und die Leihbedingungen zur Kenntnis genommen zu haben." in text


# --- page


def test_board_switches_the_lines_on_and_off(
    client: TestClient, settings: Settings, db_session: Session, group: Group, board: User
) -> None:
    """The board sees the form, saves with a redirect to the section, an unticked box is off."""
    log_in(client, board, settings)

    page = client.get(PAGE)
    on = client.post(FORM, data={"signatures": "1", "guardian_line": "1"}, follow_redirects=False)
    stored_on = switches(db_session, group)
    after = client.get(PAGE)
    off = client.post(FORM, data={}, follow_redirects=False)

    assert page.status_code == 200
    assert "Unterschriften auf dem Schein" in page.text
    assert 'name="signatures"' in page.text
    assert on.status_code == 303
    assert on.headers["location"] == f"{PAGE}#signatures"
    assert stored_on == (True, True)
    assert 'id="slip-signatures" value="1" checked' in after.text
    assert "auch für Erziehungsberechtigte" in after.text
    assert off.status_code == 303
    assert switches(db_session, group) == (False, False)


def test_inventory_keeper_may_change_the_setting_with_the_right_of_a_scope(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The Inventarwart writes in a lending module, so the switches are a form for him (#666)."""
    group.slip_signatures = True
    db_session.commit()
    keeper = member_with(db_session, group, "Ina Inventar", ("inventar",))
    log_in(client, keeper, settings)

    page = client.get(PAGE)
    saved = client.post(FORM, data={}, follow_redirects=False)

    assert page.status_code == 200
    assert 'name="signatures"' in page.text
    assert saved.status_code == 303
    assert switches(db_session, group) == (False, False)


def test_administrator_without_module_rights_reaches_page_and_menu(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Who runs the group without any scope sees the page and the entry and saves the switches."""
    user = administrator(db_session, group)
    log_in(client, user, settings)

    page = client.get(PAGE)
    saved = client.post(FORM, data={"signatures": "1"}, follow_redirects=False)
    labels = [link.label for link in group_admin_nav(context(db_session, group, user), PAGE)]

    assert page.status_code == 200
    # Every scope is read only, the switches are a form
    assert 'name="text"' not in page.text
    assert 'name="signatures"' in page.text
    assert "Leihbedingungen" in labels
    assert saved.status_code == 303
    assert switches(db_session, group) == (True, False)


def test_form_answers_403_to_members_and_404_to_outsiders(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A member without rights gets 403 on page and form, a non-member 404."""
    member = member_with(db_session, group, "Max Mitglied", ())
    outsider = make_user(db_session, "Nina Fremd")

    log_in(client, member, settings)
    as_member = (client.get(PAGE).status_code, client.post(FORM, data={}).status_code)
    log_in(client, outsider, settings)
    as_outsider = (client.get(PAGE).status_code, client.post(FORM, data={}).status_code)

    assert as_member == (403, 403)
    assert as_outsider == (404, 404)
    assert switches(db_session, group) == (False, False)


def test_read_only_account_refuses_the_form(
    client: TestClient, settings: Settings, db_session: Session, group: Group, board: User
) -> None:
    """Reading goes on in a read-only account, saving the switches answers 403."""
    group.account.state = AccountState.READ_ONLY
    db_session.commit()
    log_in(client, board, settings)

    assert client.get(PAGE).status_code == 200
    assert client.post(FORM, data={"signatures": "1"}).status_code == 403
    assert switches(db_session, group) == (False, False)


# --- API


def test_api_reads_for_members_and_writes_for_who_runs_the_group(
    client: TestClient, db_session: Session, group: Group, board: User, idp: FakeIdp
) -> None:
    """A member reads (not editable) and gets 403 on PUT, the board sets both switches."""
    member = member_with(db_session, group, "Max Mitglied", ())

    read = client.get(API, headers=header(idp, member))
    refused = client.put(
        API, json={"signatures": True, "guardian_line": True}, headers=header(idp, member)
    )
    saved = client.put(
        API, json={"signatures": False, "guardian_line": True}, headers=header(idp, board)
    )

    assert read.status_code == 200
    assert read.json() == {
        "signatures": False,
        "guardian_line": False,
        "guardian_line_printed": False,
        "editable": False,
    }
    assert refused.status_code == 403
    assert saved.status_code == 200
    # The guardian line is kept as sent, but not printed without the other lines
    assert saved.json() == {
        "signatures": False,
        "guardian_line": True,
        "guardian_line_printed": False,
        "editable": True,
    }
    assert switches(db_session, group) == (False, True)
    again = client.put(
        API, json={"signatures": True, "guardian_line": True}, headers=header(idp, board)
    )
    assert again.json()["guardian_line_printed"] is True


def test_api_answers_404_to_outsiders_422_to_half_bodies_and_403_when_read_only(
    client: TestClient, db_session: Session, group: Group, board: User, idp: FakeIdp
) -> None:
    """Non-member 404 for reading and writing, a missing switch 422, a read-only account 403.

    Membership and permission come before the body: an outsider with a half body still
    gets 404 and a plain member 403, so the answer never tells them what the body lacks.
    """
    outsider = make_user(db_session, "Nina Fremd")
    member = member_with(db_session, group, "Max Mitglied", ())
    body = {"signatures": True, "guardian_line": False}
    half = {"signatures": True}

    assert client.get(API, headers=header(idp, outsider)).status_code == 404
    assert client.put(API, json=body, headers=header(idp, outsider)).status_code == 404
    assert client.put(API, json=half, headers=header(idp, outsider)).status_code == 404
    assert client.put(API, json=half, headers=header(idp, member)).status_code == 403
    assert client.put(API, json=half, headers=header(idp, board)).status_code == 422
    group.account.state = AccountState.READ_ONLY
    db_session.commit()
    assert client.get(API, headers=header(idp, board)).status_code == 200
    assert client.put(API, json=body, headers=header(idp, board)).status_code == 403
    assert switches(db_session, group) == (False, False)


# --- export and import


def test_switches_travel_with_the_account_export(
    db_session: Session, settings: Settings, group: Group, board: User
) -> None:
    """Both switches arrive in the imported group."""
    group.slip_signatures = True
    group.slip_guardian_line = True
    group.account = second_account(db_session, board)
    db_session.commit()
    archive = exported_archive(db_session, settings, group.account)

    new_account, _notes = import_archive(db_session, settings, archive, [make_user(db_session)])

    new_group = db_session.scalars(select(Group).where(Group.account_id == new_account.id)).one()
    assert (new_group.slip_signatures, new_group.slip_guardian_line) == (True, True)


@pytest.mark.parametrize(
    ("slip", "expected"),
    [
        (None, (False, False)),
        ({"signatures": True}, (True, False)),
        ({"signatures": "ja", "guardian_line": True}, (False, True)),
        ({"signatures": 1, "guardian_line": "true"}, (False, False)),
        (["signatures"], (False, False)),
    ],
    ids=["missing", "only-signatures", "text-is-no-true", "no-booleans", "no-object"],
)
def test_import_takes_only_true_switches(
    db_session: Session,
    settings: Settings,
    tmp_path: Path,
    slip: object,
    expected: tuple[bool, bool],
) -> None:
    """Exports before #420 and broken values leave the lines off, only JSON true switches on."""
    entry: dict[str, object] = {"slug": "neu", "name": "Neu"}
    if slip is not None:
        entry["slip"] = slip

    account, notes = import_groups(db_session, settings, tmp_path, [entry])

    imported = db_session.scalars(select(Group).where(Group.account_id == account.id)).one()
    assert (imported.slip_signatures, imported.slip_guardian_line) == expected
    assert notes == []
