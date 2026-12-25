# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the details the history names besides changed fields (#1265).

Covers the committee (attendance, new order, responsibles, raw values of seat and office), the
inventory (moved, retired, restored) and the bookkeeping (entry, receipt, expense claim): what
happened stands there in words, in both languages, names only as long as the person is entered,
and never bank data. The API keeps the stored values. All names and amounts are invented.
"""

import re
import uuid
from datetime import date
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.accounting_helpers import make_books
from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.bank_helpers import MEMBER_IBAN
from tests.expense_helpers import approve, ask_twice_from, hand_in, join, make_expense_books
from tests.factories import (
    add_member,
    make_committee_meeting,
    make_committee_section,
    make_group,
    make_inventory_item,
    make_rubric,
    make_user,
)
from tests.helpers import HTMX, log_in, without_ids
from tests.test_ausschuss_meeting_pages import with_permissions
from tutti.config import Settings
from tutti.history.service import record_event
from tutti.history.views import event_out
from tutti.models import (
    AttendanceStatus,
    CommitteeOffice,
    Group,
    MeetingKind,
    ObjectEvent,
    OfficeAppointment,
    Role,
    SeatKind,
)
from tutti.modules.ausschuss.access import READ, TEMPLATES
from tutti.modules.ausschuss.agenda import order_meeting
from tutti.modules.ausschuss.common import Person
from tutti.modules.ausschuss.history import MEETING_KIND, OFFICE_HISTORY_KIND, OFFICE_KIND
from tutti.modules.ausschuss.meetings import remove_attendance, set_attendance
from tutti.modules.ausschuss.responsibles import set_rubric_responsibles
from tutti.modules.ausschuss.seats import SeatValues, create_seat, update_seat
from tutti.modules.buchhaltung import expenses
from tutti.modules.buchhaltung.history import DOCUMENT_KIND, ENTRY_KIND
from tutti.modules.inventar.history import ITEM_KIND
from tutti.modules.inventar.retire_reason import missing_reason
from tutti.modules.inventar.service import restore_item, retire_item
from tutti.modules.inventar.sharing import move_item

COMMITTEE = "/g/beispiel/committee"
BOOKS = "/g/beispiel/accounting"
GONE = "nicht mehr eingetragene Person"


def lines(client: TestClient, path: str, language: str = "de") -> list[str]:
    """Reads the details of a history page.

    :param client: Logged-in test client.
    :param path: Path of the object.
    :param language: Language of the page.
    :return: One text per line, newest event first.
    """
    page = client.get(f"{path}/history?per_page=100", headers={**HTMX, "Accept-Language": language})
    assert page.status_code == 200
    return re.findall(r"<li>(.*?)</li>", page.text)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with committee and inventory switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispiel", "Beispielstadt")
    group.enabled_modules = [*group.enabled_modules, "ausschuss", "inventar"]
    db_session.commit()
    return group


def test_a_meeting_names_attendance_and_order(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Old and new status by person, somebody who left only as such, the sections in new order."""
    reader, membership = with_permissions(db_session, group, "Erika Muster", READ)
    gone, leaving = with_permissions(db_session, group, "Karl Beispiel", READ)
    meeting = make_committee_meeting(db_session, group, date(2027, 5, 12))
    first, second = (
        make_committee_section(db_session, group, meeting, name) for name in ("Berichte", "Feste")
    )
    set_attendance(
        db_session, group, meeting, Person(membership.id), status=AttendanceStatus.EXPECTED
    )
    set_attendance(
        db_session, group, meeting, Person(membership.id), status=AttendanceStatus.PRESENT
    )
    guest = set_attendance(
        db_session, group, meeting, Person(name="Gast Muster"), status=AttendanceStatus.GUEST
    )
    entry = set_attendance(
        db_session, group, meeting, Person(leaving.id), status=AttendanceStatus.EXCUSED
    )
    remove_attendance(db_session, entry)
    order_meeting(
        db_session, group, meeting, sections=[second.id, first.id], can_confidential=False
    )
    db_session.commit()
    path = f"{COMMITTEE}/meetings/{meeting.id}"
    log_in(client, reader, settings)

    assert lines(client, path) == [
        "Neue Reihenfolge: Feste, Berichte",
        "Karl Beispiel: Entschuldigt → –",
        "Karl Beispiel: – → Entschuldigt",
        "Gast Muster: – → Gast",
        "Erika Muster: Erwartet → Anwesend",
        "Erika Muster: – → Erwartet",
    ]
    english = lines(client, path, "en")
    assert english[0] == "New order: Feste, Berichte"
    assert english[4] == "Erika Muster: Expected → Present"

    db_session.delete(leaving)
    remove_attendance(db_session, guest)
    db_session.commit()
    after = lines(client, path)
    assert after[0] == f"{GONE}: Gast → –"
    assert after[2:5] == [f"{GONE}: Entschuldigt → –", f"{GONE}: – → Entschuldigt"] + [
        f"{GONE}: – → Gast"
    ]
    assert "Karl" not in str(after) and "Gast Muster" not in str(after)
    assert gone.display_name == "Karl Beispiel"


def test_a_general_meeting_names_nobody(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Its page only counts heads, so the history names no one either."""
    reader, membership = with_permissions(db_session, group, "Erika Muster", READ)
    meeting = make_committee_meeting(db_session, group, date(2027, 5, 12))
    meeting.kind = MeetingKind.GENERAL_ASSEMBLY
    set_attendance(
        db_session, group, meeting, Person(membership.id), status=AttendanceStatus.PRESENT
    )
    db_session.commit()
    log_in(client, reader, settings)
    assert lines(client, f"{COMMITTEE}/meetings/{meeting.id}") == ["Teilnahme: – → Anwesend"]


def test_a_rubric_names_who_was_and_is_responsible(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Names before and after, somebody who left the group only as such."""
    user, own = with_permissions(db_session, group, "Erika Muster", READ, TEMPLATES)
    _, leaving = with_permissions(db_session, group, "Karl Beispiel", READ)
    rubric = make_rubric(db_session, group, "Finanzen")
    set_rubric_responsibles(db_session, group, rubric, [leaving.id])
    set_rubric_responsibles(db_session, group, rubric, [own.id, leaving.id])
    set_rubric_responsibles(db_session, group, rubric, [own.id])
    db_session.commit()
    path = f"{COMMITTEE}/rubrics/{rubric.id}"
    log_in(client, user, settings)
    assert lines(client, path) == [
        "Zuständig: Erika Muster, Karl Beispiel → Erika Muster",
        "Zuständig: Karl Beispiel → Erika Muster, Karl Beispiel",
        "Zuständig: – → Karl Beispiel",
    ]
    db_session.delete(leaving)
    db_session.commit()
    assert lines(client, path)[2] == f"Zuständig: – → {GONE}"
    assert lines(client, path, "en")[2] == "Responsible: – → person no longer listed"


def test_seat_and_office_name_their_choices(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """How a seat came about, how an office is filled and yes or no; the API keeps the keys."""
    user, _ = with_permissions(db_session, group, "Erika Muster", READ, TEMPLATES)
    log_in(client, user, settings)
    person = Person(name="Anna Beispiel")
    seat = create_seat(db_session, group, SeatValues(person, kind=SeatKind.ELECTED))
    update_seat(db_session, group, seat, SeatValues(person, kind=SeatKind.ACTING))
    office = CommitteeOffice(group_id=group.id, name="Kasse", position=0)
    office.appointment = OfficeAppointment.ELECTED
    db_session.add(office)
    db_session.flush()
    changes = {"appointment": ["elected", "appointed"], "is_chair": [False, True]}
    record_event(
        db_session,
        group_id=group.id,
        kind=OFFICE_KIND,
        object_id=office.id,
        event="updated",
        data={"changes": changes},
    )
    db_session.commit()
    seat_lines = lines(client, f"{COMMITTEE}/seats/{seat.id}")
    assert "Art der Besetzung: gewählt → kommissarisch" in seat_lines
    path = f"{COMMITTEE}/offices/{office.id}"
    assert lines(client, path) == ["Vorsitz: Nein → Ja", "Besetzung durch: Wahl → Bestellung"]
    assert lines(client, path, "en")[0] == "Chair: No → Yes"
    event = db_session.query(ObjectEvent).filter_by(kind=OFFICE_KIND, event="updated").one()
    assert event_out(OFFICE_HISTORY_KIND, event, True).data == {"changes": changes}


def test_an_item_names_group_day_and_reason(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Moved from and to, retired when and why, and taken back; the API stays as it was."""
    youth = make_group(db_session, "jugend", "Jugend", account=group.account)
    youth.enabled_modules = [*youth.enabled_modules, "inventar"]
    user = make_user(db_session, "Erika Muster")
    for each in (group, youth):
        add_member(db_session, each, user, Role.EDITOR, extra_roles=("inventar",))
    item = make_inventory_item(db_session, youth)
    db_session.commit()
    move_item(db_session, youth, item, group)
    db_session.commit()
    retire_item(db_session, item, date(2027, 3, 12), "<b>verkauft</b>")
    db_session.commit()
    restore_item(db_session, item)
    db_session.commit()
    retire_item(db_session, item, date(2027, 4, 1), missing_reason(date(2027, 4, 1)))
    db_session.commit()
    path = f"/g/beispiel/inventory/instruments/{item.id}"
    log_in(client, user, settings)

    assert lines(client, path) == [
        "Ausgesondert am: 01.04.2027",
        "Grund: Bei der Inventur am 01.04.2027 nicht gefunden",
        "Ausgesondert am: 12.03.2027",
        "Ausgesondert am: 12.03.2027",
        "Grund: &lt;b&gt;verkauft&lt;/b&gt;",
        "Gruppe: Jugend → Beispielstadt",
    ]
    assert lines(client, path, "en")[-1] == "Group: Jugend → Beispielstadt"
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    api_member(db_session, group, Role.EDITOR)
    db_session.commit()
    answer = client.get(
        f"/api/v1/g/beispiel/inventory/items/{item.id}/events?event=moved",
        headers=bearer(idp.token()),
    )
    assert answer.status_code == 200
    moved = [each["data"] for each in answer.json()["items"] if each["event"] == "moved"]
    assert moved == [{"from": "Jugend", "to": "Beispielstadt"}]


def test_entry_and_receipt_name_what_they_were_entered_with(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Amount and text of an entry, the amount the bank showed, the file of a receipt."""
    books = make_books(db_session, settings)
    log_in(client, join(books, "Kim Kasse", "kassier"), settings)
    entry, document = books.draft("1250.50", text="Neue Noten"), books.document("rechnung.pdf")
    record_event(
        db_session,
        group_id=books.group.id,
        kind=ENTRY_KIND,
        object_id=entry.id,
        event="bank_matched",
        data={"amount": "1250.50"},
    )
    db_session.commit()
    path = f"{BOOKS}/entries/{entry.id}"
    assert lines(client, path) == [
        "Betrag: 1250,50 €",
        "Betrag: 1250,50 €",
        "Buchungstext: Neue Noten",
    ]
    assert lines(client, path, "en")[0] == "Amount: €1,250.50"
    assert lines(client, f"{BOOKS}/documents/{document.id}") == ["Dateiname: rechnung.pdf"]


def test_a_claim_names_amounts_and_the_member_but_no_bank_data(
    client: TestClient, settings: Settings, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each step has its amount; who gets the money shows as long as the claim names them."""
    books = make_expense_books(db_session, settings, monkeypatch)
    anna = join(books, "Anna Beispiel")
    kim, second = join(books, "Kim Kasse", "kassier"), join(books, "Toni Muster", "kassier")
    ask_twice_from(books, "20.00")
    claim = approve(books, hand_in(books, anna, "25.00", by=kim), kim)
    expenses.approve_second(db_session, books.group.account_id, claim.id, second)
    record_event(
        db_session,
        group_id=books.group.id,
        kind="buchhaltung.expense",
        object_id=claim.id,
        event="reimbursed",
        data={"number": claim.label, "amount": "25.00"},
    )
    db_session.commit()
    path = f"{BOOKS}/expenses/{claim.id}"
    log_in(client, kim, settings)

    found = lines(client, path)
    assert found[:3] == ["Betrag: 25,00 €"] * 3
    assert found[3].startswith("Sachkonto: ")
    assert found[-2:] == ["Betrag: 25,00 €", "Mitglied: Anna Beispiel"]
    page = client.get(f"{path}/history?per_page=100", headers=HTMX).text
    assert MEMBER_IBAN not in page and MEMBER_IBAN[-4:] not in without_ids(page)

    claim.member_name = "Anna Neu"
    anna.display_name = "Anna Neu"
    db_session.commit()
    assert lines(client, path)[-1] == f"Mitglied: {GONE}"


ODD: tuple[Any, ...] = (None, 5, 10**400, "Geheim", True, ["Geheim"], [["Geheim"], 1], {"a": 1})


@pytest.mark.parametrize("value", ODD, ids=range(len(ODD)))
def test_details_in_an_odd_form_break_nothing(
    client: TestClient, settings: Settings, db_session: Session, value: Any
) -> None:
    """An archive may bring any details; the page still opens and shows no name from them."""
    books = make_books(db_session, settings)
    group = books.group
    group.enabled_modules = [*group.enabled_modules, "ausschuss", "inventar"]
    kim = join(books, "Kim Kasse", "kassier", "inventar", "committee")
    entry, document = books.draft(), books.document()
    meeting = make_committee_meeting(db_session, group, date(2027, 5, 12))
    item = make_inventory_item(db_session, group)
    names = ("person", "status", "sections", "from", "to", "on", "reason", "amount", "text")
    targets: list[tuple[str, uuid.UUID, str, tuple[str, ...]]] = [
        (MEETING_KIND, meeting.id, f"{COMMITTEE}/meetings", ("attendance", "ordered")),
        (ITEM_KIND, item.id, "/g/beispiel/inventory/instruments", ("moved", "retired", "restored")),
        (ENTRY_KIND, entry.id, f"{BOOKS}/entries", ("created", "deleted", "bank_matched")),
        (DOCUMENT_KIND, document.id, f"{BOOKS}/documents", ("created", "deleted")),
    ]
    for kind, object_id, _, events in targets:
        for event in events:
            record_event(
                db_session,
                group_id=group.id,
                kind=kind,
                object_id=object_id,
                event=event,
                data=dict.fromkeys((*names, "filename"), value),
            )
    db_session.commit()
    log_in(client, kim, settings)
    for kind, object_id, base, _ in targets:
        found = lines(client, f"{base}/{object_id}")
        if kind == MEETING_KIND:
            # The oldest line is the attendance; "ordered" may name a section of that name
            assert found[-1].startswith(f"{GONE}: ") and "Geheim" not in found[-1]
