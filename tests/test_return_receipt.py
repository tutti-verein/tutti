# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the receipt of a return (#423): content, grouping, rights, API and the buttons.

``loans/receipt.py`` collects what of a handover came back together and what is still out,
``loans/receipt_render.py`` draws it like the slip. The tests cover the content after a single
return and after the page of a handover, the rights (404 / 403 / 409), a partner group, the lines
to sign of #420, the limit of ``MAX_LINES``, the shared rate limit and the buttons in the list and
on the object pages, which go away once the object is lent again. Groups and people are invented
(Beispielstadt, Musterhausen).
"""

from datetime import timedelta
from urllib.parse import quote

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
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
from tests.test_loan_slip import flat, pdf_text, put_loan, titled_loans
from tutti.access import load_group_context
from tutti.clock import today
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.loans import slip as slip_module
from tutti.loans.receipt import OpenLine, Receipt, ReceiptLine, build_receipt
from tutti.loans.receipt_render import (
    OPEN_HEADING,
    RETURNER_LABEL,
    SIGNATURE_HEADING,
    TAKER_LABEL,
    render_receipt,
)
from tutti.loans.slip_render import GUARDIAN_LABEL, PLACE_LABEL
from tutti.loans.slip_settings import store_slip_settings
from tutti.models import Group, Loan, Role, ShareLevel, User
from tutti.modules.inventar.sharing import set_grant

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


def receipt_url(loan: Loan, base: str = WEB) -> str:
    """Builds the address of the receipt of a loan on the pages.

    :param loan: The loan.
    :param base: Path of the group.
    :return: The path of the PDF.
    """
    return f"{base}/loans/{loan.id}/receipt.pdf"


def make_receipt(*, signatures: bool = False, open_lines: tuple[OpenLine, ...] = ()) -> Receipt:
    """Builds a receipt without database.

    :param signatures: Whether the lines to sign are printed.
    :param open_lines: Objects of the handover still out.
    :return: The receipt.
    """
    return Receipt(
        title="Rücknahmebeleg",
        group_name="Stadtkapelle Beispielstadt",
        logo=None,
        recipient="Frieda Muster",
        contact="",
        issued_on=today() - timedelta(days=30),
        returned_on=today(),
        returned_by="Iris Beispiel",
        lines=(ReceiptLine("Tuba", "gut", "Delle am Schallbecher", "Blechwerk Beispiel"),),
        open_lines=open_lines,
        notes=(),
        created_on=today(),
        signatures=signatures,
        objects="Gegenstände",
    )


# --- content ---------------------------------------------------------------------------------


def test_receipt_after_a_single_return_has_every_fact_and_both_states(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A score set lent and taken back gives an inline, uncached Rücknahmebeleg with all data."""
    score_set = make_score_set(db_session, group, "Böhmischer Traum", archive_number="A-12")
    client.post(
        f"{WEB}/loans",
        data={
            "kind": SCORE_KIND,
            "object_id": str(score_set.id),
            "recipient": "Frieda Muster",
            "contact": "frieda@example.org",
            "condition": "used",
            "note": "Für das Sommerfest",
        },
    )
    loan = db_session.scalars(select(Loan)).one()
    back = client.post(
        f"{WEB}/loans/{loan.id}/return",
        data={"condition": "needs_repair", "note": "Rest vollständig"},
        follow_redirects=False,
    )
    assert back.status_code == 303

    response = client.get(receipt_url(loan))

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "private, no-store"
    name = quote(f"Rücknahmebeleg-{today().isoformat()}.pdf")
    assert response.headers["content-disposition"] == f"inline; filename*=utf-8''{name}"
    text = flat(pdf_text(response.content))
    for expected in (
        "Rücknahmebeleg",
        "Stadtkapelle Beispielstadt",
        "Empfänger Frieda Muster",
        "frieda@example.org",
        f"Rückgabe am {today().strftime('%d.%m.%Y')}",
        "Zurückgenommen von Iris Beispiel",
        "Vollständig zurück ja",
        "A-12 Böhmischer Traum",
        "Gebraucht",
        "Reparaturbedürftig",
        "Für das Sommerfest",
        "Rest vollständig",
    ):
        assert expected in text
    assert OPEN_HEADING not in text


def test_receipt_of_a_handover_lists_what_came_back_together_and_what_is_still_out(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Two of three loans taken back on the handover page share one receipt naming the third."""
    loans = titled_loans(db_session, group, ("Titel Eins", "Titel Zwei", "Titel Drei"))
    yesterday = today() - timedelta(days=1)
    taken = client.post(
        f"{WEB}/loans/{loans[0].id}/handover",
        data={
            "returned_on": yesterday.isoformat(),
            "row": [str(entry.id) for entry in loans],
            "take": [str(loans[0].id), str(loans[2].id)],
            "condition": ["gut", "", "defective"],
        },
        follow_redirects=False,
    )
    assert taken.status_code == 303
    assert "Rücknahmebeleg" in client.get(taken.headers["location"]).text

    first = flat(pdf_text(client.get(receipt_url(loans[0])).content))
    third = flat(pdf_text(client.get(receipt_url(loans[2])).content))

    assert "1. Titel Eins" in first
    assert "2. Titel Drei" in first
    assert "Defekt" in first
    assert "Vollständig zurück nein, 1 Objekt noch nicht zurück" in first
    assert f"{OPEN_HEADING} (Stand {today().strftime('%d.%m.%Y')})" in first
    assert first.index("Titel Zwei") > first.index(OPEN_HEADING)
    # The loan asked for comes first, the rest is the same
    assert "1. Titel Drei" in third
    assert "Titel Zwei" in third


def test_later_return_of_the_rest_gets_its_own_complete_receipt(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The object taken back a day later is alone on its receipt, and then everything is back."""
    loans = titled_loans(db_session, group, ("Titel Eins", "Titel Zwei"))
    client.post(
        f"{WEB}/loans/{loans[0].id}/handover",
        data={
            "returned_on": (today() - timedelta(days=1)).isoformat(),
            "row": [str(entry.id) for entry in loans],
            "take": [str(loans[0].id)],
            "condition": ["", ""],
        },
    )
    client.post(f"{WEB}/loans/{loans[1].id}/return", data={"condition": "good"})

    later = flat(pdf_text(client.get(receipt_url(loans[1])).content))
    earlier = flat(pdf_text(client.get(receipt_url(loans[0])).content))

    assert "Titel Zwei" in later
    assert "Titel Eins" not in later
    assert "Vollständig zurück ja" in later
    assert "Titel Zwei" not in earlier
    # Drawn anew on each request: now the earlier receipt knows that everything is back too
    assert "Vollständig zurück ja" in earlier


def test_other_handovers_and_other_takers_stay_off_the_receipt(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Another recipient, or another person taking back on the same day, is another receipt."""
    mine = titled_loans(db_session, group, ("Titel Eins", "Titel Zwei"))
    other = titled_loans(db_session, group, ("Titel Fremd",), name="Karl Beispiel")
    colleague = make_user(db_session, "Lena Beispiel")
    add_member(db_session, group, colleague, Role.EDITOR)
    for entry in (mine[0], other[0]):
        entry.returned_on, entry.returned_by_id = today(), keeper.id
    mine[1].returned_on, mine[1].returned_by_id = today(), colleague.id
    db_session.commit()

    text = flat(pdf_text(client.get(receipt_url(mine[0])).content))

    assert "Titel Eins" in text
    assert "Titel Zwei" not in text
    assert "Titel Fremd" not in text
    assert "Vollständig zurück ja" in text


def test_inventory_receipt_shows_the_facts_below_each_item(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Maker, model and serial number stand below the item, as on the slip (#422)."""
    horn = make_inventory_item(db_session, group, "Tenorhorn")
    horn.manufacturer, horn.model, horn.serial_number = "Musterklang", "TH-300", "MK-48213"
    db_session.commit()
    client.post(
        f"{WEB}/loans",
        data={"kind": ITEM_KIND, "object_id": str(horn.id), "recipient": "Frieda Muster"},
    )
    loan = db_session.scalars(select(Loan)).one()
    client.post(f"{WEB}/loans/{loan.id}/return", data={"condition": "needs_repair"})

    text = flat(pdf_text(client.get(receipt_url(loan)).content))

    assert "Tenorhorn" in text
    assert "Musterklang TH-300 · Seriennr. MK-48213" in text
    assert "Reparaturbedürftig" in text


# --- lines to sign (#420) --------------------------------------------------------------------


def test_receipt_without_the_setting_has_no_lines_to_sign() -> None:
    """Without ``signatures`` neither the confirmation nor a label is drawn."""
    text = flat(pdf_text(render_receipt(make_receipt())))

    for label in (SIGNATURE_HEADING, PLACE_LABEL, RETURNER_LABEL, TAKER_LABEL):
        assert label not in text


def test_setting_prints_the_confirmation_and_lines_for_both_sides() -> None:
    """With ``signatures`` the receipt ends with the confirmation and three lines, no guardian."""
    receipt = make_receipt(signatures=True)

    text = flat(pdf_text(render_receipt(receipt)))

    assert SIGNATURE_HEADING in text
    assert receipt.confirmation in text
    for label in (PLACE_LABEL, RETURNER_LABEL, TAKER_LABEL):
        assert label in text
    assert GUARDIAN_LABEL not in text


def test_receipt_of_a_group_follows_its_setting(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The group's switch for the slip also prints the lines on the receipt."""
    loan = put_loan(db_session, group, make_score_set(db_session, group).id, returned=True)

    without = flat(pdf_text(client.get(receipt_url(loan)).content))
    store_slip_settings(group, signatures=True, guardian_line=True)
    db_session.commit()
    with_lines = flat(pdf_text(client.get(receipt_url(loan)).content))

    assert SIGNATURE_HEADING not in without
    assert SIGNATURE_HEADING in with_lines
    assert RETURNER_LABEL in with_lines
    assert GUARDIAN_LABEL not in with_lines


def test_long_lists_run_over_pages_and_keep_the_block_to_sign_whole() -> None:
    """Many open objects need a second page; the block to sign stays on one page."""
    open_lines = tuple(OpenLine(f"Stück {number}", None) for number in range(70))

    document = pymupdf.open(
        "pdf", render_receipt(make_receipt(signatures=True, open_lines=open_lines))
    )

    assert document.page_count > 1
    pages = [
        index
        for index, page in enumerate(document)
        for label in (SIGNATURE_HEADING, TAKER_LABEL)
        if label in page.get_text()
    ]
    assert len(set(pages)) == 1


# --- rights ----------------------------------------------------------------------------------


def test_receipt_answers_404_403_and_409_by_rights_and_state(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Non-member 404, member without lending right 403, foreign loan 404, open loan 409."""
    returned = put_loan(db_session, group, make_score_set(db_session, group).id, returned=True)
    still_out = put_loan(db_session, group, make_score_set(db_session, group, "Offen").id)
    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    foreign = put_loan(
        db_session, other, make_score_set(db_session, other, "Fremd").id, returned=True
    )
    outsider = make_user(db_session, "Nina Fremd")
    reader = make_user(db_session, "Max Leser")
    add_member(db_session, group, reader, Role.MEMBER)
    lender = make_user(db_session, "Iris Beispiel")
    add_member(db_session, group, lender, Role.EDITOR)

    log_in(client, outsider, settings)
    assert client.get(receipt_url(returned)).status_code == 404

    log_in(client, reader, settings)
    assert client.get(receipt_url(returned)).status_code == 403

    log_in(client, lender, settings)
    assert client.get(receipt_url(foreign)).status_code == 404
    refused = client.get(receipt_url(still_out))
    assert refused.status_code == 409
    assert "noch nicht zurückgenommen" in refused.text
    assert client.get(receipt_url(returned)).status_code == 200


def test_partner_group_keeps_its_receipt_to_itself(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A partner group's return of a shared item: its receipt, 404 in the path of the owner."""
    youth = make_group(db_session, "jugend", "Jugendkapelle Beispielstadt", account=group.account)
    youth.enabled_modules = [*youth.enabled_modules, "inventar"]
    horn = make_inventory_item(db_session, group, "Tenorhorn")
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    partner = make_user(db_session, "Jonas Muster")
    add_member(db_session, youth, partner, Role.EDITOR)
    owner = make_user(db_session, "Iris Beispiel")
    add_member(db_session, group, owner, Role.EDITOR, extra_roles=("inventar",))
    db_session.commit()
    log_in(client, partner, settings)
    client.post(
        "/g/jugend/loans",
        data={"kind": ITEM_KIND, "object_id": str(horn.id), "recipient": "Frieda Muster"},
    )
    loan = db_session.scalars(select(Loan).where(Loan.object_id == horn.id)).one()
    assert loan.group_id == youth.id
    client.post(f"/g/jugend/loans/{loan.id}/return", data={"condition": "gut"})

    own = client.get(receipt_url(loan, "/g/jugend"))
    log_in(client, owner, settings)
    in_owner_path = client.get(receipt_url(loan))
    in_partner_path = client.get(receipt_url(loan, "/g/jugend"))
    owner_page = client.get(f"{WEB}/inventory/instruments/{horn.id}")

    assert own.status_code == 200
    assert "Tenorhorn" in pdf_text(own.content)
    assert in_owner_path.status_code == 404
    assert in_partner_path.status_code == 404
    assert f"/loans/{loan.id}/receipt.pdf" not in owner_page.text


def test_receipt_is_rate_limited_together_with_the_slips(
    settings: Settings, db_session: Session, group: Group
) -> None:
    """With ``slips=1/60`` a receipt after a slip answers 429."""
    user = make_user(db_session, "Iris Beispiel")
    add_member(db_session, group, user, Role.EDITOR)
    still_out = put_loan(db_session, group, make_score_set(db_session, group).id)
    returned = put_loan(
        db_session, group, make_score_set(db_session, group, "Alt").id, returned=True
    )
    application = own_app(
        settings, db_session, FakeIdp(), rate_limits_enabled=True, rate_limits="slips=1/60"
    )

    with TestClient(application) as limited:
        log_in(limited, user, settings)
        answers = [
            limited.get(f"{WEB}/loans/{still_out.id}/slip.pdf").status_code,
            limited.get(receipt_url(returned)).status_code,
        ]

    assert answers == [200, 429]


# --- API -------------------------------------------------------------------------------------


def test_api_receipt_returns_the_pdf_and_refuses_by_rights_and_state(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """The API gives the PDF with a lending right, 403 without, 404 outside, 409 while open."""
    returned = put_loan(
        db_session, group, make_score_set(db_session, group, "Böhmischer Traum").id, returned=True
    )
    still_out = put_loan(db_session, group, make_score_set(db_session, group, "Offen").id)
    editor = make_user(db_session, "Iris Beispiel")
    add_member(db_session, group, editor, Role.EDITOR)
    reader = make_user(db_session, "Max Leser")
    add_member(db_session, group, reader, Role.MEMBER)
    outsider = make_user(db_session, "Nina Fremd")

    def header(user: User) -> dict[str, str]:
        return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))

    allowed = client.get(f"{API}/loans/{returned.id}/receipt", headers=header(editor))
    still = client.get(f"{API}/loans/{still_out.id}/receipt", headers=header(editor))
    refused = client.get(f"{API}/loans/{returned.id}/receipt", headers=header(reader))
    outside = client.get(f"{API}/loans/{returned.id}/receipt", headers=header(outsider))

    assert allowed.status_code == 200
    assert allowed.headers["content-type"] == "application/pdf"
    assert "Böhmischer Traum" in pdf_text(allowed.content)
    assert still.status_code == 409
    assert "noch nicht zurückgenommen" in still.json()["detail"]["message"]
    assert refused.status_code == 403
    assert outside.status_code == 404


# --- buttons ---------------------------------------------------------------------------------


def test_returned_list_offers_the_receipt_of_each_row(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The list "Zurückgegeben" links each row to its receipt, the open list does not."""
    returned = put_loan(
        db_session, group, make_score_set(db_session, group, "Alt").id, returned=True
    )
    still_out = put_loan(db_session, group, make_score_set(db_session, group, "Offen").id)

    done = client.get(f"{WEB}/loans?returned=1").text
    running = client.get(f"{WEB}/loans").text

    assert f"/loans/{returned.id}/receipt.pdf" in done
    assert "receipt.pdf" not in running
    assert f"/loans/{still_out.id}/slip.pdf" in running


def test_object_page_offers_the_receipt_after_a_return_to_who_may_lend(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """After a return the score set shows the last return with its receipt; readers see none."""
    score_set = make_score_set(db_session, group, "Böhmischer Traum")
    client.post(
        f"{WEB}/loans",
        data={"kind": SCORE_KIND, "object_id": str(score_set.id), "recipient": "Frieda Muster"},
    )
    loan = db_session.scalars(select(Loan)).one()
    before = client.get(f"{WEB}/scores/{score_set.id}").text
    back = client.post(f"{WEB}/loans/{loan.id}/return", data={}, follow_redirects=False)
    after = client.get(back.headers["location"]).text
    reader = make_user(db_session, "Max Leser")
    add_member(db_session, group, reader, Role.MEMBER)
    log_in(client, reader, settings)
    for_reader = client.get(f"{WEB}/scores/{score_set.id}").text

    assert "receipt.pdf" not in before
    assert f"/loans/{loan.id}/receipt.pdf" in after
    assert "Rücknahmebeleg drucken" in after
    assert f"Zuletzt bei Frieda Muster, zurück am {today().strftime('%d.%m.%Y')}." in after
    assert "receipt.pdf" not in for_reader
    assert "Frieda Muster" not in for_reader


def test_item_page_offers_the_receipt_of_its_last_return(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The item page links the receipt of the last return while the item is not issued."""
    horn = make_inventory_item(db_session, group, "Tenorhorn")
    older = put_loan(
        db_session,
        group,
        horn.id,
        kind=ITEM_KIND,
        returned=True,
        issued_on=today() - timedelta(days=20),
    )
    older.returned_on = today() - timedelta(days=10)
    db_session.commit()
    newer = put_loan(db_session, group, horn.id, kind=ITEM_KIND, returned=True)

    page = client.get(f"{WEB}/inventory/instruments/{horn.id}").text

    assert f"/loans/{newer.id}/receipt.pdf" in page
    assert f"/loans/{older.id}/receipt.pdf" not in page


def test_more_loans_than_max_lines_are_counted_on_the_receipt(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With MAX_LINES 3, four back and five open: three each listed, the rest counted."""
    monkeypatch.setattr(slip_module, "MAX_LINES", 3)
    back_titles = ("Zurück Eins", "Zurück Zwei", "Zurück Drei", "Zurück Vier")
    open_titles = ("Offen Eins", "Offen Zwei", "Offen Drei", "Offen Vier", "Offen Fünf")
    back = titled_loans(db_session, group, back_titles)
    titled_loans(db_session, group, open_titles)
    for entry in back:
        entry.returned_on, entry.returned_by_id = today(), keeper.id
    db_session.commit()

    receipt = build_receipt(
        db_session,
        load_group_context(group.slug, keeper, db_session),
        file_store(settings),
        back[0].id,
    )
    text = flat(pdf_text(client.get(receipt_url(back[0])).content))

    assert (len(receipt.lines), receipt.more) == (3, 1)
    assert (len(receipt.open_lines), receipt.more_open) == (3, 2)
    assert receipt.open_count == 5
    assert "Vollständig zurück nein, 5 Objekte noch nicht zurück" in text
    assert "… und 1 weitere" in text
    assert "… und 2 weitere" in text
    for hidden in (back_titles[3], *open_titles[3:]):
        assert hidden not in text


def test_last_return_leaves_the_object_page_once_it_is_lent_again(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Lent again, the score set shows the open loan and no longer the receipt of the last one."""
    score_set = make_score_set(db_session, group, "Böhmischer Traum")
    lend = {"kind": SCORE_KIND, "object_id": str(score_set.id), "recipient": "Frieda Muster"}
    client.post(f"{WEB}/loans", data=lend)
    first = db_session.scalars(select(Loan)).one()
    client.post(f"{WEB}/loans/{first.id}/return", data={})
    between = client.get(f"{WEB}/scores/{score_set.id}").text

    client.post(f"{WEB}/loans", data={**lend, "recipient": "Karl Beispiel"})
    again = client.get(f"{WEB}/scores/{score_set.id}").text

    assert "Zuletzt bei Frieda Muster" in between
    assert f"/loans/{first.id}/receipt.pdf" in between
    assert "Zuletzt bei" not in again
    assert "receipt.pdf" not in again
    assert "Rücknahmebeleg drucken" not in again


@pytest.mark.parametrize(
    ("language", "recipient"), [("de", "Empfänger Anonymisiert"), ("en", "Recipient Anonymized")]
)
def test_receipt_of_an_anonymised_loan_names_the_recipient_in_the_language(
    client: TestClient,
    db_session: Session,
    group: Group,
    keeper: User,
    language: str,
    recipient: str,
) -> None:
    """An anonymised recipient is stored as a key and the receipt writes it as a word (#586)."""
    item = make_inventory_item(db_session, group, "Tuba")
    loan = put_loan(db_session, group, item.id, kind=ITEM_KIND, name="anonymised", returned=True)

    response = client.get(receipt_url(loan), headers={"Accept-Language": language})

    assert response.status_code == 200
    text = flat(pdf_text(response.content))
    assert recipient in text
    assert "anonymised" not in text
