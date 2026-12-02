# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the module registry: navigation, overview and routers come from the modules."""

from types import SimpleNamespace

from tests.helpers import iter_routes
from tutti.access import GroupContext
from tutti.groups.roles import standard_permissions
from tutti.main import ALL_ROUTERS
from tutti.models import Role
from tutti.modules import (
    MODULES,
    ModuleSpec,
    NavEntry,
    OverviewTile,
    app_admin_nav,
    group_admin_nav,
    group_nav,
    group_nav_sections,
    group_tiles,
    module_routers,
    module_template_dirs,
)
from tutti.permissions import GROUP_ADMIN


def context(
    role: Role, modules: tuple[str, ...] = ("noten",), extra_roles: tuple[str, ...] = ()
) -> GroupContext:
    """Builds a group context with the given standard roles, without a database.

    :param role: Level of the user in the group.
    :param modules: Keys of the modules the group has switched on.
    :param extra_roles: Keys of further standard roles, e.g. ``"board"``.
    :return: Context for the group ``beispiel``.
    """
    permissions = standard_permissions(role).union(*map(standard_permissions, extra_roles))
    return GroupContext(
        group=SimpleNamespace(slug="beispiel", enabled_modules=list(modules)),
        user=SimpleNamespace(),
        membership=SimpleNamespace(),
        permissions=permissions,
    )


def test_noten_is_registered_with_its_routers() -> None:
    """The modules are registered and their routers end up in the app."""
    assert [module.key for module in MODULES] == ["noten", "import", "inventar"]
    registered = {route.path for router in ALL_ROUTERS for route in iter_routes(router)}
    module_paths = {route.path for router in module_routers() for route in iter_routes(router)}
    assert "/g/{slug}/scores" in module_paths
    assert module_paths <= registered


def test_navigation_lists_module_entries_and_marks_the_active_one() -> None:
    """Entries carry the group in the path, subpages mark their area as active."""
    links = group_nav(context(Role.MEMBER), "/g/beispiel/scores/42")

    assert [(link.label, link.url) for link in links] == [
        ("Übersicht", "/g/beispiel/music"),
        ("Notensätze", "/g/beispiel/scores"),
        ("Setlists", "/g/beispiel/setlists"),
        ("Repertoire", "/g/beispiel/repertoire"),
        ("Meine Mappe", "/g/beispiel/folder"),
    ]
    # The start page is exact, so only its own path marks it active
    assert [link.active for link in links] == [False, True, False, False, False]


def test_each_module_gets_its_own_menu() -> None:
    """Entries are grouped per module, the menu of the current page is marked active."""
    sections = group_nav_sections(context(Role.MEMBER), "/g/beispiel/setlists/7")

    assert [(section.key, section.label, section.icon) for section in sections] == [
        ("noten", "Noten", "file-music")
    ]
    assert sections[0].active
    assert not group_nav_sections(context(Role.MEMBER), "/g/beispiel")[0].active


def test_exact_entries_are_not_active_on_their_subpages(monkeypatch) -> None:
    """A start page with subpages of its own is only active on its own path."""
    module = ModuleSpec(
        key="test",
        label="Test",
        description="Test module",
        load_routers=list,
        nav=(
            NavEntry("start", "Übersicht", "grid", "/x", exact=True),
            NavEntry("sub", "Unterseite", "tag", "/x/sub"),
        ),
        nav_icon="box-seam",
    )
    monkeypatch.setattr("tutti.modules.MODULES", (module,))
    ctx = context(Role.MEMBER, ("test",))

    assert [link.active for link in group_nav_sections(ctx, "/g/beispiel/x/sub")[0].links] == [
        False,
        True,
    ]
    assert [link.active for link in group_nav_sections(ctx, "/g/beispiel/x")[0].links] == [
        True,
        False,
    ]


def test_similar_paths_do_not_count_as_active() -> None:
    """A path that only starts with the same letters is not part of the area."""
    links = group_nav(context(Role.MEMBER), "/g/beispiel/scoresheet")

    assert not any(link.active for link in links)


def test_entries_respect_the_permission(monkeypatch) -> None:
    """Entries and tiles that need a permission stay hidden from members without it."""
    module = ModuleSpec(
        key="test",
        label="Test",
        description="Test module",
        load_routers=list,
        nav=(NavEntry("admin", "Nur Notenwart", "gear", "/x", GROUP_ADMIN),),
        tiles=(OverviewTile("Nur Notenwart", "/x", GROUP_ADMIN),),
    )
    monkeypatch.setattr("tutti.modules.MODULES", (module,))

    assert group_nav(context(Role.MEMBER, ("test",)), "/") == []
    assert group_tiles(context(Role.MEMBER, ("test",))) == []
    board = context(Role.MEMBER, ("test",), ("board",))
    assert [link.label for link in group_nav(board, "/")] == ["Nur Notenwart"]
    assert group_tiles(board) == [("Nur Notenwart", "/g/beispiel/x")]


def test_overview_tiles_come_from_the_module() -> None:
    """The overview shows the tiles of Noten with the path of the group."""
    assert group_tiles(context(Role.MEMBER)) == [
        ("Noten", "/g/beispiel/music"),
        ("Setlists", "/g/beispiel/setlists"),
        ("Repertoire", "/g/beispiel/repertoire"),
        ("Meine Mappe", "/g/beispiel/folder"),
        ("Unvollständige Notensätze", "/g/beispiel/scores?status=incomplete"),
    ]


def test_module_templates_are_found() -> None:
    """Each template folder of a module exists, so the loader can find its templates."""
    for directory in module_template_dirs():
        assert (directory / "scores" / "list.html").exists() or any(directory.iterdir())


def test_group_administration_lists_core_sections_for_the_board_only() -> None:
    """Settings, members, instruments and roles are for the board, the active one is marked."""
    editor_links = group_admin_nav(
        context(Role.EDITOR, extra_roles=("board",)), "/g/beispiel/admin/members"
    )

    assert [(link.label, link.url) for link in editor_links] == [
        ("Einstellungen", "/g/beispiel/admin/settings"),
        ("Mitglieder", "/g/beispiel/admin/members"),
        ("Instrumente", "/g/beispiel/admin/instruments"),
        ("Verbrauch", "/g/beispiel/admin/usage"),
        ("Statistik", "/g/beispiel/admin/stats"),
        ("Rollen", "/g/beispiel/admin/roles"),
        ("Leihbedingungen", "/g/beispiel/admin/loan-terms"),
        ("Bestandsimport", "/g/beispiel/admin/stock-import"),
        ("forScore-Abgleich", "/g/beispiel/admin/forscore"),
    ]
    assert [link.active for link in editor_links] == [
        False,
        True,
        False,
        False,
        False,
        False,
        False,
        False,
        False,
    ]
    assert group_admin_nav(context(Role.MEMBER), "/g/beispiel/admin/members") == []


def test_tutti_sees_only_the_sections_of_the_score_archive() -> None:
    """The Notenwart runs the score archive and its loan terms, the rest is the board's."""
    links = group_admin_nav(context(Role.EDITOR), "/g/beispiel/admin")

    assert [link.label for link in links] == [
        "Leihbedingungen",
        "Bestandsimport",
        "forScore-Abgleich",
    ]


def test_modules_add_sections_to_the_group_administration(monkeypatch) -> None:
    """A module appends its own sections after the core sections, filtered by role."""
    module = ModuleSpec(
        key="test",
        label="Test",
        description="Test module",
        load_routers=list,
        admin_nav=(NavEntry("imports", "Importe", "upload", "/imports", GROUP_ADMIN),),
    )
    monkeypatch.setattr("tutti.modules.MODULES", (module,))

    links = group_admin_nav(
        context(Role.EDITOR, ("test",), ("board",)), "/g/beispiel/admin/imports/42"
    )

    assert [link.label for link in links][-1] == "Importe"
    assert links[-1].url == "/g/beispiel/admin/imports"
    assert links[-1].active


def test_app_administration_lists_its_sections() -> None:
    """General first, then groups and the rest; the active one is marked on subpages."""
    links = app_admin_nav("/admin/groups/new")

    assert [(link.label, link.url, link.active) for link in links] == [
        ("Allgemein", "/admin/general", False),
        ("Gruppen", "/admin/groups", True),
        ("Instrumente", "/admin/instruments", False),
        ("Konten", "/admin/accounts", False),
        ("Referenzkatalog", "/admin/catalog", False),
        ("Kontingente", "/admin/quotas", False),
        ("Statistik", "/admin/stats", False),
    ]
