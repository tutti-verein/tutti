# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the module registry: navigation, overview and routers come from the modules."""

from types import SimpleNamespace

from tests.helpers import iter_routes
from tutti.access import GroupContext, all_permission_keys
from tutti.groups.roles import standard_permissions
from tutti.i18n import reset_language, set_language
from tutti.main import ALL_ROUTERS
from tutti.models import Role
from tutti.modules import (
    CORE_OVERVIEW_AREAS,
    MINE_AREA_KEY,
    MODULES,
    OTHER_AREA_KEY,
    ModuleSpec,
    NavEntry,
    OverviewArea,
    OverviewTile,
    app_admin_nav,
    group_admin_nav,
    group_admin_sections,
    group_nav,
    group_nav_sections,
    group_sidebar,
    module_routers,
    module_template_dirs,
    overview_sections,
    section_order,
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
    assert [module.key for module in MODULES] == [
        "noten",
        "import",
        "inventar",
        "organisation",
        "ausschuss",
        "mitglieder",
        "buchhaltung",
    ]
    registered = {route.path for router in ALL_ROUTERS for route in iter_routes(router)}
    module_paths = {route.path for router in module_routers() for route in iter_routes(router)}
    assert "/g/{slug}/scores" in module_paths
    assert module_paths <= registered


def test_navigation_lists_module_entries_and_marks_the_active_one() -> None:
    """Entries carry the group in the path, subpages mark their area as active."""
    links = group_nav(context(Role.MEMBER), "/g/beispiel/scores/42")

    assert [(link.label, link.url) for link in links] == [
        ("Meine Mappe", "/g/beispiel/folder"),
        ("Meine Notenanfragen", "/g/beispiel/part-requests/mine"),
        ("Übersicht", "/g/beispiel/music"),
        ("Notensätze", "/g/beispiel/scores"),
        ("Setlists", "/g/beispiel/setlists"),
        ("Repertoire", "/g/beispiel/repertoire"),
    ]
    # The start page is exact, so only its own path marks it active
    assert [link.active for link in links] == [False, False, False, True, False, False]


def test_each_module_gets_its_own_menu() -> None:
    """Own things come first in "Für mich", then one menu per module; the current one is active."""
    sections = group_nav_sections(context(Role.MEMBER), "/g/beispiel/setlists/7")

    assert [(section.key, section.label, section.icon) for section in sections] == [
        ("mine", "Für mich", "person"),
        ("noten", "Noten", "file-music"),
    ]
    assert [section.active for section in sections] == [False, True]
    assert not any(section.active for section in group_nav_sections(context(Role.MEMBER), "/"))


def test_loans_get_a_menu_of_their_own() -> None:
    """Whoever may lend sees "Ausleihe" after the module menus (#466), members do not."""
    sections = group_nav_sections(context(Role.EDITOR), "/g/beispiel/loans/people")

    assert sections[-1].key == "loans"
    assert [(link.label, link.active) for link in sections[-1].links] == [
        ("Ausgeliehen", False),
        ("Nach Person", True),
    ]
    assert "loans" not in [section.key for section in group_nav_sections(context(Role.MEMBER), "/")]


def test_the_pdf_import_joins_the_menu_of_the_score_archive() -> None:
    """The import names "noten" as its menu, so its entry ends the menu "Noten"."""
    sections = group_nav_sections(context(Role.EDITOR, ("noten", "import")), "/g/beispiel")

    assert [section.key for section in sections] == ["mine", "noten", "loans"]
    assert [link.label for link in sections[1].links][-1] == "PDF-Import"
    assert sections[1].links[-1].url == "/g/beispiel/admin/imports"


def test_the_pdf_import_keeps_a_menu_without_the_score_archive() -> None:
    """Without "Noten" switched on, the import shows its own menu."""
    sections = group_nav_sections(context(Role.EDITOR, ("import",)), "/g/beispiel")

    assert [(section.key, [link.label for link in section.links]) for section in sections] == [
        ("import", ["PDF-Import"])
    ]


def test_own_entries_show_without_the_read_permission(monkeypatch) -> None:
    """An entry in "Für mich" with a permission of its own needs no read permission."""
    module = ModuleSpec(
        key="test",
        label="Test",
        description="Test module",
        load_routers=list,
        read_permission="test.lesen",
        nav=(
            NavEntry("list", "Liste", "list", "/x"),
            NavEntry("mine", "Meins", "person", "/x/mine", "gruppe.verwalten", mine=True),
            NavEntry("folder", "Mappe", "folder", "/x/folder", mine=True),
        ),
    )
    monkeypatch.setattr("tutti.modules.MODULES", (module,))
    board = context(Role.MEMBER, ("test",), ("board",))

    sections = group_nav_sections(board, "/")

    assert [(section.key, [link.label for link in section.links]) for section in sections] == [
        ("mine", ["Meins"])
    ]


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


def test_an_entry_is_also_active_on_its_further_paths(monkeypatch) -> None:
    """``also_active`` marks one entry on several pages of the same kind and below them (#466)."""
    module = ModuleSpec(
        key="test",
        label="Test",
        description="Test module",
        load_routers=list,
        nav=(NavEntry("stock", "Bestand", "boxes", "/x/a", also_active=("/x/a", "/x/b")),),
        nav_icon="box-seam",
    )
    monkeypatch.setattr("tutti.modules.MODULES", (module,))
    ctx = context(Role.MEMBER, ("test",))

    def active(path: str) -> bool:
        return group_nav_sections(ctx, path)[0].links[0].active

    assert active("/g/beispiel/x/b")
    assert active("/g/beispiel/x/b/42/edit")
    assert not active("/g/beispiel/x/bc")
    assert not active("/g/beispiel/x")
    # The paths are relative to the group, the same path elsewhere does not count
    assert not active("/x/b")


def test_the_inventory_menu_has_one_entry_for_all_areas() -> None:
    """Instead of one entry per area the menu "Inventar" lists "Bestand", active in each area."""
    ctx = context(Role.MEMBER, ("inventar",), ("inventar",))

    def inventory_links(path: str) -> list:
        sections = group_nav_sections(ctx, path)
        return next(section for section in sections if section.key == "inventar").links

    links = inventory_links("/g/beispiel/inventory/clothing/7")
    labels = [link.label for link in links]
    assert labels.count("Bestand") == 1
    assert not {"Instrumente", "Bekleidung", "Technik", "Sonstiges"} & set(labels)
    stock = next(link for link in links if link.label == "Bestand")
    assert stock.url == "/g/beispiel/inventory/instruments"
    assert [link.label for link in links if link.active] == ["Bestand"]
    # Pages with entries of their own keep them, "Bestand" stays dark there
    scan = inventory_links("/g/beispiel/inventory/scan")
    assert [link.label for link in scan if link.active] == ["Ausgabe per Scan"]
    # The page "Größen" is gone (#491)
    assert "Größen" not in labels
    # The start page is exact and the only active entry there
    assert [link.label for link in inventory_links("/g/beispiel/inventory") if link.active] == [
        "Übersicht"
    ]


def titles(sections: list) -> list[tuple[str, list[str]]]:
    """Flattens the overview sections to area title and tile titles for comparison.

    :param sections: Result of ``overview_sections``.
    :return: One pair per area.
    """
    return [(section.title, [tile.title for tile in section.tiles]) for section in sections]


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
    assert overview_sections(None, context(Role.MEMBER, ("test",))) == []
    board = context(Role.MEMBER, ("test",), ("board",))
    assert [link.label for link in group_nav(board, "/")] == ["Nur Notenwart"]
    sections = overview_sections(None, board)
    # No area named: the tile lands in "Weiteres"
    assert titles(sections) == [("Weiteres", ["Nur Notenwart"])]
    assert sections[0].tiles[0].url == "/g/beispiel/x"


def test_overview_tiles_come_from_the_module() -> None:
    """A member of a group with only Noten has two pages under "Für mich" and five tiles below."""
    sections = overview_sections(None, context(Role.MEMBER))

    assert titles(sections) == [
        ("Für mich", ["Meine Mappe", "Meine Notenanfragen"]),
        (
            "Noten",
            ["Noten", "Notensätze", "Setlists", "Repertoire", "Unvollständige Notensätze"],
        ),
    ]
    assert [tile.url for tile in sections[0].tiles] == [
        "/g/beispiel/folder",
        "/g/beispiel/part-requests/mine",
    ]
    assert [tile.url for tile in sections[1].tiles] == [
        "/g/beispiel/music",
        "/g/beispiel/scores",
        "/g/beispiel/setlists",
        "/g/beispiel/repertoire",
        "/g/beispiel/scores?status=incomplete",
    ]
    assert all(tile.icon and tile.description for section in sections for tile in section.tiles)


def test_areas_follow_the_registry_and_drop_out_without_tiles() -> None:
    """Areas come in their fixed order, one with no visible tile or module off is missing."""
    both = overview_sections(None, context(Role.MEMBER, ("noten", "inventar"), ("board",)))
    assert [section.area.key for section in both] == ["mine", "music", "inventory", "loans"]
    # Inventar is off in this group: its area is missing, as is any area of a module not listed
    only_music = overview_sections(None, context(Role.MEMBER, ("noten",), ("board",)))
    assert [section.area.key for section in only_music] == ["mine", "music", "loans"]
    assert overview_sections(None, context(Role.MEMBER, ())) == []


def test_a_new_module_appears_without_touching_the_template(monkeypatch) -> None:
    """A module with its own area and tile shows up in order; the page needs no change."""
    module = ModuleSpec(
        key="test",
        label="Test",
        description="Test module",
        load_routers=list,
        overview_areas=(OverviewArea("fun", "Spaß", "emoji-smile"),),
        tiles=(
            OverviewTile(
                "Witze", "/jokes", icon="emoji-laugh", description="Zum Lachen.", area="fun"
            ),
        ),
    )
    monkeypatch.setattr("tutti.modules.MODULES", (*MODULES, module))

    sections = overview_sections(None, context(Role.MEMBER, ("noten", "test")))

    # The new module comes last in the registry, so its area stands behind the music area
    assert [section.area.key for section in sections] == ["mine", "music", "fun"]
    assert sections[2].tiles[0].description == "Zum Lachen."
    assert sections[2].tiles[0].url == "/g/beispiel/jokes"


def test_module_templates_are_found() -> None:
    """Each template folder of a module exists, so the loader can find its templates."""
    for directory in module_template_dirs():
        assert (directory / "scores" / "list.html").exists() or any(directory.iterdir())


def admin_outline(sections) -> list[tuple[str, list[str]]]:
    """Reduces sections of the administration to their titles and labels.

    :param sections: NavSections from ``group_admin_sections``.
    :return: Pairs of title and labels in display order.
    """
    return [(section.label, [link.label for link in section.links]) for section in sections]


def test_group_administration_is_split_into_sections() -> None:
    """The board sees every section (#466), the active page is marked, members see none."""
    board = context(Role.EDITOR, extra_roles=("board",))
    sections = group_admin_sections(board, "/g/beispiel/admin/members")

    assert admin_outline(sections) == [
        ("Gruppe", ["Allgemein", "Mitglieder", "Rollen", "Export"]),
        (
            "Noten",
            [
                "Instrumente & Stimmen",
                "Bestandsimport",
                "forScore-Abgleich",
                "Setlist-Typen",
                "Setlist-Vorlagen",
                "Export",
            ],
        ),
        ("Ausleihe", ["Leihbedingungen"]),
        ("Einkauf", ["Shops & Händler"]),
        ("Auswertung", ["Statistik", "Änderungen", "Verbrauch"]),
    ]
    links = group_admin_nav(board, "/g/beispiel/admin/members")
    assert [link.url for link in links] == [
        "/g/beispiel/admin/settings",
        "/g/beispiel/admin/members",
        "/g/beispiel/admin/roles",
        "/g/beispiel/admin/export/allgemein",
        "/g/beispiel/admin/instruments",
        "/g/beispiel/admin/stock-import",
        "/g/beispiel/admin/forscore",
        "/g/beispiel/admin/setlist-types",
        "/g/beispiel/admin/setlist-templates",
        "/g/beispiel/admin/export/noten",
        "/g/beispiel/admin/loan-terms",
        "/g/beispiel/admin/shops",
        "/g/beispiel/admin/stats",
        "/g/beispiel/admin/change-log",
        "/g/beispiel/admin/usage",
    ]
    assert [link.label for link in links if link.active] == ["Mitglieder"]
    assert group_admin_sections(context(Role.MEMBER), "/g/beispiel/admin/members") == []


def test_tutti_sees_only_the_sections_of_the_score_archive() -> None:
    """The Notenwart runs the score archive and its loan terms, the rest is the board's."""
    sections = group_admin_sections(context(Role.EDITOR), "/g/beispiel/admin")

    assert admin_outline(sections) == [
        (
            "Noten",
            [
                "Instrumente & Stimmen",
                "Bestandsimport",
                "forScore-Abgleich",
                "Setlist-Typen",
                "Setlist-Vorlagen",
                "Export",
            ],
        ),
        ("Ausleihe", ["Leihbedingungen"]),
        ("Einkauf", ["Shops & Händler"]),
        ("Auswertung", ["Statistik"]),
    ]


def test_modules_add_sections_to_the_group_administration(monkeypatch) -> None:
    """A module adds a section titled with its name, paths below the group, filtered by role."""
    module = ModuleSpec(
        key="test",
        label="Test",
        description="Test module",
        load_routers=list,
        admin_nav=(NavEntry("setup", "Einrichtung", "tags", "/x/setup", GROUP_ADMIN),),
    )
    monkeypatch.setattr("tutti.modules.MODULES", (module,))

    sections = group_admin_sections(
        context(Role.EDITOR, ("test",), ("board",)), "/g/beispiel/x/setup/42"
    )

    # Without the score archive the instruments stay with the group
    assert admin_outline(sections) == [
        ("Gruppe", ["Allgemein", "Mitglieder", "Rollen", "Instrumente & Stimmen", "Export"]),
        ("Test", ["Einrichtung"]),
        ("Auswertung", ["Statistik", "Änderungen", "Verbrauch"]),
    ]
    assert sections[1].links[0].url == "/g/beispiel/x/setup"
    assert sections[1].links[0].active
    assert (
        admin_outline(group_admin_sections(context(Role.EDITOR, ("test",)), "/g/beispiel/x/setup"))
        == []
    )


def test_inventory_setup_lives_in_the_administration() -> None:
    """Categories, shares and the import of the list are setup, not daily work (#466)."""
    ctx = context(Role.MEMBER, ("inventar",), ("board",))

    work = [link.url for link in group_nav(ctx, "/")]
    sections = group_admin_sections(ctx, "/g/beispiel/inventory/categories")

    assert "/g/beispiel/inventory/categories" not in work
    assert "/loans?module=inventar" not in " ".join(work)
    assert (
        "Inventar",
        ["Kategorien", "Standorte", "Freigaben", "Import der Inventarliste", "Export"],
    ) in (admin_outline(sections))


def test_the_sidebar_switches_to_the_administration_on_its_pages() -> None:
    """Pages of the administration show its sections, the PDF import stays in "Noten"."""
    board = context(Role.EDITOR, ("noten", "import", "inventar"), ("board",))

    def in_admin(path: str) -> bool:
        """Tells whether the sidebar shows the administration on a page.

        :param path: Path of the page, also the path of the menu.
        :return: ``GroupSidebar.in_admin`` for the board.
        """
        return group_sidebar(board, path, path).in_admin

    assert in_admin("/g/beispiel/admin/members")
    assert in_admin("/g/beispiel/admin")
    assert in_admin("/g/beispiel/inventory/categories")
    assert not in_admin("/g/beispiel/admin/imports/42")
    assert not in_admin("/g/beispiel/scores")
    assert not in_admin("/g/beispiel")
    sidebar = group_sidebar(board, "/g/beispiel", "/g/beispiel")
    assert sidebar.admin_url == "/g/beispiel/admin/settings"
    # The Notenwart enters the administration at the first page they may open
    editor = group_sidebar(context(Role.EDITOR), "/g/beispiel", "/g/beispiel")
    assert editor.admin_url == "/g/beispiel/admin/instruments"
    assert group_sidebar(context(Role.MEMBER), "/g/beispiel", "/g/beispiel").admin_url is None


def test_the_inventory_keeper_enters_the_administration_at_the_categories() -> None:
    """The Inventarwart sets up the inventory, so "Verwaltung" leads to its first page."""
    keeper = context(Role.MEMBER, ("inventar",), ("inventar",))

    sidebar = group_sidebar(keeper, "/g/beispiel", "/g/beispiel")
    shares = group_sidebar(keeper, "/g/beispiel/inventory/shares", "/g/beispiel/inventory/shares")

    assert sidebar.admin_url == "/g/beispiel/inventory/categories"
    assert [section.label for section in sidebar.admin_sections] == [
        "Inventar",
        "Ausleihe",
        "Einkauf",
        "Auswertung",
    ]
    assert shares.in_admin


def test_own_equipment_alone_shows_only_the_menu_for_me() -> None:
    """With only "inventar.eigene" a member sees "Meine Ausrüstung", but no menu "Inventar"."""
    ctx = context(Role.MEMBER, ("inventar",))
    ctx = GroupContext(ctx.group, ctx.user, ctx.membership, ctx.permissions | {"inventar.eigene"})

    sections = group_nav_sections(ctx, "/g/beispiel")

    assert [(section.key, [link.label for link in section.links]) for section in sections] == [
        ("mine", ["Meine Ausrüstung"])
    ]
    assert group_sidebar(ctx, "/g/beispiel", "/g/beispiel").admin_url is None


def test_an_app_admin_without_membership_has_no_menu_for_me() -> None:
    """Own pages answer 404 without membership, so the app admin does not get "Für mich"."""
    ctx = context(Role.EDITOR, ("noten", "inventar"), ("board",))
    stand_in = GroupContext(
        ctx.group, ctx.user, ctx.membership, all_permission_keys(), is_member=False
    )

    sections = group_nav_sections(stand_in, "/g/beispiel")

    assert "mine" not in [section.key for section in sections]
    assert [section.key for section in sections] == ["noten", "inventar", "loans"]
    assert group_sidebar(stand_in, "/g/beispiel", "/g/beispiel").admin_url == (
        "/g/beispiel/admin/settings"
    )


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
        ("Zurücksetzen", "/admin/reset", False),
    ]


def test_every_tile_has_a_unique_stable_key() -> None:
    """The native apps recognise tiles by their key (#668), so each tile names one."""
    tiles = [tile for module in MODULES for tile in module.tiles]
    keys = [tile.key for tile in tiles]

    assert all(keys)
    assert len(keys) == len(set(keys))


def test_tile_without_description_stays_empty_in_english(monkeypatch) -> None:
    """An empty description is not translated: gettext("") would return the PO header."""
    module = ModuleSpec(
        key="test",
        label="Test",
        description="Test module",
        load_routers=list,
        tiles=(OverviewTile("Ohne Text", "/x"),),
    )
    monkeypatch.setattr("tutti.modules.MODULES", (module,))
    token = set_language("en")
    try:
        sections = overview_sections(None, context(Role.MEMBER, ("test",)))
    finally:
        reset_language(token)

    assert sections[0].tiles[0].description == ""


def test_areas_of_a_module_keep_the_order_the_module_lists_them(monkeypatch) -> None:
    """Areas of one module follow its listing, not the order the tiles are met in."""
    module = ModuleSpec(
        key="test",
        label="Test",
        description="Test module",
        load_routers=list,
        overview_areas=(
            OverviewArea("first", "Erstens", "1-circle"),
            OverviewArea("second", "Zweitens", "2-circle"),
        ),
        # The tile of the later area comes first on purpose
        tiles=(
            OverviewTile("B", "/b", area="second"),
            OverviewTile("A", "/a", area="first"),
        ),
    )
    monkeypatch.setattr("tutti.modules.MODULES", (module,))

    sections = overview_sections(None, context(Role.MEMBER, ("test",)))

    assert [section.area.key for section in sections] == ["first", "second"]


def test_area_keys_are_unique_across_modules_and_core() -> None:
    """The native apps recognise areas by key (#668): no two areas share one, core included."""
    keys = [
        area.key for area in (*(a for m in MODULES for a in m.overview_areas), *CORE_OVERVIEW_AREAS)
    ]

    assert all(keys)
    assert {MINE_AREA_KEY, OTHER_AREA_KEY} <= set(keys)
    assert len(keys) == len(set(keys))


def sidebar_keys(ctx: GroupContext) -> list[str]:
    """Lists the keys of the sidebar menus of a context in display order.

    :param ctx: Context to build the sidebar for.
    :return: Keys of ``group_nav_sections``.
    """
    return [section.key for section in group_nav_sections(ctx, "/g/beispiel")]


def test_start_page_areas_follow_the_sidebar_order(monkeypatch) -> None:
    """Sidebar and start page read one order (#735): Für mich, modules, Ausleihe, Weiteres."""
    ctx = context(Role.EDITOR, ("noten", "mine-test"), ("board",))
    # A module that only delivers a personal tile, so "Für mich" has something on the start page
    own = ModuleSpec(
        key="mine-test",
        label="Eigenes",
        description="Delivers a personal tile",
        load_routers=list,
        personal_tiles=lambda db, c: [OverviewTile("Eigene", "/own", icon="person", key="own")],
    )
    monkeypatch.setattr("tutti.modules.MODULES", (*MODULES, own))

    sections = overview_sections(object(), ctx)
    order = section_order(ctx.group)
    sidebar = sidebar_keys(ctx)

    owners = {"music": "noten"}
    areas = [owners.get(section.area.key, section.area.key) for section in sections]
    assert areas == ["mine", "noten", "loans"]
    assert order == ["mine", "noten", "mine-test", "loans", "other"]
    assert areas == [key for key in order if key in areas]
    assert sidebar == [key for key in order if key in sidebar]
    assert sidebar[0] == "mine" and sidebar[-1] == "loans"


def test_the_order_comes_from_one_function(monkeypatch) -> None:
    """Changing ``ordered_modules`` reorders sidebar and start page together (#738 builds on it)."""
    ctx = context(Role.EDITOR, ("noten", "inventar"), ("board",))
    monkeypatch.setattr(
        "tutti.modules.ordered_modules",
        lambda group: tuple(reversed(tuple(m for m in MODULES if m.key in group.enabled_modules))),
    )

    areas = [section.area.key for section in overview_sections(None, ctx)]

    assert areas == ["mine", "inventory", "music", "loans"]
    assert sidebar_keys(ctx) == ["mine", "inventar", "noten", "loans"]


def test_the_loans_area_follows_the_rule_of_the_menu() -> None:
    """ "Ausleihe" has tiles exactly when the menu has entries (#735): not for plain members."""
    member = context(Role.MEMBER, ("noten", "inventar"))
    keeper = context(Role.EDITOR, ("noten", "inventar"))

    assert "loans" not in sidebar_keys(member)
    assert "loans" not in [s.area.key for s in overview_sections(None, member)]
    loans = [s for s in overview_sections(None, keeper) if s.area.key == "loans"]
    assert "loans" in sidebar_keys(keeper)
    assert [(t.title, t.url) for t in loans[0].tiles] == [
        ("Ausgeliehen", "/g/beispiel/loans"),
        ("Nach Person", "/g/beispiel/loans/people"),
    ]
    assert [link.url for link in group_nav_sections(keeper, "/")[-1].links] == [
        tile.url for tile in loans[0].tiles
    ]


def test_every_module_menu_has_an_area_with_a_tile() -> None:
    """Whatever the sidebar shows as a module menu, the start page shows an area for (#735)."""
    everything = context(Role.EDITOR, ("noten", "import", "inventar", "organisation"), ("board",))
    owners = {"music": "noten", "inventory": "inventar", "organisation": "organisation"}

    menus = {key for key in sidebar_keys(everything) if key not in (MINE_AREA_KEY, "loans")}
    areas = {
        owners[s.area.key] for s in overview_sections(None, everything) if s.area.key in owners
    }

    assert menus == areas == {"noten", "inventar", "organisation"}


def test_the_tiles_cover_the_main_entries_of_each_menu() -> None:
    """Each menu entry except "Übersicht" and the personal ones has a tile with its path (#735)."""
    everything = context(Role.EDITOR, ("noten", "import", "inventar", "organisation"), ("board",))
    tile_paths = {
        tile.url.split("?")[0]
        for section in overview_sections(None, everything)
        for tile in section.tiles
    }

    for section in group_nav_sections(everything, "/g/beispiel"):
        if section.key == MINE_AREA_KEY:
            continue
        for link in section.links:
            if link.label == "Übersicht":
                continue
            assert link.url in tile_paths, (section.key, link.label)


def test_a_saved_area_order_is_ignored_but_tile_order_and_hiding_work() -> None:
    """Old layouts with an area order still read; only the tiles follow them (#735)."""
    ctx = context(Role.EDITOR, ("noten", "inventar"), ("board",))
    ctx.membership.overview_prefs = {
        "areas": ["loans", "inventory", "music"],
        "tiles": {"music": ["setlists", "scores"]},
        "hidden": ["folder"],
    }

    sections = overview_sections(None, ctx)

    assert [s.area.key for s in sections] == ["mine", "music", "inventory", "loans"]
    music = [t.key for t in sections[1].tiles]
    # The saved order puts setlists before scores; tiles it does not name follow their predecessor
    assert music.index("setlists") < music.index("scores")
    assert "folder" not in [t.key for s in sections for t in s.tiles]


def test_every_entry_of_for_me_is_a_tile_in_the_same_order() -> None:
    """Each entry of the menu "Für mich" is a tile on the start page, in the same order (#735)."""
    ctx = context(Role.EDITOR, ("noten", "inventar", "organisation"), ("board",))

    menu = next(s for s in group_nav_sections(ctx, "/") if s.key == MINE_AREA_KEY)
    area = next(s for s in overview_sections(None, ctx) if s.area.key == "mine")

    assert [link.label for link in menu.links] == [tile.title for tile in area.tiles]
    assert [link.url for link in menu.links] == [tile.url for tile in area.tiles]
    assert "Meine Mappe" in [tile.title for tile in area.tiles]
    assert all(tile.icon and tile.description for tile in area.tiles)


def test_only_the_api_lists_the_calendar_tile() -> None:
    """The tile comes when asked for (API, #1364); the sidebar never has the entry."""
    ctx = context(Role.EDITOR, ("noten", "inventar", "organisation"), ("board",))

    def titles_of(calendar: bool) -> list[str]:
        mine = next(
            s for s in overview_sections(None, ctx, calendar=calendar) if s.area.key == "mine"
        )
        return [tile.title for tile in mine.tiles]

    assert "Kalender-Abo" in titles_of(True)
    assert "Kalender-Abo" not in titles_of(False)
    links = [link.label for section in group_nav_sections(ctx, "/") for link in section.links]
    assert "Kalender-Abo" not in links


def test_the_importer_without_noten_has_its_own_area_where_the_menu_is() -> None:
    """Without the score archive "Import" is a menu and an area at the same place (#735)."""
    ctx = context(Role.EDITOR, ("import", "inventar"), ("board",))

    sections = overview_sections(None, ctx)
    areas = [s.area.key for s in sections]

    assert "other" not in areas
    imports = next(s for s in sections if s.area.key == "import")
    assert [tile.title for tile in imports.tiles] == ["PDF-Import"]
    order = [k for k in sidebar_keys(ctx) if k in ("import", "inventar")]
    assert [k for k in areas if k in ("import", "inventory")] == ["import", "inventory"]
    assert order == ["import", "inventar"]


def test_plain_member_start_page_tiles_are_reachable_from_the_sidebar() -> None:
    """Every tile of a plain member's start page also stands in the sidebar (#735)."""
    member = context(Role.MEMBER, ("noten", "inventar", "organisation"))
    nav_urls = {link.url for section in group_nav_sections(member, "/") for link in section.links}
    tile_urls = {tile.url for section in overview_sections(None, member) for tile in section.tiles}

    # Filters of a listed page (?status=...) and the Noten start page (the area heading) do not
    # need an entry of their own
    paths = {url.split("?")[0] for url in tile_urls}
    assert paths <= nav_urls | {"/g/beispiel/music"}, paths - nav_urls
    tile_keys = {tile.key for section in overview_sections(None, member) for tile in section.tiles}
    assert not tile_keys & {
        "inventory-scan",
        "inventory-maintenance",
        "inventory-counts",
        "organisation-helpers",
    }
