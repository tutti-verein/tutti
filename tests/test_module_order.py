# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the order of the modules of a group (#738): rules, saving, export, menus, cards."""

# ruff: noqa: F811

from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import make_group, make_user
from tests.test_accounts import exported_archive, second_account
from tests.test_module_admin_rights import Club, acting, club  # noqa: F401
from tests.test_modules import context, sidebar_keys
from tutti.config import Settings
from tutti.groups.account_import import import_archive
from tutti.groups.module_order import (
    ModuleOrderError,
    clean_module_order,
    reset_module_order,
    save_module_order,
)
from tutti.models import Group, Role
from tutti.modules import (
    MODULES,
    group_admin_sections,
    ordered_modules,
    overview_sections,
    section_order,
)
from tutti.stats.daily import snapshot_all
from tutti.stats.overview import StatsCharts
from tutti.stats.page import build_stats_page
from tutti.stats.read import group_stats

ALL = ("noten", "import", "inventar", "organisation")


def keys_of(group) -> list[str]:
    """Lists the keys of the ordered modules.

    :param group: Group or stand-in with ``enabled_modules``.
    :return: Module keys in display order.
    """
    return [module.key for module in ordered_modules(group)]


def group_with(order: list[str] | None, modules: tuple[str, ...] = ALL) -> SimpleNamespace:
    """Builds a group stand-in without a database.

    :param order: Stored order or ``None``.
    :param modules: Enabled module keys.
    :return: Object with the attributes the ordering reads.
    """
    return SimpleNamespace(slug="beispiel", enabled_modules=list(modules), module_order=order)


def test_without_a_stored_order_the_registry_order_applies() -> None:
    """No setting means Tutti's default order."""
    assert keys_of(group_with(None)) == [m.key for m in MODULES if m.key in ALL]
    assert keys_of(group_with([])) == keys_of(group_with(None))


def test_the_stored_order_wins_and_missing_modules_follow_at_the_end() -> None:
    """Named modules come first in their order, modules the list lacks follow in default order."""
    assert keys_of(group_with(["organisation", "noten"])) == [
        "organisation",
        "noten",
        "import",
        "inventar",
    ]


def test_unknown_disabled_and_repeated_keys_are_ignored() -> None:
    """Keys without a module, of switched-off modules and repeats do not change the result."""
    group = group_with(["gone", "inventar", "inventar", "import", "noten"], ("noten", "inventar"))
    assert keys_of(group) == ["inventar", "noten"]


def test_a_module_switched_on_later_goes_to_the_end() -> None:
    """The stored list stays as it is, the new module is simply not in it."""
    stored = ["inventar", "noten"]
    assert keys_of(group_with(stored, ("noten", "inventar"))) == ["inventar", "noten"]
    assert keys_of(group_with(stored, ("noten", "inventar", "organisation"))) == [
        "inventar",
        "noten",
        "organisation",
    ]


def test_section_order_keeps_mine_first_and_loans_last() -> None:
    """Only the modules move; "Für mich" stays first, "Ausleihe" and "Weiteres" last."""
    order = section_order(group_with(["organisation", "inventar"]))
    assert order[0] == "mine"
    assert order[1:3] == ["organisation", "inventar"]
    assert order[-2:] == ["loans", "other"]


def test_sidebar_and_start_page_follow_the_stored_order() -> None:
    """Menus and start page areas both stand in the stored order of the modules."""
    ctx = context(Role.EDITOR, ("noten", "inventar"), ("board",))
    ctx.group.module_order = ["inventar", "noten"]

    sidebar = sidebar_keys(ctx)
    areas = [section.area.key for section in overview_sections(None, ctx)]

    assert sidebar == ["mine", "inventar", "noten", "loans"]
    assert areas == ["mine", "inventory", "music", "loans"]


def test_the_administration_menus_follow_the_stored_order() -> None:
    """The folding menus of the administration follow the module order (#742)."""
    ctx = context(Role.EDITOR, ("noten", "inventar"), ("board",))
    default = [s.key for s in group_admin_sections(ctx, "/g/beispiel/admin")]
    ctx.group.module_order = ["inventar", "noten"]

    changed = [s.key for s in group_admin_sections(ctx, "/g/beispiel/admin")]

    assert default.index("noten") < default.index("inventar")
    assert changed.index("inventar") < changed.index("noten")
    assert changed[0] == "group"


def test_the_statistics_cards_follow_the_stored_order(db_session: Session) -> None:
    """The module cards of the statistics page stand in the module order."""
    group = make_group(db_session, "karten")
    group.enabled_modules = ["noten", "inventar"]
    snapshot_all(db_session)
    stats = group_stats(db_session, group)

    def cards() -> list[str]:
        page = build_stats_page(ordered_modules(group), stats, StatsCharts({}, []))
        return [card.key for card in page.cards if card.key in ("noten", "inventar")]

    assert cards() == ["noten", "inventar"]
    group.module_order = ["inventar", "noten"]
    assert cards() == ["inventar", "noten"]


def test_the_statistics_page_follows_the_stored_order(
    acting, club: Club, db_session: Session
) -> None:
    """The route uses the stored order for the cards."""
    club.group.module_order = ["organisation", "inventar", "noten"]
    db_session.commit()
    snapshot_all(db_session)

    html = acting("board").get(f"/g/{club.group.slug}/admin/stats").text

    ids = [i for i in ("noten", "inventar", "organisation") if f'id="stats-{i}"' in html]
    positions = [html.index(f'id="stats-{i}"') for i in ids]
    wanted = [i for i in ("organisation", "inventar", "noten") if i in ids]
    assert [ids[positions.index(p)] for p in sorted(positions)] == wanted


def test_saving_stores_the_order_and_reset_returns_to_the_default(db_session: Session) -> None:
    """A valid list is stored as given; reset clears it."""
    group = make_group(db_session, "speichern")

    assert save_module_order(group, ["organisation", "noten"]) == ["organisation", "noten"]
    db_session.commit()
    db_session.refresh(group)
    assert group.module_order == ["organisation", "noten"]

    reset_module_order(group)
    db_session.commit()
    db_session.refresh(group)
    assert group.module_order is None


@pytest.mark.parametrize(
    "keys",
    [["noten", "unbekannt"], ["noten", "noten"], [m.key for m in MODULES] + ["noten"]],
    ids=["unknown", "duplicate", "too-long"],
)
def test_saving_refuses_bad_lists_and_keeps_the_old_order(
    db_session: Session, keys: list[str]
) -> None:
    """Unknown keys, repeats and overlong lists raise and change nothing."""
    group = make_group(db_session, "falsch")
    group.module_order = ["inventar"]

    with pytest.raises(ModuleOrderError):
        save_module_order(group, keys)

    assert group.module_order == ["inventar"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        ("noten", None),
        ([], None),
        (["x", 3, "inventar", "inventar", "noten"], ["inventar", "noten"]),
    ],
)
def test_import_cleaning_takes_only_known_distinct_keys(value, expected) -> None:
    """Untrusted data from an archive never produces a broken order."""
    assert clean_module_order(value) == expected


def test_the_order_travels_with_the_account_export(db_session: Session, settings: Settings) -> None:
    """Export and import keep the order; an archive without the key gives the default."""
    group = make_group(db_session, "reise")
    owner = make_user(db_session)
    group.account = second_account(db_session, owner)
    group.module_order = ["organisation", "noten"]
    db_session.commit()
    archive = exported_archive(db_session, settings, group.account)

    account, _notes = import_archive(db_session, settings, archive, [make_user(db_session)])

    imported = db_session.scalars(select(Group).where(Group.account_id == account.id)).one()
    assert imported.module_order == ["organisation", "noten"]

    group.module_order = None
    db_session.commit()
    plain = exported_archive(db_session, settings, group.account)
    account, _notes = import_archive(db_session, settings, plain, [make_user(db_session)])
    imported = db_session.scalars(select(Group).where(Group.account_id == account.id)).one()
    assert imported.module_order is None
