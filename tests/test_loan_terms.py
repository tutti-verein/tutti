# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the loan terms of a group (#419): service, page, API, slip, export and import.

``loans/terms.py`` keeps one text per scope (scores, each area of the inventory), the page
``/g/{slug}/admin/loan-terms`` and the API change it with the permission of the scope, and the slip
prints the texts of the scopes of its objects below the list. Groups, people and texts are
invented (Beispielstadt, Musterhausen).
"""

import uuid
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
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
from tests.test_account_inventory import import_groups
from tests.test_accounts import exported_archive, second_account
from tests.test_loan_slip import flat, make_slip, pdf_text, put_loan
from tutti.access import GroupContext, load_group_context
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.account_import import import_archive
from tutti.loans.slip import SlipLine, SlipTerms
from tutti.loans.slip_render import (
    FOOTER_SPACE,
    MARGIN,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    Writer,
    _draw_terms,
    render_slip,
    terms_lines,
    wrap_all,
)
from tutti.loans.terms import (
    MAX_LENGTH,
    TermsBlock,
    TermsError,
    available_scopes,
    clean_text,
    set_terms,
    slip_terms,
    terms_blocks,
    terms_for,
)
from tutti.models import AccountState, Group, Loan, LoanTerms, Role, ShareLevel, User
from tutti.modules import LOAN_TERMS_ENTRY, group_admin_nav
from tutti.modules.inventar.loans import LOAN_KIND as ITEM_LOAN_KIND
from tutti.modules.inventar.sharing import set_grant
from tutti.modules.noten.loans import LOAN_KIND as SCORE_LOAN_KIND

ITEM_KIND = "inventar.item"
SCORE_KIND = "noten.score_set"
WEB = "/g/beispiel"
API = "/api/v1/g/beispiel"
PAGE = f"{WEB}/admin/loan-terms"
INSTRUMENT_TEXT = "# Pflege\nNach dem Spielen trocknen.\n\nRückgabe gereinigt im Koffer."
CLOTHING_TEXT = "Uniform nur bei Auftritten tragen."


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


def member_with(db: Session, group: Group, name: str, roles: tuple[str, ...]) -> User:
    """Adds a member with the level "Mitglied" and the given further standard roles.

    :param db: Database session of the test.
    :param group: The group.
    :param name: Display name.
    :param roles: Further standard roles, e.g. ``("inventar",)``.
    :return: The user.
    """
    user = make_user(db, name)
    add_member(db, group, user, Role.MEMBER, extra_roles=roles)
    return user


def context(db: Session, group: Group, user: User) -> GroupContext:
    """Loads the group context of a user as a route would.

    :param db: Database session of the test.
    :param group: The group.
    :param user: The user.
    :return: The context.
    """
    return load_group_context(group.slug, user, db)


@pytest.fixture
def board(db_session: Session, group: Group) -> User:
    """A member of the board, who holds every permission.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    return member_with(db_session, group, "Vera Vorstand", ("board",))


@pytest.fixture
def keeper(db_session: Session, group: Group) -> User:
    """An Inventarwart: writes in the inventory, not in the scores.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    return member_with(db_session, group, "Ina Inventar", ("inventar",))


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


def header(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the bearer header of a user.

    :param idp: The fake IdP.
    :param user: The user.
    :return: The header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


def stored(db: Session, group: Group) -> dict[str, str]:
    """Reads the stored terms of a group fresh from the database.

    :param db: Database session of the test.
    :param group: The group.
    :return: Text by scope.
    """
    db.expire_all()
    return terms_for(db, group)


# --- service


def test_set_terms_stores_the_cleaned_text_with_who_changed_it(
    db_session: Session, group: Group, board: User
) -> None:
    """White space around and at line ends goes, line breaks become ``\\n``, the name is kept."""
    ctx = context(db_session, group, board)

    set_terms(
        db_session, ctx, "inventar.instrument", "  # Pflege  \r\nTrocknen.\r\n\r\n\r\n\r\nEnde "
    )

    row = db_session.scalars(select(LoanTerms)).one()
    assert row.text == "# Pflege\nTrocknen.\n\nEnde"
    assert (row.updated_by_id, row.updated_by_name) == (board.id, "Vera Vorstand")
    assert row.updated_at is not None


def test_saving_again_replaces_the_text_and_empty_text_deletes_it(
    db_session: Session, group: Group, board: User
) -> None:
    """One row per scope: a second save replaces it, white space alone removes it."""
    ctx = context(db_session, group, board)
    set_terms(db_session, ctx, "noten", "Erster Text")
    set_terms(db_session, ctx, "noten", "Zweiter Text")

    assert stored(db_session, group) == {"noten": "Zweiter Text"}

    assert set_terms(db_session, ctx, "noten", " \n\t ") == ""
    assert db_session.scalar(select(func.count()).select_from(LoanTerms)) == 0


def test_unknown_scope_and_scope_of_a_switched_off_module_are_unknown(
    db_session: Session, group: Group, board: User
) -> None:
    """Only scopes of modules the group has on can be changed."""
    ctx = context(db_session, group, board)
    with pytest.raises(LookupError):
        set_terms(db_session, ctx, "inventar.raumschiff", "Text")

    group.enabled_modules = [key for key in group.enabled_modules if key != "inventar"]
    db_session.commit()
    with pytest.raises(LookupError):
        set_terms(db_session, context(db_session, group, board), "inventar.clothing", "Text")
    assert [scope.key for scope in available_scopes(group)] == ["noten"]


def test_scope_needs_the_permission_of_its_module(
    db_session: Session, group: Group, keeper: User
) -> None:
    """The Inventarwart changes the areas of the inventory, not the scores."""
    ctx = context(db_session, group, keeper)

    set_terms(db_session, ctx, "inventar.clothing", CLOTHING_TEXT)
    with pytest.raises(PermissionError):
        set_terms(db_session, ctx, "noten", "Text")

    assert stored(db_session, group) == {"inventar.clothing": CLOTHING_TEXT}


def test_text_is_limited_after_trimming() -> None:
    """Exactly ``MAX_LENGTH`` characters pass, one more is refused; white space around is free."""
    assert len(clean_text("  " + "a" * MAX_LENGTH + "\n\n")) == MAX_LENGTH
    with pytest.raises(TermsError, match="Höchstens 20.000 Zeichen"):
        clean_text("a" * (MAX_LENGTH + 1))


def test_slip_terms_name_each_scope_of_the_objects_once_in_scope_order(
    db_session: Session, group: Group, board: User
) -> None:
    """Two instruments and a jacket give instrument and clothing texts once each, in area order."""
    ctx = context(db_session, group, board)
    set_terms(db_session, ctx, "inventar.clothing", CLOTHING_TEXT)
    set_terms(db_session, ctx, "inventar.instrument", INSTRUMENT_TEXT)
    set_terms(db_session, ctx, "inventar.technology", "Technik nur trocken lagern.")
    db_session.commit()
    jacket = make_inventory_item(db_session, group, "Uniformjacke", area="clothing")
    horn = make_inventory_item(db_session, group, "Tenorhorn")
    tuba = make_inventory_item(db_session, group, "Tuba")
    stand = make_inventory_item(db_session, group, "Notenständer", area="other")

    found = slip_terms(db_session, group, ITEM_LOAN_KIND, [jacket.id, horn.id, tuba.id, stand.id])

    assert found == [("Instrumente", clean_text(INSTRUMENT_TEXT)), ("Bekleidung", CLOTHING_TEXT)]


def test_slip_terms_of_scores_and_of_other_groups(
    db_session: Session, group: Group, board: User
) -> None:
    """Scores have one scope; the terms are those of the lending group, never of another."""
    set_terms(db_session, context(db_session, group, board), "noten", "Noten bitte sauber halten.")
    db_session.commit()
    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    score_set = make_score_set(db_session, group, "Böhmischer Traum")

    assert slip_terms(db_session, group, SCORE_LOAN_KIND, [score_set.id]) == [
        ("Noten", "Noten bitte sauber halten.")
    ]
    assert slip_terms(db_session, other, SCORE_LOAN_KIND, [score_set.id]) == []
    assert slip_terms(db_session, group, SCORE_LOAN_KIND, []) == []


# --- page


def test_board_sees_every_scope_and_saves_one(
    client: TestClient, settings: Settings, db_session: Session, group: Group, board: User
) -> None:
    """The board sees scores and every area, the notice on the text, and saves with a redirect."""
    log_in(client, board, settings)

    page = client.get(PAGE)
    saved = client.post(
        PAGE, data={"scope": "inventar.clothing", "text": CLOTHING_TEXT}, follow_redirects=False
    )

    assert page.status_code == 200
    for expected in ("Noten", "Instrumente", "Bekleidung", "Technik", "keinen Mustertext"):
        assert expected in page.text
    assert "readonly" not in page.text
    assert saved.status_code == 303
    assert saved.headers["location"] == f"{PAGE}#terms-inventar-clothing"
    assert stored(db_session, group) == {"inventar.clothing": CLOTHING_TEXT}
    again = client.get(PAGE)
    assert "Zuletzt geändert von Vera Vorstand am" in again.text
    assert CLOTHING_TEXT in again.text
    # The areas are named in the language of the page, like everything around them (#1103)
    english = client.get(PAGE, headers={"Accept-Language": "en"}).text
    assert ">Clothing</label>" in english and "Bekleidung" not in english


def test_inventory_keeper_changes_the_areas_and_reads_the_scores(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """The scores are plain text for the Inventarwart, saving them is 403; the areas are his."""
    set_terms(db_session, context(db_session, group, keeper), "inventar.instrument", "Zeile 1")
    db_session.commit()
    log_in(client, keeper, settings)

    page = client.get(PAGE)
    scores = client.post(PAGE, data={"scope": "noten", "text": "Text"})
    clothing = client.post(
        PAGE, data={"scope": "inventar.clothing", "text": CLOTHING_TEXT}, follow_redirects=False
    )

    assert page.status_code == 200
    assert "readonly" not in page.text
    # Six areas are forms, the scores without text are a note, not a field
    assert page.text.count('name="text"') == 6
    assert page.text.count("Keine Bedingungen hinterlegt.") == 1
    assert "Nur lesbar" in page.text
    assert scores.status_code == 403
    assert clothing.status_code == 303
    assert stored(db_session, group) == {
        "inventar.instrument": "Zeile 1",
        "inventar.clothing": CLOTHING_TEXT,
    }


def test_notenwart_reads_the_texts_of_the_areas_with_their_line_breaks(
    client: TestClient, settings: Settings, db_session: Session, group: Group, board: User
) -> None:
    """A text the user may not change is shown with headings and line breaks, not as a field."""
    set_terms(
        db_session, context(db_session, group, board), "inventar.clothing", "# Ordnung\nErst\nDann"
    )
    db_session.commit()
    editor = make_user(db_session, "Nora Noten")
    add_member(db_session, group, editor, Role.EDITOR, extra_roles=())
    log_in(client, editor, settings)

    page = client.get(PAGE)

    assert page.status_code == 200
    assert (
        '<div class="nw-terms-text nw-terms-blocks text-body-secondary">'
        '<p class="nw-terms-heading">Ordnung</p><p>Erst<br>Dann</p></div>'
    ) in page.text
    assert page.text.count('name="text"') == 1
    assert page.text.count("Keine Bedingungen hinterlegt.") == 5


def test_page_answers_403_to_members_and_404_to_outsiders(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A member without any write permission gets 403, a non-member 404, for page and form."""
    member = member_with(db_session, group, "Max Mitglied", ())
    outsider = make_user(db_session, "Nina Fremd")

    log_in(client, member, settings)
    as_member = (client.get(PAGE).status_code, client.post(PAGE, data={"scope": "noten"}))
    log_in(client, outsider, settings)
    as_outsider = (client.get(PAGE).status_code, client.post(PAGE, data={"scope": "noten"}))

    assert (as_member[0], as_member[1].status_code) == (403, 403)
    assert (as_outsider[0], as_outsider[1].status_code) == (404, 404)


def test_member_without_permission_gets_403_on_page_form_and_api(
    client: TestClient, settings: Settings, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """The sweep cannot see the permission per scope, so 403 is checked here for every route."""
    member = member_with(db_session, group, "Max Mitglied", ())
    log_in(client, member, settings)

    page = client.get(PAGE)
    form = client.post(PAGE, data={"scope": "inventar.clothing", "text": CLOTHING_TEXT})
    api = client.put(
        f"{API}/loan-terms/inventar.clothing",
        json={"text": "a" * (MAX_LENGTH + 1)},
        headers=header(idp, member),
    )

    # The permission comes before the length: a too long text is still 403, not 422
    assert (page.status_code, form.status_code, api.status_code) == (403, 403, 403)
    assert stored(db_session, group) == {}


def test_app_admin_without_membership_reaches_page_and_api(
    client: TestClient, settings: Settings, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """The app admin holds every permission in every group, also without membership."""
    admin = make_user(db_session, "Ada Admin", is_admin=True)
    admin_header = bearer(
        idp.token(sub=admin.oidc_subject, email=admin.email, groups=["tutti-admins"])
    )
    log_in(client, admin, settings)

    page = client.get(PAGE)
    saved = client.put(
        f"{API}/loan-terms/inventar.clothing", json={"text": CLOTHING_TEXT}, headers=admin_header
    )

    assert page.status_code == 200
    assert "readonly" not in page.text
    assert saved.status_code == 200
    assert saved.json()["editable"] is True
    assert stored(db_session, group) == {"inventar.clothing": CLOTHING_TEXT}


def test_unknown_scope_answers_404_and_group_without_terms_has_no_page(
    client: TestClient, settings: Settings, db_session: Session, group: Group, board: User
) -> None:
    """A scope no module has is 404; with every module off the page does not exist."""
    log_in(client, board, settings)

    unknown = client.post(PAGE, data={"scope": "inventar.raumschiff", "text": "Text"})
    group.enabled_modules = []
    db_session.commit()

    assert unknown.status_code == 404
    assert client.get(PAGE).status_code == 404


def test_too_long_text_comes_back_at_the_field(
    client: TestClient, settings: Settings, db_session: Session, group: Group, board: User
) -> None:
    """Over the limit the page answers 422 with the message and the text as entered."""
    log_in(client, board, settings)
    text = "Lang " * (MAX_LENGTH // 4)

    response = client.post(PAGE, data={"scope": "noten", "text": text})

    assert response.status_code == 422
    assert "Höchstens 20.000 Zeichen" in response.text
    assert "is-invalid" in response.text
    assert text.strip() in response.text
    assert stored(db_session, group) == {}


def test_read_only_account_shows_the_page_but_refuses_saving(
    client: TestClient, settings: Settings, db_session: Session, group: Group, board: User
) -> None:
    """Reading goes on in a read-only account, saving answers 403 (web and API)."""
    group.account.state = AccountState.READ_ONLY
    db_session.commit()
    log_in(client, board, settings)

    assert client.get(PAGE).status_code == 200
    assert client.post(PAGE, data={"scope": "noten", "text": "Text"}).status_code == 403
    assert stored(db_session, group) == {}


def test_administration_lists_the_page_for_whoever_may_change_a_scope(
    db_session: Session, group: Group, board: User, keeper: User
) -> None:
    """Board, Notenwart and Inventarwart see the page in the administration, a member does not."""
    editor = make_user(db_session, "Nora Notenwart")
    add_member(db_session, group, editor, Role.EDITOR, extra_roles=())
    member = member_with(db_session, group, "Max Mitglied", ())

    def labels(user: User) -> list[str]:
        return [link.label for link in group_admin_nav(context(db_session, group, user), PAGE)]

    terms_label = LOAN_TERMS_ENTRY.label

    for user in (board, editor, keeper):
        assert terms_label in labels(user), user.display_name
    assert terms_label not in labels(member)
    active = [link for link in group_admin_nav(context(db_session, group, board), PAGE)]
    assert [link.label for link in active if link.active] == [terms_label]


# --- API


def test_api_lists_every_scope_for_every_member(
    client: TestClient, db_session: Session, group: Group, board: User, idp: FakeIdp
) -> None:
    """A plain member reads all scopes with text and change time, none of them editable."""
    set_terms(db_session, context(db_session, group, board), "inventar.clothing", CLOTHING_TEXT)
    db_session.commit()
    member = member_with(db_session, group, "Max Mitglied", ())

    response = client.get(f"{API}/loan-terms", headers=header(idp, member))

    assert response.status_code == 200
    entries = {entry["key"]: entry for entry in response.json()}
    assert list(entries)[:3] == ["noten", "inventar.instrument", "inventar.clothing"]
    assert entries["inventar.clothing"]["text"] == CLOTHING_TEXT
    assert entries["inventar.clothing"]["label"] == "Bekleidung"
    assert entries["inventar.clothing"]["module"] == "inventar"
    assert entries["inventar.clothing"]["updated_at"] is not None
    assert entries["noten"] == {
        "key": "noten",
        "label": "Noten",
        "module": "noten",
        "text": None,
        "updated_at": None,
        "editable": False,
    }
    assert not any(entry["editable"] for entry in entries.values())


def test_api_put_saves_deletes_and_checks_scope_and_permission(
    client: TestClient, db_session: Session, group: Group, keeper: User, idp: FakeIdp
) -> None:
    """PUT saves and deletes; another module's scope is 403, an unknown 404, too long 422."""
    url = f"{API}/loan-terms"

    saved = client.put(
        f"{url}/inventar.clothing", json={"text": f" {CLOTHING_TEXT} "}, headers=header(idp, keeper)
    )
    scores = client.put(f"{url}/noten", json={"text": "Text"}, headers=header(idp, keeper))
    unknown = client.put(f"{url}/raumschiff", json={"text": "Text"}, headers=header(idp, keeper))
    too_long = client.put(
        f"{url}/inventar.clothing",
        json={"text": "a" * (MAX_LENGTH + 1)},
        headers=header(idp, keeper),
    )

    assert saved.status_code == 200
    assert saved.json()["text"] == CLOTHING_TEXT
    assert saved.json()["editable"] is True
    assert scores.status_code == 403
    assert unknown.status_code == 404
    assert too_long.status_code == 422
    assert "Höchstens" in too_long.json()["detail"]["message"]
    assert stored(db_session, group) == {"inventar.clothing": CLOTHING_TEXT}

    deleted = client.put(f"{url}/inventar.clothing", json={"text": ""}, headers=header(idp, keeper))

    assert deleted.status_code == 200
    assert (deleted.json()["text"], deleted.json()["updated_at"]) == (None, None)
    assert stored(db_session, group) == {}


def test_api_answers_404_to_outsiders_and_403_to_members_and_read_only(
    client: TestClient, db_session: Session, group: Group, board: User, idp: FakeIdp
) -> None:
    """Non-member 404 for reading and writing, member 403, board 403 in a read-only account."""
    outsider = make_user(db_session, "Nina Fremd")
    member = member_with(db_session, group, "Max Mitglied", ())
    url = f"{API}/loan-terms"

    assert client.get(url, headers=header(idp, outsider)).status_code == 404
    assert (
        client.put(f"{url}/noten", json={"text": "x"}, headers=header(idp, outsider)).status_code
        == 404
    )
    assert (
        client.put(f"{url}/noten", json={"text": "x"}, headers=header(idp, member)).status_code
        == 403
    )
    group.account.state = AccountState.READ_ONLY
    db_session.commit()
    assert client.get(url, headers=header(idp, board)).status_code == 200
    assert (
        client.put(f"{url}/noten", json={"text": "x"}, headers=header(idp, board)).status_code
        == 403
    )


# --- slip


def issue(client: TestClient, item_id: uuid.UUID) -> None:
    """Issues an item to Frieda Muster through the form of the core.

    :param client: Logged-in test client.
    :param item_id: Id of the item.
    """
    response = client.post(
        f"{WEB}/loans",
        data={"kind": ITEM_KIND, "object_id": str(item_id), "recipient": "Frieda Muster"},
        follow_redirects=False,
    )
    assert response.status_code == 303


def test_slip_prints_the_terms_of_one_area_under_a_plain_heading(
    client: TestClient, settings: Settings, db_session: Session, group: Group, board: User
) -> None:
    """One area: heading "Leihbedingungen" without label, text with its own heading."""
    set_terms(db_session, context(db_session, group, board), "inventar.instrument", INSTRUMENT_TEXT)
    db_session.commit()
    log_in(client, board, settings)
    horn = make_inventory_item(db_session, group, "Tenorhorn")
    issue(client, horn.id)
    loan = db_session.scalars(select(Loan)).one()

    text = flat(pdf_text(client.get(f"{WEB}/loans/{loan.id}/slip.pdf").content))

    assert "Leihbedingungen Pflege Nach dem Spielen trocknen. Rückgabe gereinigt im Koffer." in text
    assert "Leihbedingungen –" not in text
    # The terms come after the list and before the return block
    assert text.index("Tenorhorn") < text.index("Leihbedingungen") < text.index("Rückgabe Bitte")


def test_slip_of_two_areas_prints_each_text_once_with_its_label(
    client: TestClient, settings: Settings, db_session: Session, group: Group, board: User
) -> None:
    """Two instruments and a uniform part: instrument and clothing terms once each, in order."""
    ctx = context(db_session, group, board)
    set_terms(db_session, ctx, "inventar.instrument", INSTRUMENT_TEXT)
    set_terms(db_session, ctx, "inventar.clothing", CLOTHING_TEXT)
    set_terms(db_session, ctx, "noten", "Notentext darf hier nicht stehen.")
    db_session.commit()
    log_in(client, board, settings)
    items = [
        make_inventory_item(db_session, group, "Uniformjacke", area="clothing"),
        make_inventory_item(db_session, group, "Tenorhorn"),
        make_inventory_item(db_session, group, "Tuba"),
    ]
    for item in items:
        issue(client, item.id)
    loan = db_session.scalars(select(Loan).where(Loan.object_id == items[0].id)).one()

    text = flat(pdf_text(client.get(f"{WEB}/loans/{loan.id}/slip.pdf").content))

    assert text.count("Leihbedingungen – Instrumente") == 1
    assert text.count("Leihbedingungen – Bekleidung") == 1
    assert text.count("Nach dem Spielen trocknen.") == 1
    assert text.count(CLOTHING_TEXT) == 1
    assert text.index("Leihbedingungen – Instrumente") < text.index("Leihbedingungen – Bekleidung")
    assert "Notentext" not in text


def test_partner_group_prints_its_own_terms_on_a_shared_item(
    client: TestClient, settings: Settings, db_session: Session, group: Group, board: User
) -> None:
    """A partner issues a shared uniform: its slip carries its own terms, not the owner's."""
    youth = make_group(db_session, "jugend", "Jugendkapelle Beispielstadt", account=group.account)
    youth.enabled_modules = [*youth.enabled_modules, "inventar"]
    youth_board = member_with(db_session, youth, "Jonas Jugend", ("board",))
    set_terms(
        db_session, context(db_session, group, board), "inventar.clothing", "Text der Kapelle"
    )
    set_terms(
        db_session, context(db_session, youth, youth_board), "inventar.clothing", "Text der Jugend"
    )
    jacket = make_inventory_item(db_session, group, "Uniformjacke", area="clothing")
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    db_session.commit()
    log_in(client, youth_board, settings)

    issued = client.post(
        "/g/jugend/loans",
        data={"kind": ITEM_KIND, "object_id": str(jacket.id), "recipient": "Frieda Muster"},
        follow_redirects=False,
    )
    loan = db_session.scalars(select(Loan).where(Loan.object_id == jacket.id)).one()
    text = flat(pdf_text(client.get(f"/g/jugend/loans/{loan.id}/slip.pdf").content))

    assert issued.status_code == 303
    assert loan.group_id == youth.id
    assert "Text der Jugend" in text
    assert "Text der Kapelle" not in text


def test_terms_cover_the_loans_beyond_the_lines_of_the_slip(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    board: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An area that only loans beyond MAX_LINES have still prints its terms."""
    monkeypatch.setattr("tutti.loans.slip.MAX_LINES", 2)
    ctx = context(db_session, group, board)
    set_terms(db_session, ctx, "inventar.instrument", INSTRUMENT_TEXT)
    set_terms(db_session, ctx, "inventar.clothing", CLOTHING_TEXT)
    db_session.commit()
    log_in(client, board, settings)
    items = [
        make_inventory_item(db_session, group, "Tenorhorn"),
        make_inventory_item(db_session, group, "Tuba"),
        make_inventory_item(db_session, group, "Uniformjacke", area="clothing"),
    ]
    for item in items:
        issue(client, item.id)
    loan = db_session.scalars(select(Loan).where(Loan.object_id == items[0].id)).one()

    text = flat(pdf_text(client.get(f"{WEB}/loans/{loan.id}/slip.pdf").content))

    assert "Uniformjacke" not in text
    assert "Leihbedingungen – Bekleidung" in text
    assert CLOTHING_TEXT in text


def last_lines(document: pymupdf.Document) -> list[tuple[str, str]]:
    """Finds the lowest line of text on every page.

    :param document: A drawn PDF.
    :return: Font and text of that line per page, pages without text left out.
    """
    found = []
    for page in document:
        spans = [
            span
            for block in page.get_text("dict")["blocks"]
            for line in block.get("lines", [])
            for span in line["spans"]
            if span["text"].strip()
        ]
        if spans:
            lowest = max(spans, key=lambda span: span["origin"][1])
            found.append((lowest["font"], lowest["text"]))
    return found


def test_no_heading_of_the_terms_ends_a_page_alone() -> None:
    """Started at every height near the page end, no heading is the last line of a page.

    The text starts with a ``# `` heading and has a second heading too wide for one line, so the
    heading of the scope, a heading in the text and a wrapped heading are each tried right at
    the bottom.
    """
    long_heading = " ".join(["Pflege und Aufbewahrung des Instruments"] * 4)
    text = (
        "# Nutzung\nNur für Proben und Auftritte.\nNicht an Dritte weitergeben.\n\n"
        f"# {long_heading}\nNach dem Spielen trocknen.\nIm Koffer aufbewahren."
    )
    slip = replace(make_slip(()), terms=(SlipTerms("Instrumente", text),))
    bottom = PAGE_HEIGHT - MARGIN - FOOTER_SPACE
    pages = set()

    for offset in range(0, 150, 2):
        document = pymupdf.open()
        # The writer of the slip, started at a chosen height instead of below the list
        writer = Writer(document)
        writer.y = bottom - offset
        _draw_terms(writer, slip)
        pages.add(document.page_count)

        for font, line in last_lines(document):
            assert "Bold" not in font, f"heading {line!r} ends a page at offset {offset}"

    # The sweep did break the terms over two pages at several heights
    assert pages == {1, 2}


def test_long_terms_run_onto_the_next_page_in_full_and_inside_the_margins() -> None:
    """A long text with headings and a word wider than the page is printed completely on A4."""
    paragraph = " ".join(
        f"Satz{number} der Leihbedingungen ist absichtlich lang." for number in range(40)
    )
    long_word = "Überlänge" * 30
    text = "\n\n".join(
        [f"# Abschnitt {number}\n{paragraph}" for number in range(4)]
        + [f"Ende {long_word} Schluss"]
    )
    slip = replace(
        make_slip(tuple(SlipLine(f"IN-{number:04} Tenorhorn", "", None) for number in range(3))),
        terms=(SlipTerms("Instrumente", text), SlipTerms("Bekleidung", "Kurz.")),
    )

    document = pymupdf.open("pdf", render_slip(slip))
    full = flat("\n".join(page.get_text() for page in document))

    assert document.page_count >= 2
    assert "Satz39 der Leihbedingungen ist absichtlich lang." in full
    assert full.count("Abschnitt") == 4
    assert "Schluss" in full
    assert long_word in full.replace(" ", "")
    assert "…" not in full
    content_bottom = PAGE_HEIGHT - MARGIN - FOOTER_SPACE
    for page in document:
        for x0, y0, x1, y1, *_rest in page.get_text("blocks"):
            assert x0 >= MARGIN - 1
            assert x1 <= PAGE_WIDTH - MARGIN + 1
            if y0 < content_bottom:
                assert y1 <= content_bottom + 3
    # The return block still comes last, after the terms
    assert full.index("Kurz.") < full.index("Bitte bring diesen Schein")


def test_slip_without_terms_stays_as_it_was(
    client: TestClient, settings: Settings, db_session: Session, group: Group, board: User
) -> None:
    """Without text the slip has no block of terms; texts of other scopes do not count."""
    set_terms(db_session, context(db_session, group, board), "inventar.clothing", CLOTHING_TEXT)
    db_session.commit()
    log_in(client, board, settings)
    score_set = make_score_set(db_session, group, "Böhmischer Traum")
    loan = put_loan(db_session, group, score_set.id, kind=SCORE_KIND)
    plain = make_slip((SlipLine("A-12 Böhmischer Traum", "", today() + timedelta(days=3)),))

    text = pdf_text(client.get(f"{WEB}/loans/{loan.id}/slip.pdf").content)

    assert "Leihbedingungen" not in text
    assert "Leihbedingungen" not in pdf_text(render_slip(plain))
    assert pymupdf.open("pdf", render_slip(plain)).page_count == 1


def test_terms_lines_split_paragraphs_headings_and_keep_line_breaks() -> None:
    """Blank lines give a gap, ``# `` a heading, a line break a new line; "#" alone is text."""
    parts = terms_lines("# Haftung\nZeile eins\nZeile zwei\n \n\n#\n#Kein Titel")

    assert parts == [
        ("heading", "Haftung"),
        ("line", "Zeile eins"),
        ("line", "Zeile zwei"),
        ("gap", ""),
        ("line", "#"),
        ("line", "#Kein Titel"),
    ]


def test_terms_lines_keep_a_heading_inside_a_paragraph_without_gaps() -> None:
    """A heading between two lines gives no gap on the slip, only a blank line does (#437)."""
    parts = terms_lines("Vorher\n# Mitte\nNachher\n\n# Ende")

    assert parts == [
        ("line", "Vorher"),
        ("heading", "Mitte"),
        ("line", "Nachher"),
        ("gap", ""),
        ("heading", "Ende"),
    ]


def test_terms_blocks_give_headings_and_paragraphs_with_their_line_breaks() -> None:
    """A ``# `` line is a heading without the sign, the lines below it one paragraph (#437)."""
    blocks = terms_blocks("# Haftung\nZeile eins\nZeile zwei\n\nZweiter Absatz")

    assert blocks == [
        TermsBlock("heading", "Haftung"),
        TermsBlock("paragraph", "Zeile eins\nZeile zwei"),
        TermsBlock("paragraph", "Zweiter Absatz", gap_before=True),
    ]
    assert blocks[1].lines == ["Zeile eins", "Zeile zwei"]


def test_terms_blocks_split_a_paragraph_at_a_heading_inside_it() -> None:
    """A heading between two lines splits them; only a blank line counts as a gap."""
    blocks = terms_blocks("Vorher\n  # Mitte  \nNachher\n \t\n# Ende")

    assert blocks == [
        TermsBlock("paragraph", "Vorher"),
        TermsBlock("heading", "Mitte"),
        TermsBlock("paragraph", "Nachher"),
        TermsBlock("heading", "Ende", gap_before=True),
    ]


def test_terms_blocks_keep_a_hash_without_space_as_text() -> None:
    """``#`` alone, ``#Titel`` and ``#`` with only spaces after it are text, not headings."""
    blocks = terms_blocks("#\n#Kein Titel\n#   ")

    assert blocks == [TermsBlock("paragraph", "#\n#Kein Titel\n#")]


def test_terms_blocks_ignore_blank_edges_and_windows_line_breaks() -> None:
    """Blank lines at the edges give nothing, ``\\r\\n`` is one break, extra blank lines one gap."""
    blocks = terms_blocks("\r\n \r\n# Pflege\r\nTrocknen.\r\n\r\n\r\n\r\nEnde\r\n\r\n")

    assert blocks == [
        TermsBlock("heading", "Pflege"),
        TermsBlock("paragraph", "Trocknen."),
        TermsBlock("paragraph", "Ende", gap_before=True),
    ]
    assert terms_blocks("") == []
    assert terms_blocks(" \n\t\n ") == []


def test_wrap_all_keeps_every_letter_and_fits_the_width() -> None:
    """Lines never exceed the width, nothing is shortened, a long word is broken."""
    text = "kurz " + "x" * 400 + " danach"

    lines = wrap_all(text, "regular", 8.5, 200)

    assert "".join(lines).replace(" ", "") == text.replace(" ", "")
    assert len(lines) > 3
    assert lines[0] == "kurz"
    assert lines[-1].endswith("danach")


# --- export, import, deletion


def test_terms_travel_with_the_account_export(
    db_session: Session, settings: Settings, group: Group, board: User
) -> None:
    """Texts of every scope arrive in the new group, a switched-off module's text too."""
    ctx = context(db_session, group, board)
    set_terms(db_session, ctx, "noten", "Noten sauber halten.")
    set_terms(db_session, ctx, "inventar.clothing", CLOTHING_TEXT)
    group.enabled_modules = [key for key in group.enabled_modules if key != "inventar"]
    # An account with an owner, who starts the export
    group.account = second_account(db_session, board)
    db_session.commit()
    archive = exported_archive(db_session, settings, group.account)

    new_account, notes = import_archive(db_session, settings, archive, [make_user(db_session)])

    new_group = db_session.scalars(select(Group).where(Group.account_id == new_account.id)).one()
    rows = {
        row.scope: row
        for row in db_session.scalars(select(LoanTerms).where(LoanTerms.group_id == new_group.id))
    }
    assert {scope: row.text for scope, row in rows.items()} == {
        "noten": "Noten sauber halten.",
        "inventar.clothing": CLOTHING_TEXT,
    }
    assert rows["noten"].updated_by_name == "Vera Vorstand"
    assert rows["noten"].updated_by_id is None
    assert not [note for note in notes if "Leihbedingungen" in note]


def test_import_checks_terms_like_the_form_and_notes_what_it_skips(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """Unknown scope, no text, too long and a second text for a scope are skipped with a note."""
    terms = [
        {"scope": "noten", "text": "  Gilt.  ", "updated_at": "kein Datum"},
        {"scope": "noten", "text": "Zweiter Text"},
        {"scope": "inventar.raumschiff", "text": "Unbekannt"},
        {"scope": "inventar.clothing", "text": "a" * (MAX_LENGTH + 1)},
        {"scope": "inventar.instrument", "text": 42},
        {"scope": "inventar.event", "text": "   "},
        "kein Objekt",
    ]

    account, notes = import_groups(
        db_session, settings, tmp_path, [{"slug": "neu", "name": "Neu", "loan_terms": terms}]
    )

    group = db_session.scalars(select(Group).where(Group.account_id == account.id)).one()
    assert terms_for(db_session, group) == {"noten": "Gilt."}
    assert notes == [
        "Leihbedingungen „Noten“ wurden übersprungen.",
        "Leihbedingungen „inventar.raumschiff“ wurden übersprungen.",
        "Leihbedingungen „Bekleidung“ sind zu lang und fehlen.",
        "Leihbedingungen „Instrumente“ wurden übersprungen.",
    ]


def test_import_of_terms_that_are_no_list_is_ignored(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """A broken value under ``loan_terms`` leaves the group without terms and the import goes on."""
    account, notes = import_groups(
        db_session, settings, tmp_path, [{"slug": "neu", "name": "Neu", "loan_terms": {"x": 1}}]
    )

    group = db_session.scalars(select(Group).where(Group.account_id == account.id)).one()
    assert terms_for(db_session, group) == {}
    assert notes == []
