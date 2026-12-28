# SPDX-License-Identifier: AGPL-3.0-or-later
"""Guard for #856: every menu entry of a module has a tile in ``GET …/overview``.

The sidebar and the tiles are two views of the same modules, and the apps read from the tiles what
a member may open. A module that adds a menu entry without a tile leaves them incomplete, as
happened to "Ausschuss". The test compares both views for each module and for users with different
rights.
"""

from types import SimpleNamespace

import pytest

from tutti.access import GroupContext, all_permission_keys
from tutti.modules import MODULES, group_nav_sections, overview_sections
from tutti.modules.ausschuss.access import SATZUNG, TEMPLATES


def make_context(permissions: frozenset[str]) -> GroupContext:
    """Builds a group context with exactly the given permissions and every module switched on.

    :param permissions: Permission keys the user holds.
    :return: Context for the group ``beispiel``, without a database.
    """
    return GroupContext(
        group=SimpleNamespace(slug="beispiel", enabled_modules=[m.key for m in MODULES]),
        user=SimpleNamespace(),
        membership=SimpleNamespace(),
        permissions=permissions,
    )


def tile_paths(ctx: GroupContext) -> set[str]:
    """Collects the paths of all tiles the user sees on the start page.

    :param ctx: Group context of the request.
    :return: Tile paths without the query string.
    """
    return {
        tile.url.split("?")[0] for section in overview_sections(None, ctx) for tile in section.tiles
    }


@pytest.mark.parametrize(
    "permissions",
    [
        pytest.param(frozenset(all_permission_keys()), id="all-rights"),
        pytest.param(frozenset({SATZUNG}), id="only-satzung"),
        pytest.param(frozenset({TEMPLATES}), id="only-templates"),
    ],
)
def test_every_visible_menu_entry_has_a_tile(permissions: frozenset[str]) -> None:
    """Each module menu entry the user sees has a tile with the same path, except the start page
    ("exact") and the entries of "Für mich" (their tiles come from ``mine_nav_entries``)."""
    ctx = make_context(permissions)
    skipped = {
        f"/g/beispiel{entry.path}"
        for module in MODULES
        for entry in module.nav
        if entry.exact or entry.mine
    }
    paths = tile_paths(ctx)

    missing = [
        (section.key, link.label, link.url)
        for section in group_nav_sections(ctx, "/g/beispiel")
        if section.key not in ("mine", "loans")
        for link in section.links
        if link.url not in skipped and link.url not in paths
    ]

    assert missing == []


def test_a_member_without_committee_rights_sees_only_the_standalone_tiles() -> None:
    """Members holding only ``ausschuss.satzung`` or only ``ausschuss.vorlagen`` see the tiles of
    the regulations and of the general meetings and nothing else of the module; without any
    right there is none."""
    committee = next(module for module in MODULES if module.key == "ausschuss")
    shown = {"/committee/satzung", "/committee/assemblies"}

    only_satzung = tile_paths(make_context(frozenset({SATZUNG})))
    only_templates = tile_paths(make_context(frozenset({TEMPLATES})))
    nothing = tile_paths(make_context(frozenset()))

    all_committee = {f"/g/beispiel{tile.path}" for tile in committee.tiles}
    assert only_satzung & all_committee == {f"/g/beispiel{path}" for path in shown}
    assert only_templates & all_committee == {f"/g/beispiel{path}" for path in shown}
    assert nothing & all_committee == set()
