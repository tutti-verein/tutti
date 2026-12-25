# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for reports of damage and loss by members under "Meine Ausrüstung" (#425).

A member with ``inventar.eigene`` reports damage or loss of an item issued to them, on the page
and through the API, with a text and optionally a photo. The report becomes an open repair of the
primary group of the item with the reporting membership; the photo is an attachment without EXIF
and never the cover, also not when the cover is removed. The member sees their own text and the
status of their reports but no work, costs, company or notes; those who look after the inventory
see the report on the page "Wartung", at the item and in the API, with the name of the member,
but only the partner group when a partner group issued the item, also in the history. Other
members' and returned items, outsiders and an app admin without membership get 404, a read-only
account 403. Limits per item and per day stop a member flooding the inventory. Groups and people
are invented (Beispielstadt).
"""

import io
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_inventory_item, make_user
from tests.helpers import log_in
from tests.test_inventar_mine import join_with_own, second_group
from tests.test_inventar_pages import member_with
from tests.test_links import own_app
from tutti.clock import today
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.loans.service import record_loan
from tutti.models import (
    AccountState,
    AttachmentKind,
    Group,
    InventoryAttachment,
    InventoryItem,
    InventoryMaintenance,
    MaintenanceKind,
    MaintenanceStatus,
    Membership,
    ObjectEvent,
    ReportKind,
    Role,
    ShareLevel,
    User,
)
from tutti.modules.inventar import damage
from tutti.modules.inventar.access import ISSUE, OWN, READ, WRITE
from tutti.modules.inventar.attachment_storage import file_key
from tutti.modules.inventar.attachments import (
    AttachmentError,
    add_attachment,
    delete_attachment,
    set_cover,
    set_maintenance,
)
from tutti.modules.inventar.damage import MAX_OPEN_REPORTS, ReportLimitError
from tutti.modules.inventar.maintenance import reporter_of
from tutti.modules.inventar.service import ITEM_LOAN_KIND
from tutti.modules.inventar.sharing import set_grant
from tutti.ratelimit import DEFAULT_LIMITS, Limit

WEB = "/g/beispiel/inventory"
MINE = f"{WEB}/mine"
API = "/api/v1/g/beispiel/inventory"
TEXT = "Delle im Schallbecher nach der Probe"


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
    """Creates the group ``beispiel`` with the inventory switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def holder(db_session: Session, group: Group) -> User:
    """Creates a member whose only permission is ``inventar.eigene``.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    return member_with(db_session, group, [OWN], "Erika Eigene")


@pytest.fixture
def keeper(db_session: Session, group: Group) -> User:
    """Creates an Inventarwart who reads, writes and issues.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    return member_with(db_session, group, [READ, WRITE, ISSUE], "Ines Inventar")


@pytest.fixture
def tuba(db_session: Session, group: Group) -> InventoryItem:
    """Creates a tuba of the group.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The item.
    """
    return make_inventory_item(db_session, group, "Tuba", number="BL-0001")


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


def membership_of(db: Session, group: Group, user: User) -> Membership:
    """Loads the membership of a user in a group.

    :param db: Database session.
    :param group: The group.
    :param user: The user.
    :return: The membership.
    """
    return db.scalars(
        select(Membership).where(Membership.group_id == group.id, Membership.user_id == user.id)
    ).one()


def issue(
    db: Session, group: Group, item: InventoryItem, user: User, returned_on: date | None = None
) -> None:
    """Issues an item to a member of the group.

    :param db: Database session, committed at the end.
    :param group: Group that issues.
    :param item: The item.
    :param user: Member who gets it.
    :param returned_on: Day of return, ``None`` keeps the loan open.
    """
    record_loan(
        db,
        group_id=group.id,
        kind=ITEM_LOAN_KIND,
        object_id=item.id,
        recipient=user.display_name,
        membership_id=membership_of(db, group, user).id,
        issued_on=today() - timedelta(days=10),
        returned_on=returned_on,
    )
    db.commit()


def jpeg_with_gps() -> bytes:
    """Draws a small JPEG that carries a GPS position in its EXIF data.

    :return: The JPEG bytes.
    """
    exif = Image.Exif()
    exif.get_ifd(0x8825)[1] = "N"  # GPSLatitudeRef
    exif.get_ifd(0x8825)[2] = (52.0, 31.0, 12.0)
    buffer = io.BytesIO()
    Image.new("RGB", (80, 40), "red").save(buffer, "JPEG", exif=exif)
    return buffer.getvalue()


def reports(db: Session, item: InventoryItem) -> list[InventoryMaintenance]:
    """Loads the records members reported about an item.

    :param db: Database session.
    :param item: The item.
    :return: Records with a report kind.
    """
    db.expire_all()
    return list(
        db.scalars(
            select(InventoryMaintenance).where(
                InventoryMaintenance.item_id == item.id,
                InventoryMaintenance.report_kind.is_not(None),
            )
        )
    )


# --- web --------------------------------------------------------------------------------------


def test_member_reports_damage_without_photo_and_sees_its_status(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    holder: User,
    tuba: InventoryItem,
) -> None:
    """The report becomes an open repair of the group; page and list show it as open."""
    issue(db_session, group, tuba, holder)
    log_in(client, holder, settings)

    response = client.post(
        f"{MINE}/{tuba.id}/report",
        data={"report_kind": "damage", "description": TEXT},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"{MINE}/{tuba.id}#meldungen"
    [record] = reports(db_session, tuba)
    assert record.group_id == group.id
    assert record.kind == MaintenanceKind.REPAIR
    assert record.status == MaintenanceStatus.OPEN
    assert record.report_kind == ReportKind.DAMAGE
    assert record.description == TEXT
    assert record.reported_on == today()
    assert record.reported_by_membership_id == membership_of(db_session, group, holder).id
    page = client.get(f"{MINE}/{tuba.id}")
    assert TEXT in page.text
    assert "Offen" in page.text
    assert "Schaden gemeldet" in client.get(MINE).text
    assert db_session.scalars(select(InventoryAttachment)).all() == []


def test_member_reports_loss_with_photo_stored_without_exif_and_not_as_cover(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    holder: User,
    tuba: InventoryItem,
) -> None:
    """The photo is an attachment of the item linked to the report, without its GPS data."""
    issue(db_session, group, tuba, holder)
    log_in(client, holder, settings)

    response = client.post(
        f"{MINE}/{tuba.id}/report",
        data={"report_kind": "loss", "description": "Nach dem Umzug nicht mehr da"},
        files={"photo": ("verlust.jpg", jpeg_with_gps(), "image/jpeg")},
        follow_redirects=False,
    )

    assert response.status_code == 303
    [record] = reports(db_session, tuba)
    assert record.report_kind == ReportKind.LOSS
    [photo] = db_session.scalars(select(InventoryAttachment)).all()
    assert photo.kind == AttachmentKind.PHOTO
    assert photo.item_id == tuba.id
    assert photo.maintenance_id == record.id
    assert not photo.is_cover
    with file_store(settings).local_path(file_key(photo)) as path:
        stored = Image.open(path)
        assert not stored.getexif().get_ifd(0x8825)


def test_empty_text_and_a_pdf_as_photo_store_nothing(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    holder: User,
    tuba: InventoryItem,
) -> None:
    """A refused report shows the message at the form (422) and leaves no record or file."""
    issue(db_session, group, tuba, holder)
    log_in(client, holder, settings)

    empty = client.post(f"{MINE}/{tuba.id}/report", data={"report_kind": "damage"})
    too_long = client.post(
        f"{MINE}/{tuba.id}/report", data={"report_kind": "damage", "description": "x" * 501}
    )
    pdf = client.post(
        f"{MINE}/{tuba.id}/report",
        data={"report_kind": "damage", "description": TEXT},
        files={"photo": ("schaden.pdf", b"%PDF-1.4 kaputt", "application/pdf")},
    )
    unknown = client.post(
        f"{MINE}/{tuba.id}/report", data={"report_kind": "theft", "description": TEXT}
    )

    assert [r.status_code for r in (empty, too_long, pdf, unknown)] == [422, 422, 422, 422]
    assert "Bitte beschreiben" in empty.text
    assert "höchstens 500 Zeichen" in too_long.text
    assert "Bitte Schaden oder Verlust wählen." in unknown.text
    assert TEXT in pdf.text
    # The closing tag tells the hint from the text ``base.html`` hands to its script
    again = "Die Datei musst du noch einmal auswählen.</p>"
    assert [again in r.text for r in (empty, pdf)] == [False, False]
    lost = client.post(
        f"{MINE}/{tuba.id}/report",
        data={"report_kind": "damage"},
        files={"photo": ("delle.jpg", jpeg_with_gps(), "image/jpeg")},
    )
    assert lost.status_code == 422 and again in lost.text
    assert reports(db_session, tuba) == []
    assert db_session.scalars(select(InventoryAttachment)).all() == []


def test_item_of_another_member_and_returned_item_are_404(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    holder: User,
    tuba: InventoryItem,
) -> None:
    """Only the member the item is issued to reports it, and only while it is issued."""
    other = member_with(db_session, group, [OWN], "Otto Anderer")
    issue(db_session, group, tuba, other)
    horn = make_inventory_item(db_session, group, "Tenorhorn")
    issue(db_session, group, horn, holder, returned_on=today())
    log_in(client, holder, settings)

    codes = []
    for item in (tuba, horn):
        codes.append(
            client.post(
                f"{MINE}/{item.id}/report", data={"report_kind": "damage", "description": TEXT}
            ).status_code
        )
        codes.append(
            client.post(
                f"{API}/mine/{item.id}/reports",
                data={"kind": "damage", "description": TEXT},
                headers=auth(idp, holder),
            ).status_code
        )

    assert codes == [404, 404, 404, 404]
    assert reports(db_session, tuba) == reports(db_session, horn) == []


def test_non_member_and_app_admin_without_membership_get_404(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    holder: User,
    tuba: InventoryItem,
) -> None:
    """Outsiders and an app admin outside the group cannot report, on the page or the API."""
    issue(db_session, group, tuba, holder)
    outsider = make_user(db_session, "Fritz Fremd")
    admin = make_user(db_session, "Anna Admin", is_admin=True)

    codes = []
    for user in (outsider, admin):
        log_in(client, user, settings)
        codes.append(
            client.post(
                f"{MINE}/{tuba.id}/report", data={"report_kind": "damage", "description": TEXT}
            ).status_code
        )
        codes.append(
            client.post(
                f"{API}/mine/{tuba.id}/reports",
                data={"kind": "damage", "description": TEXT},
                headers=auth(idp, user),
            ).status_code
        )

    assert codes == [404, 404, 404, 404]
    assert reports(db_session, tuba) == []


def test_member_without_eigene_gets_403(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    tuba: InventoryItem,
) -> None:
    """A plain member without ``inventar.eigene`` may not report, even about an item they have."""
    plain = make_user(db_session, "Max Mitglied")
    add_member(db_session, group, plain, Role.MEMBER, extra_roles=())
    issue(db_session, group, tuba, plain)
    log_in(client, plain, settings)

    web = client.post(
        f"{MINE}/{tuba.id}/report", data={"report_kind": "damage", "description": TEXT}
    )
    api = client.post(
        f"{API}/mine/{tuba.id}/reports",
        data={"kind": "damage", "description": TEXT},
        headers=auth(idp, plain),
    )

    assert (web.status_code, api.status_code) == (403, 403)


def test_read_only_account_cannot_report(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    holder: User,
    tuba: InventoryItem,
) -> None:
    """A read-only account answers 403 and stores nothing."""
    issue(db_session, group, tuba, holder)
    group.account.state = AccountState.READ_ONLY
    db_session.commit()
    log_in(client, holder, settings)

    web = client.post(
        f"{MINE}/{tuba.id}/report", data={"report_kind": "damage", "description": TEXT}
    )
    api = client.post(
        f"{API}/mine/{tuba.id}/reports",
        data={"kind": "damage", "description": TEXT},
        headers=auth(idp, holder),
    )

    assert (web.status_code, api.status_code) == (403, 403)
    assert reports(db_session, tuba) == []


def test_member_sees_the_status_but_no_costs_company_or_notes(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    holder: User,
    keeper: User,
    tuba: InventoryItem,
) -> None:
    """What the Inventarwart adds to the record stays with those who look after the inventory."""
    issue(db_session, group, tuba, holder)
    log_in(client, holder, settings)
    client.post(f"{MINE}/{tuba.id}/report", data={"report_kind": "damage", "description": TEXT})
    [record] = reports(db_session, tuba)
    record.status = MaintenanceStatus.IN_PROGRESS
    # "Arbeit" of the form: the Inventarwart writes workshop and costs into it
    record.description = "Werkstatt Becherbeule, Kostenvoranschlag 120 Euro"
    record.provider = "Musikhaus Muster"
    record.cost = Decimal("123.45")
    record.note = "Interne Notiz des Inventarwarts"
    record.result = "Becher ausgebeult"
    db_session.commit()

    page = client.get(f"{MINE}/{tuba.id}")
    [entry] = client.get(f"{API}/mine", headers=auth(idp, holder)).json()

    assert "In Bearbeitung" in page.text
    assert TEXT in page.text
    for hidden in (
        "Musikhaus Muster",
        "123,45",
        "Interne Notiz",
        "Becher ausgebeult",
        "Werkstatt Becherbeule",
    ):
        assert hidden not in page.text
    [sent] = entry["reports"]
    assert sent["status"] == "in_progress"
    assert sent["status_label"] == "In Bearbeitung"
    assert sent["kind"] == "damage"
    assert sent["description"] == TEXT
    assert set(sent) == {
        "id",
        "kind",
        "kind_label",
        "description",
        "reported_on",
        "status",
        "status_label",
        "done_on",
    }


def test_keeper_sees_the_report_on_the_maintenance_page_and_at_the_item(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    holder: User,
    keeper: User,
    tuba: InventoryItem,
) -> None:
    """The page "Wartung", the item and the API name the member who reported it."""
    issue(db_session, group, tuba, holder)
    log_in(client, holder, settings)
    client.post(f"{MINE}/{tuba.id}/report", data={"report_kind": "damage", "description": TEXT})
    [record] = reports(db_session, tuba)
    log_in(client, keeper, settings)

    overview = client.get(f"{WEB}/maintenance")
    detail = client.get(f"{WEB}/instruments/{tuba.id}")
    form = client.get(f"{WEB}/instruments/{tuba.id}/maintenance/{record.id}")
    [out] = client.get(f"{API}/items/{tuba.id}/maintenance", headers=auth(idp, keeper)).json()[
        "items"
    ]

    assert overview.status_code == 200
    assert 'id="reports-heading"' in overview.text
    assert TEXT in overview.text
    assert "von Erika Eigene" in overview.text
    assert f"{WEB}/instruments/{tuba.id}/maintenance/{record.id}" in overview.text
    assert "Schaden gemeldet" in detail.text
    assert "von Erika Eigene" in detail.text
    assert "Erika Eigene" in form.text
    assert out["report"] == "damage"
    assert out["reported_by"] == "Erika Eigene"
    assert out["reported_by_group"] is None
    assert out["report_text"] == TEXT
    assert TEXT in form.text


def test_maintenance_page_lists_only_open_reports(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    holder: User,
    keeper: User,
    tuba: InventoryItem,
) -> None:
    """A report that is dealt with leaves the list; the item keeps it in its records."""
    issue(db_session, group, tuba, holder)
    log_in(client, holder, settings)
    client.post(f"{MINE}/{tuba.id}/report", data={"report_kind": "damage", "description": TEXT})
    [record] = reports(db_session, tuba)
    record.status = MaintenanceStatus.DONE
    record.done_on = today()
    db_session.commit()
    log_in(client, keeper, settings)

    overview = client.get(f"{WEB}/maintenance")

    assert 'id="reports-heading"' not in overview.text
    assert TEXT in client.get(f"{WEB}/instruments/{tuba.id}").text


def test_history_records_the_report_with_the_member(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    holder: User,
    tuba: InventoryItem,
) -> None:
    """The item's history gets the event ``damage_reported`` with kind and member."""
    issue(db_session, group, tuba, holder)
    log_in(client, holder, settings)

    client.post(f"{MINE}/{tuba.id}/report", data={"report_kind": "loss", "description": TEXT})

    [event] = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.object_id == tuba.id, ObjectEvent.event == "damage_reported"
        )
    ).all()
    assert event.group_id == group.id
    assert event.actor_name == "Erika Eigene"
    assert event.data["report"] == "loss"  # the key, the page names it (#581)
    assert event.data["reported_by"] == "Erika Eigene"
    assert event.data["description"] == TEXT
    assert event.data["kind"] == "repair"
    assert event.data["status"] == "open"
    assert "lending_group" not in event.data
    assert (
        db_session.scalars(
            select(ObjectEvent).where(
                ObjectEvent.object_id == tuba.id, ObjectEvent.event == "maintenance_added"
            )
        ).all()
        == []
    )


def test_report_about_an_item_a_partner_group_issued_goes_to_the_owner_without_the_name(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    holder: User,
    keeper: User,
) -> None:
    """The repair belongs to the primary group, which learns the partner group but not the member.

    The member reports in the group that issued the item and sees the status there.
    """
    youth = second_group(db_session, group, "jugend", "Jugendkapelle Beispielstadt")
    join_with_own(db_session, youth, holder)
    trumpet = make_inventory_item(db_session, group, "Geteilte Trompete", number="IN-0042")
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    db_session.commit()
    issue(db_session, youth, trumpet, holder)
    log_in(client, holder, settings)
    before = set(db_session.scalars(select(ObjectEvent.id)))

    owner_path = client.post(
        f"{MINE}/{trumpet.id}/report", data={"report_kind": "damage", "description": TEXT}
    )
    response = client.post(
        f"/g/jugend/inventory/mine/{trumpet.id}/report",
        data={"report_kind": "damage", "description": TEXT},
        files={"photo": ("delle.jpg", jpeg_with_gps(), "image/jpeg")},
        follow_redirects=False,
    )

    assert owner_path.status_code == 404
    assert response.status_code == 303
    [record] = reports(db_session, trumpet)
    assert record.group_id == group.id
    assert record.reported_by_membership_id == membership_of(db_session, youth, holder).id
    reporter = reporter_of(record)
    assert reporter is not None
    assert (reporter.name, reporter.group_name) == (None, "Jugendkapelle Beispielstadt")
    event = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.object_id == trumpet.id, ObjectEvent.event == "damage_reported"
        )
    ).one()
    assert event.group_id == group.id
    assert event.data["lending_group"] == "Jugendkapelle Beispielstadt"
    assert "reported_by" not in event.data
    # No event of the owner group names the member, not even as actor
    db_session.expire_all()
    new_events = [
        found
        for found in db_session.scalars(select(ObjectEvent).where(ObjectEvent.group_id == group.id))
        if found.id not in before
    ]
    assert new_events
    for found in new_events:
        assert (found.actor_id, found.actor_name) == (None, None), found.event
        assert "Erika Eigene" not in str(found.data)
    [photo] = db_session.scalars(select(InventoryAttachment)).all()
    assert photo.maintenance_id == record.id
    own_page = client.get(f"/g/jugend/inventory/mine/{trumpet.id}")
    assert TEXT in own_page.text
    assert "Offen" in own_page.text

    log_in(client, keeper, settings)
    overview = client.get(f"{WEB}/maintenance")
    [out] = client.get(f"{API}/items/{trumpet.id}/maintenance", headers=auth(idp, keeper)).json()[
        "items"
    ]
    assert "ein Mitglied von Jugendkapelle Beispielstadt" in overview.text
    assert "Erika Eigene" not in overview.text
    assert out["reported_by"] is None
    assert out["reported_by_group"] == "Jugendkapelle Beispielstadt"


def test_report_shows_a_member_who_left_without_a_name(
    db_session: Session, group: Group, holder: User, tuba: InventoryItem
) -> None:
    """When the membership is gone, the record stays a member's report without a name."""
    issue(db_session, group, tuba, holder)
    record = InventoryMaintenance(
        group_id=group.id,
        item_id=tuba.id,
        kind=MaintenanceKind.REPAIR,
        status=MaintenanceStatus.OPEN,
        description=TEXT,
        reported_on=today(),
        report_kind=ReportKind.DAMAGE,
        report_text=TEXT,
        reported_by_membership_id=membership_of(db_session, group, holder).id,
    )
    db_session.add(record)
    db_session.commit()

    db_session.delete(membership_of(db_session, group, holder))
    db_session.commit()
    db_session.refresh(record)

    assert record.reported_by_membership_id is None
    assert record.report_kind == ReportKind.DAMAGE
    reporter = reporter_of(record)
    assert reporter is not None
    assert reporter.text == "ein Mitglied"


# --- API --------------------------------------------------------------------------------------


def test_api_reports_with_and_without_photo(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    holder: User,
    tuba: InventoryItem,
) -> None:
    """The app reports like the page; the answer and the list show the member's view."""
    issue(db_session, group, tuba, holder)
    headers = auth(idp, holder)

    plain = client.post(
        f"{API}/mine/{tuba.id}/reports",
        data={"kind": "damage", "description": TEXT},
        headers=headers,
    )
    with_photo = client.post(
        f"{API}/mine/{tuba.id}/reports",
        data={"kind": "loss", "description": "Mundstück verloren"},
        files={"photo": ("mundstueck.jpg", jpeg_with_gps(), "image/jpeg")},
        headers=headers,
    )

    assert (plain.status_code, with_photo.status_code) == (201, 201)
    assert plain.json()["kind"] == "damage"
    assert plain.json()["kind_label"] == "Schaden"
    assert plain.json()["status"] == "open"
    assert with_photo.json()["kind_label"] == "Verlust"
    records = {record.id: record for record in reports(db_session, tuba)}
    assert len(records) == 2
    [photo] = db_session.scalars(select(InventoryAttachment)).all()
    assert str(photo.maintenance_id) == with_photo.json()["id"]
    [entry] = client.get(f"{API}/mine", headers=headers).json()
    assert {sent["id"] for sent in entry["reports"]} == {str(record_id) for record_id in records}


def test_api_refuses_empty_text_and_unknown_kind_with_422(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    holder: User,
    tuba: InventoryItem,
) -> None:
    """Blank text, an unknown kind and a document as photo store nothing."""
    issue(db_session, group, tuba, holder)
    headers = auth(idp, holder)

    url = f"{API}/mine/{tuba.id}/reports"
    blank = client.post(url, data={"kind": "damage", "description": "  "}, headers=headers)
    unknown = client.post(url, data={"kind": "theft", "description": TEXT}, headers=headers)
    pdf = client.post(
        f"{API}/mine/{tuba.id}/reports",
        data={"kind": "damage", "description": TEXT},
        files={"photo": ("schaden.pdf", b"%PDF-1.4 kaputt", "application/pdf")},
        headers=headers,
    )

    assert [r.status_code for r in (blank, unknown, pdf)] == [422, 422, 422]
    assert reports(db_session, tuba) == []


def test_reports_are_rate_limited(
    settings: Settings, db_session: Session, group: Group, holder: User, tuba: InventoryItem
) -> None:
    """With ``reports=1/60`` the second report of a user answers 429."""
    issue(db_session, group, tuba, holder)
    application = own_app(
        settings, db_session, FakeIdp(), rate_limits_enabled=True, rate_limits="reports=1/60"
    )

    with TestClient(application) as limited:
        log_in(limited, holder, settings)
        answers = [
            limited.post(
                f"{MINE}/{tuba.id}/report",
                data={"report_kind": "damage", "description": TEXT},
                follow_redirects=False,
            ).status_code
            for _ in range(2)
        ]

    assert answers == [303, 429]
    assert DEFAULT_LIMITS["reports"] == Limit(10, 86400)


# --- limits per item ----------------------------------------------------------------------------


def test_fourth_open_report_about_an_item_is_refused_at_the_field(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    holder: User,
    tuba: InventoryItem,
) -> None:
    """Three open reports per item and member; the page names it at the text, the API 409s."""
    issue(db_session, group, tuba, holder)
    log_in(client, holder, settings)
    for number in range(MAX_OPEN_REPORTS):
        client.post(
            f"{MINE}/{tuba.id}/report",
            data={"report_kind": "damage", "description": f"Delle {number}"},
        )

    page = client.post(
        f"{MINE}/{tuba.id}/report", data={"report_kind": "damage", "description": TEXT}
    )
    api = client.post(
        f"{API}/mine/{tuba.id}/reports",
        data={"kind": "damage", "description": TEXT},
        headers=auth(idp, holder),
    )

    assert page.status_code == 422
    assert 'id="description-error"' in page.text
    assert 'aria-describedby="report_description_help description-error"' in page.text
    assert "schon 3 Meldungen von dir offen" in page.text
    assert api.status_code == 409
    assert api.json()["detail"]["code"] == "too_many_reports"
    assert len(reports(db_session, tuba)) == MAX_OPEN_REPORTS


def test_a_report_dealt_with_frees_its_place(
    settings: Settings, db_session: Session, group: Group, holder: User, tuba: InventoryItem
) -> None:
    """Only open reports count: once one is done, the member may report again."""
    membership = membership_of(db_session, group, holder)
    for number in range(MAX_OPEN_REPORTS):
        damage.report(db_session, settings, tuba, membership, ReportKind.DAMAGE, f"Delle {number}")
    with pytest.raises(ReportLimitError):
        damage.report(db_session, settings, tuba, membership, ReportKind.DAMAGE, TEXT)
    first = reports(db_session, tuba)[0]
    first.status = MaintenanceStatus.DONE
    first.done_on = today()
    db_session.flush()

    damage.report(db_session, settings, tuba, membership, ReportKind.LOSS, TEXT)

    assert len(reports(db_session, tuba)) == MAX_OPEN_REPORTS + 1


def test_photos_of_reports_per_item_are_limited(
    monkeypatch: pytest.MonkeyPatch,
    settings: Settings,
    db_session: Session,
    group: Group,
    holder: User,
    keeper: User,
    tuba: InventoryItem,
) -> None:
    """Over the limit a report with photo is refused at the photo; without photo it goes."""
    monkeypatch.setattr(damage, "MAX_REPORT_PHOTOS", 1)
    holder_membership = membership_of(db_session, group, holder)
    keeper_membership = membership_of(db_session, group, keeper)
    damage.report(
        db_session,
        settings,
        tuba,
        holder_membership,
        ReportKind.DAMAGE,
        TEXT,
        photo=jpeg_with_gps(),
        filename="eins.jpg",
    )

    with pytest.raises(ReportLimitError) as refused:
        damage.report(
            db_session,
            settings,
            tuba,
            keeper_membership,
            ReportKind.DAMAGE,
            TEXT,
            photo=jpeg_with_gps(),
            filename="zwei.jpg",
        )
    damage.report(db_session, settings, tuba, keeper_membership, ReportKind.DAMAGE, TEXT)

    assert refused.value.field == "photo"
    assert len(db_session.scalars(select(InventoryAttachment)).all()) == 1
    assert len(reports(db_session, tuba)) == 2


# --- cover ---------------------------------------------------------------------------------------


def test_photo_of_a_report_never_becomes_the_cover(
    settings: Settings,
    db_session: Session,
    group: Group,
    holder: User,
    keeper: User,
    tuba: InventoryItem,
) -> None:
    """Removing the cover skips the report photo; it cannot be made the cover by hand either."""
    cover = add_attachment(
        db_session, settings, tuba, AttachmentKind.PHOTO, jpeg_with_gps(), "titel.jpg", user=keeper
    )
    damage.report(
        db_session,
        settings,
        tuba,
        membership_of(db_session, group, holder),
        ReportKind.DAMAGE,
        TEXT,
        user=holder,
        photo=jpeg_with_gps(),
        filename="schaden.jpg",
    )
    later = add_attachment(
        db_session, settings, tuba, AttachmentKind.PHOTO, jpeg_with_gps(), "spaeter.jpg"
    )
    shown = db_session.scalars(
        select(InventoryAttachment).where(InventoryAttachment.maintenance_id.is_not(None))
    ).one()
    assert cover.is_cover

    delete_attachment(db_session, settings, cover)
    db_session.expire_all()

    assert db_session.get(InventoryAttachment, later.id).is_cover
    assert not db_session.get(InventoryAttachment, shown.id).is_cover
    with pytest.raises(AttachmentError):
        set_cover(db_session, db_session.get(InventoryAttachment, shown.id))

    delete_attachment(db_session, settings, db_session.get(InventoryAttachment, later.id))
    db_session.expire_all()

    assert not db_session.get(InventoryAttachment, shown.id).is_cover


def test_cover_linked_to_a_report_hands_the_cover_on(
    settings: Settings, db_session: Session, group: Group, holder: User, tuba: InventoryItem
) -> None:
    """Linking the cover to a member's report makes the next photo the cover."""
    cover = add_attachment(
        db_session, settings, tuba, AttachmentKind.PHOTO, jpeg_with_gps(), "titel.jpg"
    )
    other = add_attachment(
        db_session, settings, tuba, AttachmentKind.PHOTO, jpeg_with_gps(), "zweites.jpg"
    )
    sent = damage.report(
        db_session,
        settings,
        tuba,
        membership_of(db_session, group, holder),
        ReportKind.DAMAGE,
        TEXT,
    )

    set_maintenance(db_session, cover, sent.id)
    db_session.expire_all()

    assert not db_session.get(InventoryAttachment, cover.id).is_cover
    assert db_session.get(InventoryAttachment, other.id).is_cover
