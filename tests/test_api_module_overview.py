# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the start pages of the modules as data (#969).

``GET /api/v1/g/{slug}/music/overview``, ``/inventory/overview`` and ``/organisation/overview``
give the figures, charts and attention blocks of the page for the rights of the reader: the same
numbers as the page, nothing of another group, loans and money only with the right they name.
Groups, names and dates are invented.
"""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import API_SUBJECT, FakeIdp, bearer, use_fake_idp
from tests.factories import (
    add_member,
    make_group,
    make_inventory_item,
    make_score_set,
)
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    Group,
    GroupRole,
    Loan,
    Membership,
    RecipientKind,
    Role,
    RolePermission,
    ScoreSetStatus,
    User,
)
from tutti.modules.noten import stats as noten_stats
from tutti.modules.noten.catalog.service import SCORE_SET_KIND

MUSIC = "/api/v1/g/beispiel/music/overview"
INVENTORY = "/api/v1/g/beispiel/inventory/overview"
ORGANISATION = "/api/v1/g/beispiel/organisation/overview"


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
    """Creates the group ``beispiel`` with the three modules switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    created.enabled_modules = ["noten", "inventar", "organisation"]
    db_session.commit()
    return created


def join(db: Session, group: Group, role: Role = Role.MEMBER, *extra_roles: str) -> None:
    """Makes the user behind the default token a member of the group.

    :param db: Database session, committed at the end.
    :param group: Group to join.
    :param role: Level in the group.
    :param extra_roles: Keys of further standard roles (``"inventar"``); none: an editor gets
        every standard role, a member none.
    """
    user = db.scalar(select(User).where(User.oidc_subject == API_SUBJECT))
    if user is None:
        user = User(oidc_subject=API_SUBJECT, display_name="Api User", email="api@example.org")
        db.add(user)
        db.commit()
    add_member(db, group, user, role, extra_roles=extra_roles or None)


def join_with_permissions(db: Session, group: Group, permissions: list[str]) -> None:
    """Makes the user behind the default token a member whose only role holds the permissions.

    :param db: Database session, committed at the end.
    :param group: Group to join.
    :param permissions: Permission keys of the role.
    """
    role = GroupRole(group_id=group.id, name="Leserolle")
    role.permissions = [RolePermission(permission=key) for key in permissions]
    db.add(role)
    join(db, group)
    membership = db.scalars(select(Membership).where(Membership.group_id == group.id)).one()
    membership.roles = [role]
    db.commit()


def add_loan(db: Session, group: Group, kind: str, object_id: uuid.UUID, name: str) -> None:
    """Lends an object to a person with a due day in the past.

    :param db: Database session, committed at the end.
    :param group: The lending group.
    :param kind: Kind of the loan (``SCORE_SET_KIND`` or ``inventar.item``).
    :param object_id: The lent object.
    :param name: Name of the recipient.
    """
    db.add(
        Loan(
            id=uuid.uuid4(),
            group_id=group.id,
            kind=kind,
            object_id=object_id,
            recipient_kind=RecipientKind.TEXT,
            recipient_name=name,
            issued_on=today() - timedelta(days=20),
            due_on=today() - timedelta(days=5),
        )
    )
    db.commit()


def values(body: dict) -> dict[str, int]:
    """Maps the keys of the figures of an answer to their values.

    :param body: The answer.
    :return: Value per figure key.
    """
    return {figure["key"]: figure["value"] for figure in body["figures"]}


@pytest.mark.parametrize("path", [MUSIC, INVENTORY, ORGANISATION])
def test_overview_needs_a_token(client: TestClient, idp: FakeIdp, group: Group, path: str) -> None:
    assert client.get(path).status_code == 401


@pytest.mark.parametrize("path", [MUSIC, INVENTORY, ORGANISATION])
def test_outsider_gets_404(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, path: str
) -> None:
    """Whoever is no member sees nothing, not even that the group exists."""
    other = make_group(db_session, "fremd")
    join(db_session, other)

    assert client.get(path, headers=bearer(idp.token())).status_code == 404


@pytest.mark.parametrize(
    ("path", "module"),
    [(MUSIC, "noten"), (INVENTORY, "inventar"), (ORGANISATION, "organisation")],
)
def test_overview_is_404_while_the_module_is_off(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, path: str, module: str
) -> None:
    join(db_session, group, Role.EDITOR)
    group.enabled_modules = [key for key in group.enabled_modules if key != module]
    db_session.commit()

    assert client.get(path, headers=bearer(idp.token())).status_code == 404


def test_inventory_overview_is_403_without_the_read_permission(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """A plain member has no inventory right: the module exists, the member may not read it."""
    join(db_session, group)

    assert client.get(INVENTORY, headers=bearer(idp.token())).status_code == 403


def test_music_overview_has_the_figures_of_the_page_and_the_gap_block(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """The figures equal what the page counts; a set without parts is listed as a gap."""
    score_set = make_score_set(db_session, group, "Marsch", status=ScoreSetStatus.INCOMPLETE)
    make_score_set(db_session, group, "Fertigwalzer")
    join(db_session, group)

    response = client.get(MUSIC, headers=bearer(idp.token()))

    assert response.status_code == 200
    body = response.json()
    expected = {f.key: f.value for f in noten_stats.overview_figures(db_session, group)}
    assert expected["noten.sets"] == 2
    assert {key: value for key, value in values(body).items() if key in expected} == {
        key: value for key, value in expected.items() if key in values(body)
    }
    assert values(body)["noten.sets"] == 2
    gaps = next(block for block in body["attention"] if block["key"] == "noten-gaps")
    assert gaps["total"] == 1
    assert gaps["soon"] is False
    assert gaps["entries"][0]["path"] == f"/scores/{score_set.id}"
    assert gaps["entries"][0]["label"].endswith("Marsch")


def test_music_overview_shows_overdue_loans_only_to_those_who_may_lend(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """The recipient of an overdue loan and the loan figures need ``noten.ausleihen``."""
    score_set = make_score_set(db_session, group, "Marsch")
    add_loan(db_session, group, SCORE_SET_KIND, score_set.id, "Frieda Muster")
    join(db_session, group)

    member = client.get(MUSIC, headers=bearer(idp.token())).json()

    assert "Frieda Muster" not in str(member)
    assert all(block["key"] != "noten-overdue-loans" for block in member["attention"])
    assert "noten.loans_overdue" not in values(member)


def test_music_overview_of_a_lender_names_the_recipient(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """With ``noten.ausleihen`` the overdue loan is a block entry that names the recipient."""
    score_set = make_score_set(db_session, group, "Marsch")
    add_loan(db_session, group, SCORE_SET_KIND, score_set.id, "Frieda Muster")
    join(db_session, group, Role.EDITOR)

    body = client.get(MUSIC, headers=bearer(idp.token())).json()

    assert values(body)["noten.loans_overdue"] == 1
    block = next(b for b in body["attention"] if b["key"] == "noten-overdue-loans")
    entry = block["entries"][0]
    assert "Frieda Muster" in (entry["label"], entry["detail"])
    assert entry["overdue"] is True


def test_music_overview_counts_nothing_of_another_group(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    other = make_group(db_session, "fremd")
    make_score_set(db_session, other, "Fremder Marsch")
    join(db_session, group)

    body = client.get(MUSIC, headers=bearer(idp.token())).json()

    assert values(body)["noten.sets"] == 0
    assert "Fremder Marsch" not in str(body)


def test_inventory_overview_gives_items_per_area_for_a_reader_and_blocks_for_a_keeper(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """A keeper sees the loan recipient; the numbers per area are the same for both."""
    item = make_inventory_item(db_session, group, "Tuba")
    add_loan(db_session, group, "inventar.item", item.id, "Frieda Muster")
    join(db_session, group, Role.MEMBER, "inventar")

    body = client.get(INVENTORY, headers=bearer(idp.token())).json()

    assert values(body)["inventar.area.instrument"] == 1
    figure = next(f for f in body["figures"] if f["key"] == "inventar.area.instrument")
    assert figure["path"] == "/inventory/instruments"
    block = next(b for b in body["attention"] if "Frieda Muster" in str(b))
    assert block["total"] == 1
    assert block["entries"][0]["overdue"] is True


def test_inventory_overview_of_a_reader_has_no_recipient_and_no_team_figures(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    item = make_inventory_item(db_session, group, "Tuba")
    add_loan(db_session, group, "inventar.item", item.id, "Frieda Muster")
    join_with_permissions(db_session, group, ["inventar.lesen"])

    body = client.get(INVENTORY, headers=bearer(idp.token())).json()

    assert values(body)["inventar.area.instrument"] == 1
    assert "Frieda Muster" not in str(body)
    assert body["attention"] == []
    assert all("loans" not in key for key in values(body))


def test_inventory_overview_counts_nothing_of_another_group(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    other = make_group(db_session, "fremd")
    make_inventory_item(db_session, other, "Fremde Tuba")
    join(db_session, group, Role.EDITOR)

    body = client.get(INVENTORY, headers=bearer(idp.token())).json()

    assert "Fremde Tuba" not in str(body)
    assert not any(key.startswith("inventar.area.") for key in values(body))


def test_organisation_overview_gives_figures_and_no_attention_blocks(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    join(db_session, group)

    response = client.get(ORGANISATION, headers=bearer(idp.token()))

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"figures", "charts", "attention"}
    assert body["attention"] == []
    assert all(key.startswith("organisation.") for key in values(body))


def test_charts_come_as_data_without_markup(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """A chart has categories, series with one value per category and no HTML or colors."""
    make_inventory_item(db_session, group, "Tuba")
    join(db_session, group, Role.EDITOR)

    body = client.get(INVENTORY, headers=bearer(idp.token())).json()

    assert body["charts"], "the keeper sees at least the chart of the spending"
    for chart in body["charts"]:
        assert len(chart["details"]) == len(chart["categories"])
        for series in chart["series"]:
            assert len(series["values"]) == len(chart["categories"])
            # Counts and euros alike, the unit tells which (#1275)
            assert all(isinstance(value, str) for value in series["values"])
        assert "<" not in str(chart)
        assert "color" not in chart


def test_a_chart_in_euros_always_has_cents(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """A month without spending is written like the others, a count stays a whole number (#1275)."""
    tuba = make_inventory_item(db_session, group, "Tuba")
    tuba.purchase_date, tuba.purchase_cost = today(), Decimal("840")
    db_session.commit()
    join(db_session, group, Role.EDITOR)

    charts = client.get(INVENTORY, headers=bearer(idp.token())).json()["charts"]

    spent = {chart["unit"]: chart["series"][0]["values"] for chart in charts}
    assert spent["€"] == ["0.00"] * 11 + ["840.00"]
    assert set(spent[None]) == {"0"}
