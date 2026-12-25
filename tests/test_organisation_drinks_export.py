# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the drinks of an event in the exports (#1005).

The account export carries articles, quantities and deliveries into a new account, each compared
with the same register, line or area again. The export of the module holds them only for readers
with ``organisation.kasse``, the prices in templates included.
"""

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.cash_helpers import FEST, make_festival
from tests.drink_helpers import EXPECTED, add_article, counted_register, deliver, eight_articles
from tests.factories import make_group, make_user
from tests.test_account_inventory import import_groups, new_groups
from tests.test_accounts import exported_archive, second_account
from tutti.config import Settings
from tutti.groups.account_import import import_archive
from tutti.groups.table_export import restrict
from tutti.models import Group, ObjectEvent, PlanningProject
from tutti.modules.organisation import cash, drinks, shifts
from tutti.modules.organisation.access import CASH
from tutti.modules.organisation.drink_figures import DRINKS_KIND
from tutti.modules.organisation.export_restrict import restrict_organisation
from tutti.modules.organisation.plan_templates import save_as_template
from tutti.modules.organisation.table_export import organisation_tables


def test_drinks_arrive_with_figures_and_their_register(
    db_session: Session, settings: Settings
) -> None:
    account = second_account(db_session, make_user(db_session, "Besitzerin"), "Verein")
    group = make_group(db_session, "alt", "Stadtkapelle", account)
    fest = make_festival(db_session, settings, group)
    register = counted_register(fest, cash.LineValues("Speisen"), cash.LineValues("Getränke"))
    food, bar = register.lines
    cash.split_income(db_session, register, {food.id: Decimal(50), bar.id: Decimal(1800)}, "")
    eight_articles(fest)
    area = shifts.create_area(db_session, group, fest.project, shifts.AreaValues("Ausschank"))
    line, place = (
        add_article(fest, "Schnaps", register, bar.id),
        add_article(fest, "Wasser", area=area.id),
    )
    deliver(fest, {line.id: 1, place.id: 2})

    archive = exported_archive(db_session, settings, account)
    new_account, notes = import_archive(db_session, settings, archive, [make_user(db_session)])
    db_session.commit()

    assert notes == []
    copied = new_groups(db_session, new_account)["Stadtkapelle"]
    project = db_session.scalars(
        select(PlanningProject).where(PlanningProject.group_id == copied.id)
    ).one()
    before, after = (drinks.view_of(db_session, each) for each in (fest.project, project))
    assert after.expected == EXPECTED + 60 + 120
    assert (after.cost, after.deposit) == (before.cost, before.deposit)
    figures = [
        [(row.article.name, row.delivered, row.used, row.expected) for row in view.rows]
        for view in (before, after)
    ]
    assert figures[0] == figures[1]
    assert [(row.label, row.expected, row.actual, row.missing) for row in after.comparisons] == [
        ("Kasse Getränke: Getränke", Decimal(60), Decimal(1800), ""),
        ("Ausschank", Decimal(120), None, "register"),
    ]
    assert [len(each.items) for each in after.deliveries] == [8, 2, 4]
    # The history of the drinks hangs on the new project
    assert db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.kind == DRINKS_KIND, ObjectEvent.object_id == project.id
        )
    ).first()


# An article as the export writes it
GOOD: dict[str, Any] = {
    "id": "a1",
    "name": "Bier",
    "position": 1,
    "container": "crate",
    "portions": "20.00",
    "price": "3.00",
    "purchase_price": None,
    "deposit": None,
    "cash_register": "fremd",
    "cash_line": "fremd",
    "area": None,
    "returned": 1,
    "leftover": "2.00",
    "free": "0.00",
    "broken": "0.00",
}
DELIVERY = {"delivered_on": "2026-05-01", "note": None, "items": [{"article": "a1", "quantity": 3}]}


def import_drinks(db: Session, settings: Settings, folder: Path, data: Any) -> drinks.DrinksView:
    """Imports a group with one project and the given drinks.

    :param db: Database session.
    :param settings: Settings of the test.
    :param folder: Folder for the archive.
    :param data: ``drinks`` of the project.
    :return: What arrived.
    """
    project = {
        "id": "p1",
        "name": "Sommerfest",
        "kind": "event",
        "status": "planning",
        "event_starts_on": FEST.isoformat(),
        "drinks": data,
    }
    account, _notes = import_groups(
        db,
        settings,
        folder,
        [{"slug": "neu", "name": "Neu", "modules": {"organisation": {"projects": [project]}}}],
    )
    group = db.scalars(select(Group).where(Group.account_id == account.id)).one()
    return drinks.view_of(
        db, db.scalars(select(PlanningProject).where(PlanningProject.group_id == group.id)).one()
    )


def test_unknown_register_leaves_the_article_without_one(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    data = {"articles": [GOOD], "deliveries": [DELIVERY]}
    view = import_drinks(db_session, settings, tmp_path, data)
    assert view.unassigned == Decimal(114) and view.comparisons == []


@pytest.mark.parametrize(
    "change",
    [
        {"name": ""},
        {"container": "Karton"},
        {"portions": "0"},
        {"price": "-1.00"},
        {"price": None},
        {"leftover": "NaN"},
        {"free": 7},
    ],
)
def test_broken_article_is_left_out_with_its_quantities(
    db_session: Session, settings: Settings, tmp_path: Path, change: dict[str, Any]
) -> None:
    data = {"articles": [GOOD | change], "deliveries": [DELIVERY]}
    view = import_drinks(db_session, settings, tmp_path, data)
    assert list(view.rows) == [] and list(view.deliveries) == []


@pytest.mark.parametrize("data", [None, [], "x", {"articles": "x"}, {"articles": [5]}])
def test_drinks_of_a_foreign_shape_are_ignored(
    db_session: Session, settings: Settings, tmp_path: Path, data: Any
) -> None:
    assert not import_drinks(db_session, settings, tmp_path, data).rows


def test_module_export_holds_drinks_only_for_readers_with_the_right(
    db_session: Session, settings: Settings
) -> None:
    fest = make_festival(db_session, settings)
    eight_articles(fest, counted_register(fest))
    save_as_template(db_session, fest.group, fest.project, "Fest", {})
    tables = organisation_tables(db_session, fest.group)

    def seen(*rights: str) -> dict[str, list[dict[str, Any]]]:
        """Exports the module for a reader.

        :param rights: Their rights.
        :return: Rows by table.
        """

        def may(right: str | None) -> bool:
            return right is None or right in rights

        cut = restrict_organisation(restrict(tables, may), may)
        return {table.name: table.rows for table in cut.tables}

    full = seen(CASH)
    assert sum(row["expected_amount"] for row in full["org_drink_articles"]) == EXPECTED
    assert full["org_drink_articles"][0]["register_name"] == "Kasse Getränke"
    assert len(full["org_drink_deliveries"]) == 2 and len(full["org_drink_delivery_items"]) == 12
    assert "drinks" in json.loads(full["org_templates"][0]["extras"])
    cut = seen()
    assert not [name for name in cut if name.startswith("org_drink")]
    assert "drinks" not in cut["org_templates"][0]["extras"]
