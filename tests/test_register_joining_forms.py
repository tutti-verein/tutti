# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the declaration of joining on paper, with its SEPA mandate (#1429).

Each legal entity of a club has a form of its own: built-in texts until somebody writes others, the
fees from its fee kinds, the wording of the mandate fixed. The tests cover the PDF, the setup page,
the API with its rights, the reset, the links for readers and what the transfer refuses. Clubs,
people and amounts are invented.
"""

# ruff: noqa: F811
import uuid

import pymupdf
import pytest
from sqlalchemy import select

from tests.fee_run_helpers import CREDITOR, Club
from tests.helpers import log_in
from tests.test_register_fee_entities import (
    BASE,
    NAME,
    OTHER_CREDITOR,
    WEB,
    add_friends,
    club,  # noqa: F401
    fee_of,
    friends,  # noqa: F401
    served,  # noqa: F401
)
from tests.test_register_people_api import Env, env  # noqa: F401
from tutti.config import Settings
from tutti.models import FeeRhythm, RegisterCreditor, RegisterSettings, User
from tutti.modules.buchhaltung import books_admin
from tutti.modules.mitglieder import fees, joining_form
from tutti.modules.mitglieder.joining_form import BY_KEY, TEXTS, JoiningFormError
from tutti.modules.mitglieder.joining_form_pdf import load_sheet, render_joining_form

FORMS = f"{BASE}/joining-forms"
PAGE = f"{WEB}/joining-forms"


def words(data: bytes) -> list[str]:
    """Reads the pages of a PDF with evened out blanks.

    :param data: The file.
    :return: Text of each page.
    """
    with pymupdf.open(stream=data, filetype="pdf") as document:
        return [" ".join(page.get_text().split()) for page in document]


def draw(club: Club, books_id: uuid.UUID, **changes: object) -> list[str]:
    """Changes the form of a legal entity and draws it.

    :param club: The club.
    :param books_id: Books of the entity.
    :param changes: New values by key.
    :return: Text of each page.
    """
    entity = joining_form.find_form_entity(club.db, club.account_id, books_id)
    form = joining_form.change_form(club.db, club.account_id, entity, changes)
    return words(render_joining_form(load_sheet(club.db, club.settings, club.group, form)))


# ---- the paper -----------------------------------------------------------------------------


def test_each_legal_entity_has_a_form_of_its_own(club: Club, friends: uuid.UUID) -> None:
    """Name, fee and creditor of the entity stand on two pages, nothing of the other one."""
    club.kind("Jahresbeitrag", "30.00")
    fee_of(club, friends)

    first, mandate = draw(club, friends)

    assert f"meinen Beitritt zu: {NAME}" in first
    assert "Beitrittserklärung" in first and "Datenschutz" in first and "bitte wenden" in first
    assert "Unterschrift (bei Minderjährigen: Erziehungsberechtigte)" in first
    assert f"Gläubiger-Identifikationsnummer: {OTHER_CREDITOR}" in mandate
    assert f"Ich ermächtige den Zahlungsempfänger {NAME}, Zahlungen von meinem Konto" in mandate
    assert "innerhalb von acht Wochen" in mandate
    assert "24,00 € jährlich" in mandate and "30,00" not in mandate and CREDITOR not in mandate

    own = " ".join(draw(club, club.account_id))
    assert CREDITOR in own and "30,00 € jährlich" in own and NAME not in own


def test_several_fees_are_named_and_archived_ones_left_out(club: Club) -> None:
    """One fee stands alone, two carry their names, one out of use is not offered."""
    club.kind("Aktive", "36.00")
    club.kind("Fördernde", "5.00", rhythm=FeeRhythm.MONTHLY)
    club.kind("Früher", "9.00", archived=True)
    mandate = draw(club, club.account_id)[1]
    assert "Aktive: 36,00 € jährlich" in mandate and "Fördernde: 5,00 € monatlich" in mandate
    assert "Früher" not in mandate and "{beitrag}" not in mandate


def test_own_texts_and_an_empty_one(club: Club) -> None:
    """Own words replace the built-in ones, an empty text leaves its part out with the heading."""
    pages = draw(
        club,
        club.account_id,
        intro="Ich trete ein bei {verein} {unbekannt}",
        privacy="",
        fee="",
        address="Musterweg 1\n12345 Beispielstadt",
        footer="Vorstand\nMusterweg 1\n\nBank\nBeispielbank",
        as_of="Januar 2027",
    )
    everything = " ".join(pages)
    assert "Ich trete ein bei" in pages[0] and "{unbekannt}" in pages[0]
    assert "Datenschutz" not in everything and "Beitrag" not in pages[1]
    assert "Musterweg 1 12345 Beispielstadt" in pages[1]
    for page in pages:
        assert "Beispielbank" in page and "Stand: Januar 2027" in page


def test_a_form_without_a_mandate_has_one_page(club: Club) -> None:
    """Who collects no direct debits hands out the first page only."""
    pages = draw(club, club.account_id, mandate=False)
    assert len(pages) == 1 and "Lastschrift" not in pages[0]


def test_the_longest_texts_run_on_and_are_not_cut(club: Club) -> None:
    """Whatever the setup accepts can be drawn to its last word."""
    full = {}
    for text in TEXTS:
        if text.rows > 1:
            full[text.key] = ("Wort " * text.limit)[: text.limit - 7] + " Schluss"[:7]
    full["link"] = "https://www.example.org/" + "a" * 400
    pages = " ".join(draw(club, club.account_id, **full))
    assert pages.count(" Schlus") >= len(full) - 2  # the footer has room for six lines only


@pytest.mark.parametrize("length", [600, 1400, 1800, 2200, 3000, 4000])
def test_the_heading_of_the_privacy_text_never_stands_alone(club: Club, length: int) -> None:
    """The text with its code moves to the next page together with its heading."""
    text = ("Anfang " + "Wort " * length)[: length - 1]
    pages = draw(club, club.account_id, privacy=text, link="https://www.example.org/datenschutz")
    [page] = [page for page in pages if "Datenschutz" in page]
    assert "Datenschutz Anfang" in page


def test_a_mandate_without_an_address_has_a_line_for_it(club: Club) -> None:
    """The payee's address belongs to a mandate; it is written by hand when nobody set it."""
    assert "Anschrift" in draw(club, club.account_id)[-1]
    assert "Anschrift" not in draw(club, club.account_id, address="Musterweg 1")[-1]


def test_nobody_gets_a_built_in_text_as_their_own(club: Club) -> None:
    """Saving the page as it is stores nothing, so later built-in texts still reach the club."""
    account = club.account_id
    entity = joining_form.find_form_entity(club.db, account, account)
    form = joining_form.read_form(club.db, account, entity)
    same = {**form.texts, "mandate": True}
    assert not joining_form.change_form(club.db, account, entity, same).own
    changed = joining_form.change_form(club.db, account, entity, {"note": "Anders", "privacy": ""})
    assert changed.own == {"note", "privacy"}
    assert joining_form.change_form(club.db, account, entity, {"note": None}).own == {"privacy"}
    assert not joining_form.reset_form(club.db, account, entity).own


@pytest.mark.parametrize("key", list(BY_KEY))
def test_a_text_that_is_too_long_is_refused(club: Club, key: str) -> None:
    """The refusal names the field and nothing is stored."""
    entity = joining_form.find_form_entity(club.db, club.account_id, club.account_id)
    with pytest.raises(JoiningFormError) as refused:
        joining_form.change_form(
            club.db, club.account_id, entity, {key: "a" * (BY_KEY[key].limit + 1)}
        )
    assert refused.value.field == key
    assert not joining_form.read_form(club.db, club.account_id, entity).own


@pytest.mark.parametrize(
    "raw", [[], {"unknown": "x"}, {"intro": 5}, {"mandate": "ja"}, {"link": "javascript:alert(1)"}]
)
def test_a_transfer_with_anything_else_is_refused(raw: object) -> None:
    """The file of an export is checked like the page.

    :param raw: Content of the column.
    """
    with pytest.raises(ValueError):
        joining_form.imported_form(raw)


def test_books_with_built_in_texts_can_still_be_deleted(
    club: Club,
) -> None:
    """Own texts keep the books of an entity like its creditor data, after a reset they are free."""
    books_id = add_friends(club.db, club.settings, club.account_id, complete=False)
    entity = joining_form.find_form_entity(club.db, club.account_id, books_id)

    def deletable() -> bool:
        """Asks the page of the books.

        :return: Whether the books of the association can be deleted.
        """
        views = books_admin.list_books(club.db, club.group.account)
        return next(view.deletable for view in views if view.id == books_id)

    joining_form.change_form(club.db, club.account_id, entity, {"note": "Eigener Text"})
    assert not deletable()
    joining_form.reset_form(club.db, club.account_id, entity)
    assert deletable()


# ---- page and API --------------------------------------------------------------------------


def sign_in(env: Env, settings: Settings) -> None:
    """Logs the member of the token in on the pages.

    :param env: The test world.
    :param settings: Settings of the app.
    """
    log_in(env.client, env.db.get(User, env.membership.user_id), settings)


def test_the_page_changes_and_resets_the_texts(env: Env, served: Club, settings: Settings) -> None:
    """Both entities on one page; a refused entry stays in the field, a reset brings all back."""
    books_id = add_friends(env.db, settings, served.account_id)
    sign_in(env, settings)
    page = env.client.get(PAGE)
    assert page.status_code == 200 and NAME in page.text and "{verein}" in page.text
    assert "Standardtexte wiederherstellen" not in page.text

    form = {key: str(text.default) for key, text in BY_KEY.items()}
    bad = env.client.post(f"{PAGE}/{books_id}", data={**form, "note": "Neu", "link": "keiner"})
    assert bad.status_code == 422 and "Neu" in bad.text and 'value="keiner"' in bad.text
    assert env.db.scalars(select(RegisterCreditor.joining_form)).one() == {}

    saved = env.client.post(
        f"{PAGE}/{books_id}", data={**form, "note": "Neu"}, follow_redirects=False
    )
    assert saved.status_code == 303 and saved.headers["location"].endswith(f"#form-{books_id}")
    env.db.expire_all()
    # A box that is not ticked is not sent
    stored = env.db.scalars(select(RegisterCreditor.joining_form)).one()
    assert stored == {"note": "Neu", "mandate": False}
    assert env.db.get_one(RegisterSettings, served.account_id).joining_form == {}
    assert "Standardtexte wiederherstellen" in env.client.get(PAGE).text

    env.client.post(f"{PAGE}/{books_id}/reset")
    env.db.expire_all()
    assert env.db.scalars(select(RegisterCreditor.joining_form)).one() == {}


def test_the_api_reads_and_changes_a_form(env: Env, served: Club, settings: Settings) -> None:
    """An emptied text leaves its part out, ``use_built_in`` brings the built-in one back."""
    books_id = add_friends(env.db, settings, served.account_id)
    club_form, other = env.client.get(FORMS, headers=env.headers).json()
    assert (club_form["main"], other["main"]) == (True, False)
    assert other["legal_entity"] == NAME and other["own"] == [] and other["footer"] is None

    path = f"{FORMS}/{books_id}"
    body = {"note": "", "as_of": "Januar 2027", "mandate": False}
    answer = env.client.patch(path, json=body, headers=env.headers)
    assert answer.status_code == 200, answer.text
    assert answer.json()["own"] == ["as_of", "mandate", "note"]
    assert answer.json()["note"] is None and not answer.json()["mandate"]
    back = env.client.patch(
        path, json={"use_built_in": ["note", "mandate"]}, headers=env.headers
    ).json()
    assert back["own"] == ["as_of"] and back["note"] == str(BY_KEY["note"].default)

    for wrong in (
        {"link": "keiner"},
        {"note": "a" * 1001},
        {"mandate": None},
        {"use_built_in": ["x"]},
    ):
        assert env.client.patch(path, json=wrong, headers=env.headers).status_code == 422, wrong


def test_readers_print_the_form_but_change_nothing(
    env: Env, served: Club, settings: Settings
) -> None:
    """Who reads the card index gets the PDF from the page of the lists; others get nothing."""
    # The treasurer reads the card index but does not set it up
    env.give("kassier")
    books_id = served.account_id
    sign_in(env, settings)
    lists = env.client.get(f"{WEB}/lists")
    assert f"/register/joining-forms/{books_id}/form.pdf" in lists.text
    for path, headers in (
        (f"{PAGE}/{books_id}/form.pdf", {}),
        (f"{FORMS}/{books_id}/form.pdf", env.headers),
    ):
        answer = env.client.get(path, headers=headers)
        assert answer.status_code == 200
        assert answer.headers["content-type"] == "application/pdf"
        assert answer.headers["cache-control"] == "private, no-store"
    assert env.client.get(PAGE).status_code == 403
    assert env.client.post(f"{PAGE}/{books_id}", data={}).status_code == 403
    denied = env.client.patch(f"{FORMS}/{books_id}", json={"note": ""}, headers=env.headers)
    assert denied.status_code == 403
    env.give(None)
    assert env.client.get(f"{PAGE}/{books_id}/form.pdf").status_code in (403, 404)


def test_books_of_another_club_are_not_found(env: Env, served: Club, settings: Settings) -> None:
    """A foreign legal entity answers 404 everywhere, also for the PDF."""
    foreign = add_friends(env.db, settings, env.foreign.account_id)
    sign_in(env, settings)
    for method, path, headers in (
        ("GET", f"{PAGE}/{foreign}/form.pdf", {}),
        ("POST", f"{PAGE}/{foreign}", {}),
        ("POST", f"{PAGE}/{foreign}/reset", {}),
        ("GET", f"{FORMS}/{foreign}/form.pdf", env.headers),
        ("PATCH", f"{FORMS}/{foreign}", env.headers),
    ):
        more = {"json": {"note": ""}} if method == "PATCH" else {}
        assert env.client.request(method, path, headers=headers, **more).status_code == 404, path


def test_the_creditor_data_stay_when_the_texts_change(club: Club, friends: uuid.UUID) -> None:
    """Texts and creditor data share a row, neither change touches the other."""
    draw(club, friends, note="Eigener Text")
    fees.set_creditor_id(club.db, club.account_id, CREDITOR, friends)
    row = club.db.get_one(RegisterCreditor, friends)
    assert row.creditor_id == CREDITOR and row.joining_form == {"note": "Eigener Text"}
