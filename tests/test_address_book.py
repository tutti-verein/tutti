# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the shared address book of a group (#1435): who gets in, the page, export and tools.

It belongs to no module: the committee and the bookkeeping open it, each with rights of its own.
How letters follow a changed entry is covered by ``test_ausschuss_letters.py``, the import of an
account by ``test_account_letters.py``. Clubs, people and addresses are invented.
"""

import re
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_group
from tests.test_ausschuss_letters import idp, member  # noqa: F401 - fixture
from tests.test_ausschuss_meeting_pages import sign_in
from tests.test_mcp_server import SUBJECT, call_tool, error_text, mcp_client, token
from tutti.address_book.disclosure import address_book_part
from tutti.config import Settings
from tutti.disclosure import Subject
from tutti.groups.core_tables import CORE_KEY, core_tables
from tutti.groups.module_export import _restrict_core, core_export_rights
from tutti.groups.roles import standard_permissions
from tutti.models import Address, Group

PAGE = "/g/beispiel/addresses"
API = "/api/v1/g/beispiel/addresses"
CLUB = {"name": "Brassband Musterhausen", "address": "Musterweg 1\n12345 Musterhausen"}
CASHIER = ("buchhaltung.lesen", "buchhaltung.buchen")
SECRETARY = ("ausschuss.lesen", "ausschuss.schreiben")


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the modules Ausschuss and Buchhaltung on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = [*group.enabled_modules, "ausschuss", "buchhaltung"]
    db_session.commit()
    return group


def modules_on(db: Session, group: Group, *keys: str) -> None:
    """Leaves only some modules switched on.

    :param db: Database session of the test.
    :param group: The group.
    :param keys: Module keys.
    """
    group.enabled_modules = list(keys)
    db.commit()


def entries(db: Session) -> int:
    """Counts the entries of all address books.

    :param db: Database session of the test.
    :return: The number.
    """
    return db.scalar(select(func.count()).select_from(Address)) or 0


# --- Who gets in ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("held", "reads", "writes"),
    [
        (CASHIER, True, True),
        (SECRETARY, True, True),
        (("ausschuss.lesen",), True, False),
        # Whoever only looks at the books or audits them needs no addresses
        (("buchhaltung.lesen",), False, False),
        # A right to write is worth nothing without the one to read
        (("ausschuss.schreiben",), False, False),
        (("noten.lesen",), False, False),
    ],
)
def test_rights_of_either_module_open_the_address_book(
    client: TestClient,
    db_session: Session,
    group: Group,
    idp: FakeIdp,  # noqa: F811
    held: tuple[str, ...],
    reads: bool,
    writes: bool,
) -> None:
    headers = member(db_session, group, idp, "person", *held)

    assert client.get(API, headers=headers).status_code == (200 if reads else 403)
    created = client.post(API, headers=headers, json=CLUB)
    assert created.status_code == (201 if writes else 403)
    assert entries(db_session) == int(writes)


def test_a_switched_off_module_opens_nothing(
    client: TestClient,
    db_session: Session,
    group: Group,
    idp: FakeIdp,  # noqa: F811
) -> None:
    """The book stays with the bookkeeping, its entries stay, and without both it is gone."""
    cashier = member(db_session, group, idp, "kasse", *CASHIER)
    secretary = member(db_session, group, idp, "schrift", *SECRETARY)
    assert client.post(API, headers=secretary, json=CLUB).status_code == 201

    modules_on(db_session, group, "noten", "buchhaltung")
    listed = client.get(API, headers=cashier).json()
    assert [each["name"] for each in listed["items"]] == [CLUB["name"]]
    assert client.get(API, headers=secretary).status_code == 403

    modules_on(db_session, group, "noten")
    for headers in (cashier, secretary):
        assert client.get(API, headers=headers).status_code == 404
        assert client.post(API, headers=headers, json=CLUB).status_code == 404
    assert entries(db_session) == 1


def test_entry_of_another_group_answers_404(
    client: TestClient,
    db_session: Session,
    group: Group,
    idp: FakeIdp,  # noqa: F811
) -> None:
    other = make_group(db_session, "fremd")
    other.enabled_modules = [*other.enabled_modules, "buchhaltung"]
    foreign = Address(group_id=other.id, name="Trachtenverein")
    db_session.add(foreign)
    db_session.commit()
    headers = member(db_session, group, idp, "kasse", *CASHIER)

    assert client.get("/api/v1/g/fremd/addresses", headers=headers).status_code == 404
    path = f"{API}/{foreign.id}"
    assert client.patch(path, headers=headers, json={"name": "Neu"}).status_code == 404
    assert client.delete(path, headers=headers).status_code == 404
    assert client.get(API, headers=headers).json()["items"] == []
    assert entries(db_session) == 1


# --- Page ----------------------------------------------------------------------------------------


def test_cashier_keeps_the_address_book_on_its_page(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Create, search, change, refuse and delete without any right of the committee."""
    sign_in(client, settings, db_session, group, *CASHIER)

    client.post(PAGE, data=CLUB)
    address = db_session.scalar(select(Address))
    assert address is not None
    assert "Musterweg 1, 12345 Musterhausen" in client.get(f"{PAGE}?q=musterhausen").text
    assert "Kein Eintrag gefunden." in client.get(f"{PAGE}?q=anders").text

    refused = client.post(f"{PAGE}/{address.id}", data={"name": ""})
    assert refused.status_code == 200
    client.post(f"{PAGE}/{address.id}", data={"name": "Brassband", "note": "Nur intern"})
    db_session.expire_all()
    assert (address.name, address.address, address.note) == ("Brassband", None, "Nur intern")
    client.post(f"{PAGE}/{address.id}/delete")
    assert entries(db_session) == 0
    assert client.post(f"{PAGE}/{uuid.uuid4()}", data={"name": "X"}).status_code == 404


def test_reader_sees_no_button(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    db_session.add(Address(group_id=group.id, name=CLUB["name"]))
    sign_in(client, settings, db_session, group, "ausschuss.lesen")

    page = client.get(PAGE).text

    assert CLUB["name"] in page
    assert "address-modal" not in page and "/delete" not in page
    assert client.post(PAGE, data=CLUB).status_code == 403


@pytest.mark.parametrize(
    ("held", "shown"), [(CASHIER, True), (SECRETARY, True), (("buchhaltung.lesen",), False)]
)
def test_sidebar_and_overview_name_it_once(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    idp: FakeIdp,  # noqa: F811
    held: tuple[str, ...],
    shown: bool,
) -> None:
    """One row in the menu and one tile of the app, for whoever may open it."""
    headers = member(db_session, group, idp, "app", *held)
    areas = client.get("/api/v1/g/beispiel/overview", headers=headers).json()
    sign_in(client, settings, db_session, group, *held)

    page = client.get("/g/beispiel").text

    assert (f'href="{PAGE}"' in page) is shown
    assert str(areas).count("'path': '/addresses'") == int(shown)


@pytest.mark.parametrize(
    ("on", "held", "menu", "before"),
    [
        (("ausschuss", "buchhaltung"), SECRETARY, "Ausschuss", "/committee/letters"),
        (("ausschuss", "buchhaltung"), CASHIER, "Ausschuss", None),
        (("ausschuss", "buchhaltung"), (*SECRETARY, *CASHIER), "Ausschuss", "/committee/letters"),
        (("buchhaltung",), CASHIER, "Buchhaltung", "/accounting/"),
    ],
)
def test_the_entry_is_at_the_same_place_for_everybody(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    idp: FakeIdp,  # noqa: F811
    on: tuple[str, ...],
    held: tuple[str, ...],
    menu: str,
    before: str | None,
) -> None:
    """In the committee whatever rights a reader has, elsewhere only in a group without one."""
    modules_on(db_session, group, *on)
    # The order of the menus moves the committee, not the entry
    group.module_order = ["buchhaltung", "ausschuss"]
    headers = member(db_session, group, idp, "app", *held)
    areas = client.get("/api/v1/g/beispiel/overview", headers=headers).json()
    sign_in(client, settings, db_session, group, *held)

    page = client.get(PAGE).text

    side = page[page.index('aria-label="Bereiche der Gruppe"') :].split("</nav>", 1)[0]
    (section,) = [each for each in side.split("<details")[1:] if f'href="{PAGE}"' in each]
    assert f'title="{menu}"' in section and section.startswith(' class="nw-side-group" open>')
    links = re.findall(r'href="/g/beispiel([^"]*)"', section)
    earlier = links[links.index("/addresses") - 1] if links.index("/addresses") else None
    assert earlier == before or (before and earlier and earlier.startswith(before))
    (area,) = [each for each in areas if "'path': '/addresses'" in str(each)]
    assert menu in str(area["title"])


def test_the_treasurer_belongs_to_the_committee() -> None:
    """The role holds every right there that the role "Ausschuss" holds."""
    treasurer, committee = (
        {right for right in standard_permissions(key) if right.startswith("ausschuss.")}
        for key in ("kassier", "committee")
    )

    assert treasurer == committee and "ausschuss.vertraulich" in treasurer


@pytest.mark.parametrize(
    ("on", "readable"), [(("ausschuss",), True), (("buchhaltung",), False), (("noten",), False)]
)
def test_information_about_a_person_points_only_to_a_page_that_opens(
    db_session: Session, group: Group, on: tuple[str, ...], readable: bool
) -> None:
    """The entries name people without a link; who may look there is told so (#1067)."""
    modules_on(db_session, group, *on)
    asks = Subject(
        group, uuid.uuid4(), None, "Erika Muster", None, lambda right: right in SECRETARY
    )

    (missing,) = address_book_part(asks).missing

    assert ("nach dem Namen suchen" in missing.why) is readable


# --- Export --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("granted", "modules", "exported"),
    [
        ({"buchhaltung.buchen"}, ("buchhaltung",), True),
        ({"ausschuss.lesen"}, ("ausschuss", "buchhaltung"), True),
        ({"ausschuss.lesen"}, ("buchhaltung",), False),
        (set(), ("ausschuss", "buchhaltung"), False),
    ],
)
def test_core_export_holds_it_only_for_its_readers(
    db_session: Session,
    group: Group,
    granted: set[str],
    modules: tuple[str, ...],
    exported: bool,
) -> None:
    """The setup right of the group alone does not reveal the addresses (key ``allgemein``)."""
    db_session.add(Address(group_id=group.id, note="Zahlt immer spät", **CLUB))
    modules_on(db_session, group, *modules)
    tables = core_tables(db_session, group)

    kept = _restrict_core(tables, group, lambda right: right is None or right in granted)

    assert CORE_KEY == "allgemein"
    assert {"ausschuss.lesen", "buchhaltung.buchen"} <= set(core_export_rights())
    found = {table.name: table.rows for table in kept.tables}
    assert ("addresses" in found) is exported
    if exported:
        assert found["addresses"][0]["name"] == CLUB["name"]


# --- MCP -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("held", "modules", "refusal"),
    [
        (CASHIER, ("buchhaltung",), None),
        (("ausschuss.lesen",), ("ausschuss",), "403"),
        (("buchhaltung.lesen",), ("ausschuss", "buchhaltung"), "403"),
        (SECRETARY, ("noten", "buchhaltung"), "403"),
        (SECRETARY, ("noten",), "404"),
    ],
)
def test_dry_run_is_refused_like_the_real_call(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    group: Group,
    idp: FakeIdp,  # noqa: F811
    held: tuple[str, ...],
    modules: tuple[str, ...],
    refusal: str | None,
) -> None:
    """The plan of a new entry asks the API nothing, so the tool checks the rights itself."""
    idp = FakeIdp()
    member(db_session, group, idp, SUBJECT, *held)
    modules_on(db_session, group, *modules)

    with mcp_client(app, settings, db_session, idp) as client:
        for dry_run in (True, False):
            arguments = {"group": "beispiel", "data": CLUB, "dry_run": dry_run}
            answer = call_tool(client, token(idp), "create_address", arguments)
            if refusal is None:
                assert not answer.get("isError"), answer
            else:
                assert refusal in error_text(answer)
    assert entries(db_session) == int(refusal is None)
