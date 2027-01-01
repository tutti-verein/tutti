# SPDX-License-Identifier: AGPL-3.0-or-later
"""Module registry: the core reads what each module offers and imports none of its logic.

Every module lives in its own package under ``tutti.modules`` and describes itself with a
``ModuleSpec``: entries for the group navigation, the overview and the administration, its
template folder and a function that returns its routers. Navigation, overview and the router list
of the app are built from these descriptions, so a new module only adds its spec to
``MODULES``.

A group switches modules on and off in its settings (``Group.enabled_modules``). A module that is
off disappears from navigation and overview, and its group routes answer 404, as if it did not
exist. Public routes of a module (share links) are not under a group path and check it themselves.
"""

import logging
import uuid
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, object_session, sessionmaker

from tutti.access import (
    ApiGroupAccess,
    GroupAccess,
    GroupContext,
    RequireApiRight,
    RequireRight,
)
from tutti.accounting_sources.kinds import AccountingSource, AccountingTarget
from tutti.address_book.kinds import AddressBookUse
from tutti.background import BackgroundWorker
from tutti.calendar_feed.kinds import CalendarEntry, CalendarKind
from tutti.change_seq import lock_groups
from tutti.config import Settings
from tutti.disclosure import DisclosureSource
from tutti.display_text import shown
from tutti.erasure import ErasureSource
from tutti.groups.retention import RetentionSource
from tutti.groups.table_export import ModuleTables, TableSchema
from tutti.groups.transfer_kinds import AccountTransfer
from tutti.history.kinds import HistoryKind
from tutti.history.recorded import Recorded
from tutti.home_blocks.kinds import HomeBlock
from tutti.i18n import N_, _
from tutti.links.kinds import LinkKind
from tutti.loans.kinds import LoanKind, ReservationSource, TermsScope
from tutti.models import Group, Instrument, User
from tutti.overview_prefs import merge_order, read_prefs
from tutti.permissions import CORE_PERMISSIONS, GROUP_ADMIN, LOG_READ, ROLES_ADMIN, Permission
from tutti.personal_tasks.kinds import PersonalTaskSource, TaskTarget
from tutti.project_links.kinds import (
    ProjectCosts,
    ProjectDiscussionSource,
    ProjectLetterSource,
    ProjectLinkProvider,
)
from tutti.references.kinds import ReferenceKind
from tutti.stats.charts import OverviewChart
from tutti.stats.figures import OverviewFigure, StatFigure
from tutti.suggest.fields import SuggestField
from tutti.topic_requests.kinds import TopicTarget

logger = logging.getLogger(__name__)

# Path of the list of loans below ``/g/{slug}``, a part of the core
LOANS_PATH = "/loans"
# Path of the open loans per person below ``/g/{slug}`` (#433), shown below "Ausgeliehen"
LOAN_PEOPLE_PATH = "/loans/people"
# Path of the shared address book below ``/g/{slug}`` (#1435), a part of the core
ADDRESSES_PATH = "/addresses"


@dataclass(frozen=True)
class NavEntry:
    """One entry of a module in the group navigation.

    :param key: stable identifier, also used to mark the active area
    :param label: German text shown in the navigation, marked with ``N_`` or ``_l``; the menu
        translates it when it builds the link
    :param icon: name of the icon in the icon set of the interface
    :param path: path below ``/g/{slug}``, starting with a slash
    :param permission: permission that shows the entry, ``None`` for every member of the group
    :param exact: active only on its own path, not on the pages below it (a start page whose
        subpages have entries of their own)
    :param mine: a page about the member's own things, listed in the menu "Für mich" instead of the
        module's menu (#466). With a ``permission`` it is shown to its holders even without the
        module's read permission (``ModuleSpec.load_personal_routers``).
    :param also_active: further paths below ``/g/{slug}`` on which, and below which, the entry
        counts as active: one entry for several pages of the same kind, e.g. "Bestand" for every
        area of the inventory (#466)
    :param any_of: further permissions that show the entry as well as ``permission``: a page
        with sections for several rights, e.g. "Druckvorlagen" of the organisation (#608)
    :param all_of: permissions a member needs besides, each of them: a page that wants more than
        one right, e.g. the import of old books, which sets up and books (#1377)
    :param standalone: an entry of the module's own menu that its holders see without the
        module's read permission, like the regulations of the club for every member (#752). It
        needs a ``permission``; the routes behind it come from ``load_personal_routers``, the
        rest of the module stays closed to the member.
    :param description: one sentence for the tile of an entry with ``mine`` in the API
        (#735), marked with ``N_`` or ``_l``; empty for entries without such a tile
    """

    key: str
    label: str
    icon: str
    path: str
    permission: str | None = None
    exact: bool = False
    mine: bool = False
    also_active: tuple[str, ...] = ()
    any_of: tuple[str, ...] = ()
    all_of: tuple[str, ...] = ()
    standalone: bool = False
    description: str = ""

    def visible_to(self, ctx: GroupContext) -> bool:
        """Tells whether the permissions of a member show the entry.

        :param ctx: Group context of the request.
        :return: ``True`` without a permission or when the member holds one of them, and all of
            ``all_of``.
        """
        wanted = (self.permission, *self.any_of) if self.permission else self.any_of
        return (not wanted or any(ctx.can(each) for each in wanted)) and all(
            ctx.can(each) for each in self.all_of
        )


@dataclass(frozen=True)
class ModuleRole:
    """A ready-made role of a module: it holds every permission of the module.

    Modules that belong together name the same key, their permissions then end up in one role
    (the import is a tool of the score archive, so both fill "Notenwart"). A module may also fill
    the role of another one with a few of its permissions through ``only`` (the bookkeeping gives
    the role "Organisation" the budget, the member records give the "Kassier" the fees, #691).

    :param key: Key of the standard role in every group, at most 16 characters.
    :param name: German name of the role.
    :param without: Permission keys of the module the role does not hold (the member records
        keep ``mitglieder.beitraege`` from the "Mitgliederwart", #708).
    :param only: Permission keys of the module the role holds, ``None`` for all of them.
    """

    key: str
    name: str
    without: frozenset[str] = frozenset()
    only: frozenset[str] | None = None

    def granted(self, permissions: Iterable[Permission]) -> frozenset[str]:
        """Picks the permissions of a module the role holds.

        :param permissions: Permissions the module announces.
        :return: Their keys, narrowed to ``only`` and without those in ``without``.
        """
        keys = frozenset(permission.key for permission in permissions)
        return (keys if self.only is None else keys & self.only) - self.without


@dataclass(frozen=True)
class OverviewArea:
    """A heading of the overview of a group that gathers related tiles (#668).

    The core knows "Für mich", "Ausleihe" and "Weiteres"; modules bring their own through
    ``ModuleSpec.overview_areas`` and name them in their tiles. An area without a visible
    tile is not shown. The position of an area is not a property of the area: it follows the order
    of the sidebar (``section_order``), the areas of one module in the order the module lists them.

    :param key: stable identifier that ``OverviewTile.area`` refers to
    :param title: heading of the area, marked with ``N_`` or ``_l``
    :param icon: name of the icon in the icon set of the interface
    """

    key: str
    title: str
    icon: str


# Key of the area for the member's own things, where tiles of ``personal_tiles`` land by default
MINE_AREA_KEY = "mine"
# Key of the area that catches tiles naming an area nobody registered
OTHER_AREA_KEY = "other"
# Key of the core area (and sidebar menu) "Ausleihe", the loans of all modules (#735)
LOANS_AREA_KEY = "loans"
# Areas of the core; where they stand is decided by ``section_order``, not by the list here
CORE_OVERVIEW_AREAS = (
    OverviewArea(MINE_AREA_KEY, N_("Für mich"), "person"),
    OverviewArea(LOANS_AREA_KEY, N_("Ausleihe"), "box-arrow-up-right"),
    OverviewArea(OTHER_AREA_KEY, N_("Weiteres"), "three-dots"),
)


@dataclass(frozen=True)
class OverviewTile:
    """One tile of a module in the overview of a group (``GET …/overview``).

    :param label: title of the tile
    :param path: path below ``/g/{slug}``, may carry a query string
    :param permission: permission that shows the tile, ``None`` for every member of the group
    :param icon: name of the icon in the icon set of the interface
    :param description: one short sentence under the title, marked with ``N_`` or ``_l``
    :param area: key of the ``OverviewArea`` the tile is listed under. Empty: a personal tile
        (``personal_tiles``, the member's own things) goes under "Für mich", else "Weiteres".
    :param key: stable identifier of the tile, unique among all tiles; the native apps (#668)
        recognise a tile by it across releases, so it never changes once published
    """

    label: str
    path: str
    permission: str | None = None
    icon: str = "grid"
    description: str = ""
    area: str = ""
    key: str = ""


# The tiles of the area "Ausleihe", shown under the same rule as the menu (``may_see_loans``)
LOAN_TILES = (
    OverviewTile(
        N_("Ausgeliehen"),
        LOANS_PATH,
        icon="box-arrow-up-right",
        description=N_("Alles, was gerade ausgegeben ist, aus allen Modulen."),
        area=LOANS_AREA_KEY,
        key="loans",
    ),
    OverviewTile(
        N_("Nach Person"),
        LOAN_PEOPLE_PATH,
        icon="people",
        description=N_("Was jede Person gerade ausgeliehen hat."),
        area=LOANS_AREA_KEY,
        key="loan-people",
    ),
)

# The tile of the address book, in the area of the module whose menu has its entry
# (``address_book_host``) and under the same rule (``may_read_addresses``)
ADDRESSES_TILE = OverviewTile(
    N_("Adressbuch"),
    ADDRESSES_PATH,
    icon="person-rolodex",
    description=N_("Andere Vereine, Firmen und Stellen mit ihrer Anschrift."),
    key="addresses",
)


@dataclass(frozen=True)
class OverviewLink:
    """A tile as the overview lists it: translated, with the full path.

    :param title: translated title
    :param url: full path including ``/g/{slug}``
    :param icon: name of the icon
    :param description: translated short sentence, may be empty
    :param key: stable identifier of the tile
    :param hidden: the member hid the tile in their overview (#672); only set when the
        overview is built with ``include_hidden``
    """

    title: str
    url: str
    icon: str
    description: str
    key: str = ""
    hidden: bool = False


@dataclass(frozen=True)
class OverviewSection:
    """One area of the overview with the tiles the member sees in it.

    :param area: the area (heading and icon)
    :param tiles: tiles in registry order, never empty
    """

    area: OverviewArea
    tiles: tuple[OverviewLink, ...]

    @property
    def title(self) -> str:
        """Gives the heading of the area in the language of the current request.

        :return: Translated title.
        """
        return shown(self.area.title)


class ModuleNeededError(Exception):
    """A module may not be switched off or taken along right now; ``str()`` is the message.

    Raised by the hooks ``check_disable`` and ``check_leave_account`` of a module, with an
    ``api_code`` (``error_codes.coded``). Its field is the choice of the modules of a group; a move
    to another account names its own.
    """

    field = "modules"


@dataclass(frozen=True)
class AccountPage:
    """A page of a module about a whole account, for its owners and the app admins (#1390).

    :param label: Name of the page.
    :param description: One sentence on what it is for.
    :param icon: Name of the icon.
    :param path: Path below ``/accounts/{account_id}``; its router is a public one of the module.
    """

    label: str
    description: str
    icon: str
    path: str


@dataclass(frozen=True)
class AdmissionButton:
    """What the button "Aufnehmen" of one signed-in user brings into the dialog (#1375).

    :param values: Fields of the form by name (``data-values`` of ``dialog-fill.js``).
    :param texts: Texts of the dialog by name (``data-texts``).
    :param parts: Parts of the dialog to show, separated by spaces (``data-parts``).
    :param note: Line below the name on the page, empty for none.
    """

    values: Mapping[str, str]
    texts: Mapping[str, str]
    parts: str = ""
    note: str = ""


@dataclass(frozen=True)
class MemberAdmission:
    """The dialog of the module that keeps the members, for taking somebody in (#1375).

    :param template: Template of the dialog, included once by the member page of the group; its
        modal has the id ``admission-modal``.
    :param scripts: Scripts it needs, as paths below ``static``.
    :param context: What the template reads as ``admission.context``, with ``action``, the address
        of the form.
    :param buttons: Button by id of the user; users without one cannot be taken in right now, the
        template says why.
    """

    template: str
    scripts: tuple[str, ...]
    context: Mapping[str, Any]
    buttons: Mapping[uuid.UUID, AdmissionButton]


@dataclass(frozen=True)
class ModuleSpec:
    """Description of a module as the core sees it.

    :param key: stable identifier of the module
    :param label: name of the module in the interface
    :param description: one sentence for the module switch in the settings of the group
    :param load_routers: returns the routers of the module below ``/g/{slug}``; called once when the
        app is built, so importing the module package does not pull in its routes. They are only
        reachable while the group has the module switched on.
    :param load_api_routers: returns the JSON routers of the module below ``/api/v1/g/{slug}``,
        called once when the app is built. They are only reachable while the group has the module
        switched on, exactly like the page routers.
    :param load_public_routers: returns routers outside of a group path, such as share links. The
        module checks the switch itself, because the group is only known from the object.
    :param workers: returns the background workers of the module, not started; they run in the web
        process or, with ``IMPORT_WORKER`` off, in the worker process (``tutti.worker``). The core
        knows nothing about what a module runs
    :param permissions: permissions the module announces; roles of a group can grant them, the
        standard roles hold them as marked (see ``tutti.permissions``). Keys start with the
        module key, ``<key>.<action>``.
    :param roles: ready-made roles the module fills: usually one with all its permissions, more
        when the work is split (the bookkeeping has "Kassier" and "Kassenprüfer", #691); empty for
        none
    :param single_group: the data belongs to a legal entity of the account and only one of the
        groups that share its books, the leading one, may have the module switched on; its roles
        apply (the bookkeeping, #691, #1389). The rule lives in ``tutti.modules.leading``.
    :param read_permission: permission every route of the module below a group needs (the module's
        "read" right), ``None`` when the module has none. A member without it gets 403 and does
        not see the module in navigation and overview.
    :param default_enabled: whether a newly created group starts with the module switched on
    :param nav: entries for the daily work, in display order; they form the folding menu of the
        module in the sidebar, titled with ``label`` (entries with ``mine`` go to "Für mich")
    :param nav_icon: icon of that menu, all that is left of it in the icon rail
    :param nav_menu: key of another module whose menu takes the entries while it is switched on
        (the PDF import belongs to "Noten"), ``None`` for a menu of its own
    :param tiles: tiles for the overview of the API, in display order
    :param account_pages: pages about the whole account, linked from the page of the account and its
        page in the app administration (#1390)
    :param page_note: short text above the pages of the module, called with the group and the path
        below ``/g/{slug}``; ``None`` for a page without one. The bookkeeping names the legal entity
        there when an account has several (#1390).
    :param admin_nav: pages that set the module up (categories, imports, shares), shown in the
        administration of the group as a section titled with ``label`` (#466); paths are below
        ``/g/{slug}`` like those of ``nav``
    :param template_dir: folder with the templates of the module, searched after the core templates
    :param template_globals: names the templates of the module use besides those of the core
        (``tutti.templating``), known to every template
    :param template_filters: the same for filters, by the name behind the ``|``
    :param stat_figures: figures the module announces for the statistics, in display order; keys
        start with the module key (see ``tutti.stats.figures``)
    :param stat_snapshot: computes the snapshot figures (those of ``stat_figures`` that are not
        additive) of one group, called every night for groups that have the module on; returns
        the values by key. Counting figures are added with ``tutti.stats.daily.bump`` instead.
    :param suggest_fields: fields whose input suggests existing values (see ``tutti.suggest``)
    :param history_kinds: kinds of objects whose history the module records (see
        ``tutti.history``); the module writes the events itself
    :param recorded: Tables without a history of their own, e.g. settings and catalogues, whose
        changes are written while they are flushed (``history/recorded.py``); their kinds stand in
        ``history_kinds``.
    :param separate_logs: Pages with a log of the module that does not stand in the change log of
        the group (#1458, who looked at bank data); that page links to them.
    :param loan_kinds: kinds of objects the module lends (see ``tutti.loans``); a module with
        loan kinds also gets the entries "Ausgeliehen" and "Nach Person" in the navigation
    :param link_kinds: kinds of objects with a short link and QR code (see ``tutti.links``)
    :param overview_figures: counts the current figures for the start page of the module (see
        ``OverviewFigure``), called when that page is opened; the core shows only those whose
        permission the member holds. ``None`` for a module without figures.
    :param overview_charts: draws the current charts of the module (see ``OverviewChart``):
        spending by month and what falls due, counted live like the figures, shown on its start
        page and on the statistics page with the same permission filter. The third argument
        tells whether the member may see a permission (``None`` = read right); the module skips
        the queries of charts nobody looking may see. ``None`` for a module without charts.
    :param account_transfer: how the module's data travels with the export and import of an
        account (see ``tutti.groups.transfer_kinds``); ``None`` for a module whose data does not.
    :param housekeeping: nightly cleanup of the module across all groups (e.g. deleting old
        uploads), called with a session and the settings before the quotas are reconciled, so
        the counters already see what it removed. It commits itself; a failure is logged and
        does not stop the other modules. ``None`` for a module without one.
    :param retention: tells what an account has to keep by law, so it is not deleted before
        (``groups/retention.py``, #695); ``None`` for a module without such data.
    :param disclosure: What the module holds about a person of the card index, for the file the club
        hands out on request (#1067), see ``tutti.disclosure``. Asked even while the module is
        switched off, the data are still there. ``None`` for a module without personal data
        that point at the card index.
    :param erasure: What happens to those data when the card index deletes the person or erases
        their data (#1152), see ``tutti.erasure``: found before for the dialog, then cleared.
        Asked even while the module is switched off. ``None`` for a module that keeps nothing, or
        for reasons of its own (the books, #695).
    :param load_personal_routers: returns page routers about the member's own things below
        ``/g/{slug}``, e.g. the items issued to them (#210). They only need the module switched
        on, not its read permission, so every route checks a permission of its own. They come
        before the other routers of the module, whose paths would catch theirs otherwise.
    :param load_personal_api_routers: the same for the API below ``/api/v1/g/{slug}``.
    :param shop_permission: permission that lets a member maintain the shop list of the group
        (``/g/{slug}/admin/shops``, #490) because the module records purchases; ``None`` for a
        module without purchase data. The list is shared by all modules.
    :param address_book: rights of the module on the shared address book of the group (#1435) and
        what it does when an entry changes; ``None`` for a module that writes to nobody.
    :param overview_areas: headings the module adds to the overview; its ``tiles`` name them
        through ``OverviewTile.area`` (#668). Areas of several modules share one list.
    :param personal_tiles: tiles for the overview that depend on the member's own data
        (e.g. "Meine Ausrüstung" only while something is issued), called when that page is
        opened; shown whether or not the member may read the module.
    :param reservations: Lets the module reserve objects of other modules for a period (#453,
        projects of the organisation reserve inventory items); the core asks it before an object
        of a reservable loan kind goes out. ``None`` for a module that reserves nothing.
    :param reference_kinds: Kinds of objects other modules may refer to (#453, the setlists of
        the score archive for projects), see ``tutti.references.kinds``.
    :param calendar_kinds: Kinds of entries the module offers for the personal calendar
        subscription (#604), each with the permission it needs or none; see ``tutti.calendar_feed``.
    :param calendar_entries: Builds the member's entries of one group for the kinds given (only
        chosen kinds open to the member there, of a module the group has on).
        Called on every fetch of the feed; ``None`` for a module without calendar kinds.
    :param personal_tasks: The member's own open tasks for the shared list "Alle meine Aufgaben"
        (#597), with the permission that gives them; the page and the API of the core collect them
        from all modules, so no module imports another. Working on a task stays with the module
        (``PersonalTask.path``). ``None`` for a module without tasks of its own.
    :param home_blocks: Blocks of the module on the start page "Für mich" of a group (#1365, the
        member's next shifts, minutes to sign), see ``tutti.home_blocks``. The core adds the block
        of the tasks from ``personal_tasks``. Empty for a module without own things worth a block.
    :param task_target: Accepts a task handed over from another module (#597, the committee hands
        tasks to a project of the organisation), see ``tutti.personal_tasks``. ``None`` for a
        module that takes none.
    :param project_links: Lets other modules link and read the projects of this module (#772, the
        committee links agenda items and decisions to projects of the organisation); see
        ``tutti.project_links``. ``None`` for a module without projects.
    :param project_discussions: Tells a project where the minutes dealt with it (#772, the
        organisation shows "Besprochen im Ausschuss"); ``None`` for a module without minutes.
    :param project_letters: Tells a project which letters of the committee belong to it (#1433);
        ``None`` for a module without letters.
    :param project_costs: Lets a project be a cost center of the books (#693); asked while any group
        of the club has the module on. ``None`` for every other module.
    :param accounting_sources: What the module spends money on (#697, bought score sets, items and
        their repairs): the bookkeeping gets a proposal for an entry when one is saved, see
        ``tutti.accounting_sources``. Empty for a module that buys nothing.
    :param accounting_target: Turns those sources into proposals; only the bookkeeping has one.
    :param topic_target: Accepts a topic handed over from another module (#717, the card index
        notes the honours of a year as a topic for the committee), see ``tutti.topic_requests``.
        ``None`` for a module that takes none.
    :param table_export: Describes everything the module stores as tables for the readable export
        (#728, `tables/` of the account export, XLSX and CSV): called with the group, returns the
        tables (`ExportTable.from_schema(schema, rows)`, one row per record with its `id`) and the
        files they refer to. Without secrets and identity provider data. `None` for a module that
        exports no tables.
    :param table_schemas: The schemas of those tables without data, so the documentation test can
        compare every column with `docs/export.md`.
    :param export_permission: Permission that lets a member export this module alone from the
        administration (#728, page ``/admin/export/<key>``): the module's setup right. ``None``
        for a module that cannot be exported on its own.
    :param export_rights: Restricted permissions the export of this module looks at (e.g. the
        right for confidential items): the export job stores which of them the requester held,
        so a finished archive holds only what that person may read. The account export ignores
        them and holds everything.
    :param export_restrict: Row filter of the module for that export: gets the tables and the
        test "does the requester hold this permission" and returns them without what they may not
        read (``table_export.restrict`` drops declared tables, columns and files, this hook drops
        rows, such as confidential ones). ``None`` for a module without restricted rows.
    :param on_enable: Called when a group switches the module from off to on (``switch_modules``),
        e.g. to create default values; must be safe to call again. Not called for a module that was
        on already. ``None`` for a module with nothing to set up.
    :param check_disable: Called before a group switches the module from on to off (#1110), with the
        group locked: raises ``ModuleNeededError`` with the reason when that would hurt somebody
        else, e.g. a partner group that could not take back what it has issued. ``None`` for a
        module that can always go off.
    :param check_leave_account: Called before a group moves to another account (#1189), with the
        group locked, also while the module is off: raises ``ModuleNeededError`` when something
        shared with a partner group would be cut off by it. ``None`` for a module that shares
        nothing between groups.
    :param on_disable: Called when a group switches the module from on to off (``switch_modules``),
        e.g. to hand over what the module kept up to date by itself (#713: register memberships
        become manual ones); must be safe to call again. ``None`` for a module with nothing to do.
    :param on_leave_account: Called before a group moves to another account (#1041), after the
        module was switched off there: a module that sets it keeps its data in the account, so
        nothing of the group and nothing in the account may point across afterwards. Also called
        while the module is off. ``None`` for a module whose data moves along with the group.
    :param only_group_with_data: Tells whether a group is the last one that reaches data of the
        module which stays in the account (#1100), e.g. books that are set up; it does not leave
        them behind. ``None`` for a module whose data moves along with the group.
    :param on_login: Called with every login of a user, once the user is saved (#713, #1213), e.g.
        to bring memberships up to date; a failure is logged and never stops the login.
        ``None`` for a module that has nothing to do at login.
    :param manages_members: Tells that the module keeps the memberships of the groups that have it
        switched on (#713, the card index adds and ends them); taking members in by hand is refused
        there (``members_managed_by``). ``False`` for every other module.
    :param member_sheet_links: Links to the sheet of each member the module manages (#714): called
        with the database session, the group context of the viewer and the membership ids, returns
        the URL by membership id. Only members the module knows and the viewer may read get one,
        so the core shows a link where one comes back and a plain badge otherwise (see
        ``member_sheet_links``). ``None`` for a module that has no such sheets.
    :param member_admission: The dialog that takes a signed-in user into a group whose members the
        module manages (#1375), called with the database session, the group context of the viewer
        and the users the member page offers. It returns ``None`` when the viewer lacks the rights,
        and is ``None`` itself for a module without such a dialog.
    :param suggested_instruments: Instruments the module knows for a member and their profile in the
        group lacks (#721), offered on the profile page. ``None`` for a module that knows none.
    """

    key: str
    label: str
    description: str
    load_routers: Callable[[], list[APIRouter]]
    load_public_routers: Callable[[], list[APIRouter]] = lambda: []
    load_api_routers: Callable[[], list[APIRouter]] = lambda: []
    workers: Callable[[sessionmaker[Session], Settings], Sequence[BackgroundWorker]] = (
        lambda factory, settings: ()
    )
    permissions: tuple[Permission, ...] = ()
    roles: tuple[ModuleRole, ...] = ()
    single_group: bool = False
    read_permission: str | None = None
    default_enabled: bool = False
    nav: tuple[NavEntry, ...] = ()
    nav_icon: str = "grid"
    nav_menu: str | None = None
    tiles: tuple[OverviewTile, ...] = ()
    overview_areas: tuple[OverviewArea, ...] = ()
    admin_nav: tuple[NavEntry, ...] = ()
    account_pages: tuple[AccountPage, ...] = ()
    page_note: Callable[[Session, Group, str], str | None] | None = None
    template_dir: Path | None = field(default=None)
    template_globals: Mapping[str, object] = field(default_factory=dict)
    template_filters: Mapping[str, Callable[..., object]] = field(default_factory=dict)
    stat_figures: tuple[StatFigure, ...] = ()
    stat_snapshot: Callable[[Session, Group], Mapping[str, int]] | None = None
    suggest_fields: tuple[SuggestField, ...] = ()
    history_kinds: tuple[HistoryKind, ...] = ()
    recorded: tuple[Recorded, ...] = ()
    separate_logs: tuple[NavEntry, ...] = ()
    loan_kinds: tuple[LoanKind, ...] = ()
    link_kinds: tuple[LinkKind, ...] = ()
    overview_figures: Callable[[Session, Group], list[OverviewFigure]] | None = None
    overview_charts: (
        Callable[[Session, Group, Callable[[str | None], bool]], list[OverviewChart]] | None
    ) = None
    account_transfer: AccountTransfer | None = None
    housekeeping: Callable[[Session, Settings], object] | None = None
    retention: RetentionSource | None = None
    disclosure: DisclosureSource | None = None
    erasure: ErasureSource | None = None
    load_personal_routers: Callable[[], list[APIRouter]] = lambda: []
    load_personal_api_routers: Callable[[], list[APIRouter]] = lambda: []
    personal_tiles: Callable[[Session, GroupContext], list[OverviewTile]] | None = None
    shop_permission: str | None = None
    address_book: AddressBookUse | None = None
    reservations: ReservationSource | None = None
    reference_kinds: tuple[ReferenceKind, ...] = ()
    calendar_kinds: tuple[CalendarKind, ...] = ()
    calendar_entries: (
        Callable[[Session, GroupContext, frozenset[str]], list[CalendarEntry]] | None
    ) = None
    personal_tasks: PersonalTaskSource | None = None
    home_blocks: tuple[HomeBlock, ...] = ()
    task_target: TaskTarget | None = None
    project_links: ProjectLinkProvider | None = None
    topic_target: TopicTarget | None = None
    project_discussions: ProjectDiscussionSource | None = None
    project_letters: ProjectLetterSource | None = None
    project_costs: ProjectCosts | None = None
    accounting_sources: tuple[AccountingSource, ...] = ()
    accounting_target: AccountingTarget | None = None
    table_export: Callable[[Session, Group], ModuleTables] | None = None
    table_schemas: tuple[TableSchema, ...] = ()
    export_permission: str | None = None
    export_rights: tuple[str, ...] = ()
    export_restrict: Callable[[ModuleTables, Callable[[str | None], bool]], ModuleTables] | None = (
        None
    )
    on_enable: Callable[[Session, Group], None] | None = None
    check_disable: Callable[[Session, Group], None] | None = None
    check_leave_account: Callable[[Session, Group], None] | None = None
    on_disable: Callable[[Session, Group], None] | None = None
    on_leave_account: Callable[[Session, Group], None] | None = None
    only_group_with_data: Callable[[Session, Group], bool] | None = None
    on_login: Callable[[Session, User], None] | None = None
    manages_members: bool = False
    member_sheet_links: (
        Callable[[Session, GroupContext, set[uuid.UUID]], dict[uuid.UUID, str]] | None
    ) = None
    member_admission: (
        Callable[[Session, GroupContext, Sequence[User]], MemberAdmission | None] | None
    ) = None
    suggested_instruments: Callable[[Session, Group, User], list[Instrument]] | None = None


def _registered_modules() -> tuple[ModuleSpec, ...]:
    """Collects the specs of all modules.

    Imported here and not at module level, so a module package may use the dataclasses above.

    :return: specs in the order the navigation shows them
    """
    from tutti.modules.ausschuss import MODULE as AUSSCHUSS
    from tutti.modules.buchhaltung import MODULE as BUCHHALTUNG
    from tutti.modules.importer import MODULE as IMPORT
    from tutti.modules.inventar import MODULE as INVENTAR
    from tutti.modules.mitglieder import MODULE as MITGLIEDER
    from tutti.modules.noten import MODULE as NOTEN
    from tutti.modules.organisation import MODULE as ORGANISATION

    return (NOTEN, IMPORT, INVENTAR, ORGANISATION, AUSSCHUSS, MITGLIEDER, BUCHHALTUNG)


MODULES: tuple[ModuleSpec, ...] = _registered_modules()


def recorded_tables() -> tuple[Recorded, ...]:
    """Lists the tables whose changes are recorded while they are flushed (#1458).

    :return: Those of the core and of every module, switched on or not.
    """
    # Imported here: the kinds of the core read the scopes of the modules
    from tutti.history.core_kinds import CORE_TABLES

    return CORE_TABLES + tuple(table for module in MODULES for table in module.recorded)


def default_enabled_modules() -> list[str]:
    """Lists the modules a newly created group starts with.

    :return: keys in registry order
    """
    return [module.key for module in MODULES if module.default_enabled]


def all_permissions() -> tuple[Permission, ...]:
    """Lists every permission a role can grant: those of the core and of all modules.

    :return: Core permissions first, then those of the modules in registry order.
    """
    return CORE_PERMISSIONS + tuple(
        permission for module in MODULES for permission in module.permissions
    )


def module_roles() -> dict[str, tuple[str, frozenset[str]]]:
    """Collects the ready-made roles of the modules with the permissions they hold.

    Which permissions of a module a role holds is decided by ``ModuleRole.granted``: all of them,
    less those in ``without`` (the "Mitgliederwart" lacks ``mitglieder.beitraege``, #708), or only
    those in ``only``.

    :return: Name and permission keys by role key, in registry order; modules naming the same
        key share one role.
    """
    roles: dict[str, tuple[str, frozenset[str]]] = {}
    for module in MODULES:
        for role in module.roles:
            name, held = roles.get(role.key, (role.name, frozenset()))
            roles[role.key] = (name, held | role.granted(module.permissions))
    return roles


def permission_sections(group: Group) -> list[tuple[str, tuple[Permission, ...]]]:
    """Groups the grantable permissions by area for the role administration.

    :param group: Group whose enabled modules decide which module permissions are offered.
    :return: Pairs of area label and permissions: the core first, then each enabled module.
    """
    sections: list[tuple[str, tuple[Permission, ...]]] = [(_("Gruppe"), CORE_PERMISSIONS)]
    sections.extend(
        (shown(module.label), module.permissions)
        for module in enabled_modules(group)
        if module.permissions
    )
    return sections


def module_enabled(group: Group, key: str) -> bool:
    """Tells whether a group has a module switched on.

    :param group: Group to ask.
    :param key: Key of the module.
    :return: ``True`` when the key is in the list of the group.
    """
    return key in group.enabled_modules


def switch_modules(
    db: Session, group: Group, keys: Collection[str], keep_needed: Collection[str] = ()
) -> list[str]:
    """Sets the modules a group has switched on and runs the `on_enable` and `on_disable` hooks.

    The place where a module goes from off to on, so the hook runs for every way of switching;
    the import of an account sets the modules with the group and calls ``run_enable_hooks``
    itself. Only a real change calls a hook; a module that was on already is left alone, and
    the `on_disable` hook of a module that goes from on to off runs after the switch. A module with
    ``single_group`` goes on only in the group that leads its books (``leading.claim``). Flushed,
    not committed.

    :param db: Database session.
    :param group: The group.
    :param keys: Keys of the modules that are to be on; unknown keys are ignored.
    :param keep_needed: Keys of modules nobody chose to switch off. One of them that may not go off
        right now stays on instead of refusing the change (#1110).
    :return: Keys of the modules that were switched on just now, in registry order.
    :raises ModuleTakenError: when another group with the same books leads one of the modules;
        nothing is switched then.
    :raises GroupMovedError: when the group has just moved to another account.
    :raises ModuleNeededError: when a module may not go off right now (``check_disable``); nothing
        is switched then either.
    """
    # Imported here: ``leading`` reads the registry
    from tutti.groups.account_lock import GroupMovedError, has_moved, stay_in_account
    from tutti.loans.erasure import lock_noted_loans
    from tutti.loans.service import REGISTER_MODULE
    from tutti.modules.leading import claim

    # Before the row of the group: a hook may fill the card index, which waits for a move (#1100)
    stay_in_account(db, group.account_id)
    if has_moved(db, group, group.account_id):
        # Else the group would lead a module of the account it has left
        raise GroupMovedError
    with db.no_autoflush:
        # It may have got other books meanwhile, then it would lead the former ones (#1389)
        db.refresh(group, ["accounting_books_id"])
    before = set(group.enabled_modules or [])
    for module in MODULES:
        # Also for a module that seems to be on: it may have moved to another group since the
        # group was read, and saving the old list would switch it on in both
        if module.single_group and module.key in keys:
            claim(db, group, module)
    if REGISTER_MODULE in keys and REGISTER_MODULE not in before:
        # After the leading entries and before the groups, the order of ``change_seq``
        lock_noted_loans(db, group)
    asked = [
        module
        for module in MODULES
        if module.check_disable and module.key in before and module.key not in keys
    ]
    kept = set()
    if asked:
        # Whoever uses something of the group holds it too, so nothing comes in between. With the
        # other groups of the account, as in a move: the switch gives those that share something
        # with it a new change number, and groups are locked by id (#1204). After the leading
        # entries above, as when a module moves to another group (``set_leading_group``)
        lock_groups(db, db.scalars(select(Group.id).filter_by(account_id=group.account_id)).all())
        for module in asked:
            try:
                module.check_disable(db, group)
            except ModuleNeededError:
                if module.key not in keep_needed:
                    raise
                kept.add(module.key)
    group.enabled_modules = [
        module.key for module in MODULES if module.key in keys or module.key in kept
    ]
    db.flush()
    started = [
        module.key
        for module in MODULES
        if module.key in group.enabled_modules and module.key not in before
    ]
    stopped = [
        module.key
        for module in MODULES
        if module.key in before and module.key not in group.enabled_modules
    ]
    run_enable_hooks(db, group, started)
    run_disable_hooks(db, group, stopped)
    return started


def run_enable_hooks(db: Session, group: Group, keys: Collection[str]) -> None:
    """Runs the `on_enable` hook of the given modules, in registry order.

    :param db: Database session.
    :param group: The group that has just switched the modules on (flushed, with an account).
    :param keys: Keys of the modules that went from off to on; others are ignored.
    """
    for module in MODULES:
        if module.key in keys and module.on_enable is not None:
            module.on_enable(db, group)


def run_disable_hooks(db: Session, group: Group, keys: Collection[str]) -> None:
    """Runs the `on_disable` hook of the given modules, in registry order.

    :param db: Database session.
    :param group: The group that has just switched the modules off (flushed).
    :param keys: Keys of the modules that went from on to off; others are ignored.
    """
    for module in MODULES:
        if module.key in keys and module.on_disable is not None:
            module.on_disable(db, group)


def run_login_hooks(db: Session, user: User) -> None:
    """Runs the `on_login` hook of every module for a user who has just logged in (#713).

    The transaction holds no lock yet (#1213). Each hook runs in a savepoint: a failure is logged
    and undone, so a broken module never keeps anybody from logging in.

    :param db: Database session of the login; the caller commits.
    :param user: The user who logged in.
    """
    for module in MODULES:
        if module.on_login is None:
            continue
        try:
            with db.begin_nested():
                module.on_login(db, user)
        except Exception:  # noqa: BLE001 - the login must go through whatever a module does
            logger.exception("Login hook of module %s failed", module.key)


def members_managed_by(group: Group) -> ModuleSpec | None:
    """Names the module that keeps the memberships of a group, if one does (#713).

    :param group: Group to ask.
    :return: The first module the group has on whose ``manages_members`` is set, ``None`` when the
        board takes members in by hand.
    """
    return next(
        (module for module in enabled_modules(group) if module.manages_members),
        None,
    )


def member_sheet_links(
    db: Session, ctx: GroupContext, membership_ids: set[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """Collects the links to the sheets of members from the module that manages them (#714).

    :param db: Database session of the request.
    :param ctx: Group context of the viewer.
    :param membership_ids: Memberships of the group.
    :return: URL by membership id; empty when no module manages the members or the viewer may
        not read the sheets.
    """
    module = members_managed_by(ctx.group)
    if module is None or module.member_sheet_links is None or not membership_ids:
        return {}
    return module.member_sheet_links(db, ctx, membership_ids)


def member_admission(
    db: Session, ctx: GroupContext, users: Sequence[User]
) -> MemberAdmission | None:
    """Asks the module that manages the members for its dialog to take somebody in (#1375).

    :param db: Database session of the request.
    :param ctx: Group context of the viewer.
    :param users: The signed-in users the member page offers.
    :return: The dialog, ``None`` when no module manages the members or the viewer lacks the rights.
    """
    module = members_managed_by(ctx.group)
    if module is None or module.member_admission is None:
        return None
    return module.member_admission(db, ctx, users)


def suggested_instruments(db: Session, group: Group, user: User) -> list[Instrument]:
    """Collects the instruments the modules of a group suggest for a member's profile (#721).

    :param db: Database session of the request.
    :param group: The group the profile belongs to.
    :param user: The member.
    :return: The instruments, empty when no module knows one the profile lacks.
    """
    return [
        instrument
        for module in enabled_modules(group)
        if module.suggested_instruments is not None
        for instrument in module.suggested_instruments(db, group, user)
    ]


def enabled_modules(group: Group) -> tuple[ModuleSpec, ...]:
    """Lists the modules a group has switched on.

    :param group: Group to ask.
    :return: Specs in registry order; keys without a module are ignored.
    """
    return tuple(module for module in MODULES if module_enabled(group, module.key))


def reject_unless_usable(ctx: GroupContext, key: str) -> None:
    """Applies the two checks every module route gets: switch and read permission.

    :param ctx: Group context of the request.
    :param key: Key of the module.
    :raises HTTPException: 404 when the group has the module switched off, 403 when the module
        has a read permission the user's roles lack.
    """
    if not module_enabled(ctx.group, key):
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    spec = next((module for module in MODULES if module.key == key), None)
    if spec is not None and spec.read_permission and not ctx.can(spec.read_permission):
        raise HTTPException(status.HTTP_403_FORBIDDEN)


def usable_modules(ctx: GroupContext) -> tuple[ModuleSpec, ...]:
    """Lists the modules the group has on and the user may read.

    :param ctx: Group context of the request.
    :return: Specs in registry order.
    """
    return tuple(
        module
        for module in enabled_modules(ctx.group)
        if module.read_permission is None or ctx.can(module.read_permission)
    )


def module_of(key: str) -> ModuleSpec | None:
    """Finds a module by its key.

    :param key: Key of the module.
    :return: Its spec, ``None`` for an unknown key.
    """
    return next((module for module in MODULES if module.key == key), None)


def module_readable(ctx: GroupContext, key: str) -> bool:
    """Tells whether the group has a module on and the user may read it.

    Modules that refer to objects of another module (#453) show those references only then.

    :param ctx: Group context of the request.
    :param key: Key of the module.
    :return: ``True`` when the module is on and its read permission (if any) is held.
    """
    spec = module_of(key)
    if spec is None or not module_enabled(ctx.group, key):
        return False
    return spec.read_permission is None or ctx.can(spec.read_permission)


def reservable_kind(ctx: GroupContext, key: str) -> LoanKind | None:
    """Finds a loan kind whose objects may be reserved, while the user may read its module (#453).

    :param ctx: Group context of the request.
    :param key: Loan kind, ``<module>.<object>``.
    :return: The kind, ``None`` when it is unknown, not reservable, its module is off or the user
        may not read it.
    """
    for module in usable_modules(ctx):
        for kind in module.loan_kinds:
            if kind.key == key and kind.reservable:
                return kind
    return None


def usable_reference_kind(ctx: GroupContext, key: str) -> ReferenceKind | None:
    """Finds a kind of reference whose module is on and whose permission the user holds (#453).

    :param ctx: Group context of the request.
    :param key: Kind, ``<module>.<object>``.
    :return: The kind, ``None`` otherwise; references of it are then not shown.
    """
    for module in usable_modules(ctx):
        for kind in module.reference_kinds:
            if kind.key == key and ctx.can(kind.permission):
                return kind
    return None


def require_module(key: str) -> Callable[..., None]:
    """Creates the dependency that lets a route through only while its group uses the module.

    It builds on ``GroupAccess``, so a visitor who is not logged in is sent to the login and an
    outsider gets the usual 404 first. Only members learn that a module is off, and for them it
    answers like an unknown page.

    :param key: Key of the module.
    :return: Dependency to put on the routers of the module.
    """

    def check(ctx: GroupAccess) -> None:
        """Rejects the request when the module is off or the role may not read it.

        :param ctx: Group context of the request.
        :raises HTTPException: 404 when the module is off, 403 without its read permission.
        """
        reject_unless_usable(ctx, key)

    return check


def require_api_module(key: str) -> Callable[..., None]:
    """Like ``require_module`` for the API: the group comes from the Bearer token.

    :param key: Key of the module.
    :return: Dependency to put on the API routers of the module.
    """

    def check(ctx: ApiGroupAccess) -> None:
        """Rejects the request when the module is off or the role may not read it.

        :param ctx: Group context of the API request.
        :raises HTTPException: 404 when the module is off, 403 without its read permission.
        """
        reject_unless_usable(ctx, key)

    return check


def require_module_switch(key: str) -> Callable[..., None]:
    """Creates the dependency of personal page routes: the group must have the module on.

    Unlike ``require_module`` it leaves the permission to the route (``load_personal_routers``).

    :param key: Key of the module.
    :return: Dependency to put on the personal routers of the module.
    """

    def check(ctx: GroupAccess) -> None:
        """Rejects the request when the group has the module switched off.

        :param ctx: Group context of the request.
        :raises HTTPException: 404 when the module is off.
        """
        if not module_enabled(ctx.group, key):
            raise HTTPException(status.HTTP_404_NOT_FOUND)

    return check


def require_api_module_switch(key: str) -> Callable[..., None]:
    """Like ``require_module_switch`` for the API: the group comes from the Bearer token.

    :param key: Key of the module.
    :return: Dependency to put on the personal API routers of the module.
    """

    def check(ctx: ApiGroupAccess) -> None:
        """Rejects the request when the group has the module switched off.

        :param ctx: Group context of the API request.
        :raises HTTPException: 404 when the module is off.
        """
        if not module_enabled(ctx.group, key):
            raise HTTPException(status.HTTP_404_NOT_FOUND)

    return check


def module_workers(factory: sessionmaker[Session], settings: Settings) -> list[BackgroundWorker]:
    """Collects the background workers of all modules, not started yet.

    :param factory: Session factory of the process.
    :param settings: Settings of the process.
    :return: The workers in the order of the modules.
    """
    return [worker for module in MODULES for worker in module.workers(factory, settings)]


def module_routers() -> list[APIRouter]:
    """Returns the routers of all modules for the app.

    The group routers of a module are wrapped, so every route of them carries the check that the
    group has the module switched on. Public routers come as they are.

    Personal routers come first and only carry the switch: their routes check a permission of
    their own, a member who holds it but not the module's read permission still reaches them.

    :return: routers in registry order
    """
    routers: list[APIRouter] = []
    for module in MODULES:
        personal = APIRouter(dependencies=[Depends(require_module_switch(module.key))])
        for router in module.load_personal_routers():
            personal.include_router(router)
        routers.append(personal)
        api_personal = APIRouter(dependencies=[Depends(require_api_module_switch(module.key))])
        for router in module.load_personal_api_routers():
            api_personal.include_router(router)
        routers.append(api_personal)
        guarded = APIRouter(dependencies=[Depends(require_module(module.key))])
        for router in module.load_routers():
            guarded.include_router(router)
        routers.append(guarded)
        api_guarded = APIRouter(dependencies=[Depends(require_api_module(module.key))])
        for router in module.load_api_routers():
            api_guarded.include_router(router)
        routers.append(api_guarded)
        routers.extend(module.load_public_routers())
    return routers


def account_pages(db: Session, settings: Settings, account_id: uuid.UUID) -> list[AccountPage]:
    """Lists the pages the modules have about an account.

    :param db: Database session.
    :param settings: Settings of the app, they decide which modules the account includes.
    :param account_id: The account.
    :return: Pages in registry order, without those of a module the account does not include.
    """
    from tutti.quotas.entitlements import entitlements_for

    included = entitlements_for(settings).limits_for(db, account_id).modules
    return [
        page
        for module in MODULES
        if included is None or module.key in included
        for page in module.account_pages
    ]


def page_note(ctx: GroupContext, path: str) -> str | None:
    """Finds what a module says above one of its pages.

    :param ctx: Group context of the page.
    :param path: Path of the request.
    :return: The text, ``None`` for a page without one.
    """
    below = path.removeprefix(f"/g/{ctx.group.slug}")
    db = object_session(ctx.group)
    if below == path or db is None:
        return None
    for module in MODULES:
        if module.page_note is None or not module_enabled(ctx.group, module.key):
            continue
        if (note := module.page_note(db, ctx.group, below)) is not None:
            return note
    return None


def module_template_dirs() -> list[Path]:
    """Returns the template folders of all modules that have one.

    :return: folders in registry order
    """
    return [module.template_dir for module in MODULES if module.template_dir is not None]


@dataclass(frozen=True)
class NavLink:
    """A navigation entry resolved for one group and request.

    :param key: Identifier of the entry.
    :param label: Text shown in the navigation.
    :param icon: Name of the icon.
    :param url: Full path including the group.
    :param active: Whether the current page belongs to this entry (``aria-current``).
    """

    key: str
    label: str
    icon: str
    url: str
    active: bool


@dataclass(frozen=True)
class NavSection:
    """The entries of one module, shown as a folding menu in the sidebar.

    :param key: Key of the module.
    :param label: Name of the module, the title of the menu.
    :param icon: Icon of the module, all that is left of the title in the icon rail.
    :param links: Entries the user may see, in display order.
    """

    key: str
    label: str
    icon: str
    links: tuple[NavLink, ...]

    @property
    def active(self) -> bool:
        """Tells whether the current page belongs to the module; its menu is then open.

        :return: ``True`` when one of the entries is active.
        """
        return any(link.active for link in self.links)


def _is_active(entry: NavEntry, url: str, current_path: str, base: str) -> bool:
    """Tells whether the current page belongs to an entry.

    :param entry: Entry of the navigation.
    :param url: Full path of the entry.
    :param current_path: Path of the current request.
    :param base: Path the entry's ``also_active`` paths are relative to.
    :return: ``True`` on its own path and, unless ``exact``, on the pages below it; also on and
        below each of its ``also_active`` paths.
    """
    if current_path == url or (not entry.exact and current_path.startswith(url + "/")):
        return True
    return any(
        current_path == base + path or current_path.startswith(base + path + "/")
        for path in entry.also_active
    )


def _resolve(entry: NavEntry, base: str, current_path: str) -> NavLink:
    """Resolves an entry to a link below a base path.

    :param entry: Entry of the navigation.
    :param base: Path the entry path is relative to.
    :param current_path: Path of the current request.
    :return: The link, marked active when the current page belongs to it.
    """
    url = base + entry.path
    return NavLink(
        entry.key, shown(entry.label), entry.icon, url, _is_active(entry, url, current_path, base)
    )


# The member's own pages (#466), listed below the start page of the same name (#1365)
MINE_SECTION = ("mine", N_("Für mich"), "person")
# The page of the personal calendar subscription (#604), linked from the profile (#1364). It is
# no entry of the sidebar; the API still lists it as a tile of "Für mich"
CALENDAR_ENTRY = NavEntry(
    "calendar",
    N_("Kalender-Abo"),
    "calendar-check",
    "/profile/calendar",
    mine=True,
    description=N_("Termine und Aufgaben im eigenen Kalender abonnieren."),
)
# The page of the tasks of all modules (#597), a part of the core in "Für mich"
TASKS_ENTRY = NavEntry(
    "personal-tasks",
    N_("Alle Aufgaben"),
    "check2-all",
    "/mine/tasks",
    mine=True,
    description=N_("Deine Aufgaben aus allen Bereichen auf einer Liste."),
)
# The menu of the loans of all modules, a part of the core, after the module menus
LOANS_SECTION = ("loans", N_("Ausleihe"), "box-arrow-up-right")
# The address book several modules share (#1435), a part of the core: an entry in the menu of one of
# them (``address_book_host``)
ADDRESSES_ENTRY = NavEntry("addresses", N_("Adressbuch"), "person-rolodex", ADDRESSES_PATH)


def offers_calendar(ctx: GroupContext) -> bool:
    """Tells whether the group gives the member anything for the calendar subscription (#604).

    :param ctx: Group, user and permissions of the request.
    :return: ``True`` for a member when a module the group has on offers a calendar kind that is
        open to the member; never for an app admin without membership.
    """
    return ctx.is_member and any(
        kind.open_to(ctx) for module in enabled_modules(ctx.group) for kind in module.calendar_kinds
    )


def task_source_modules(ctx: GroupContext) -> list[ModuleSpec]:
    """Lists the modules whose tasks the member gets in the shared list (#597).

    The one rule for the page, the API and the sidebar entry of "Alle meine Aufgaben".

    :param ctx: Group, user and permissions of the request.
    :return: Specs of enabled modules with a ``personal_tasks`` source whose permission the member
        holds, in registry order; empty without membership (app admin, service user).
    """
    if not ctx.is_member:
        return []
    return [
        module
        for module in enabled_modules(ctx.group)
        if module.personal_tasks is not None and ctx.can(module.personal_tasks.permission)
    ]


def offers_shared_tasks(ctx: GroupContext) -> bool:
    """Tells whether the sidebar shows the entry "Alle meine Aufgaben" (#597).

    With a single source the page of that module already is the list, so the entry would only
    repeat it; the shared page itself answers for one source as well.

    :param ctx: Group, user and permissions of the request.
    :return: ``True`` when at least two modules give the member tasks.
    """
    return len(task_source_modules(ctx)) > 1


def ordered_modules(group: Group) -> tuple[ModuleSpec, ...]:
    """Lists the modules of a group in the order of its sidebar and tiles (#735, #738).

    The one place that decides the order of the module menus, of the module areas of the tiles,
    of the administration menus and of the statistics cards. Without a stored order
    (``Group.module_order``) it is the registry order. With one, the enabled modules named there
    come first in that order, modules the list lacks (switched on later) follow in registry
    order, keys without an enabled module are ignored.

    :param group: Group to ask.
    :return: The enabled modules in display order.
    """
    enabled = enabled_modules(group)
    stored = getattr(group, "module_order", None) or []
    by_key = {module.key: module for module in enabled}
    first = [by_key.pop(key) for key in dict.fromkeys(stored) if key in by_key]
    return (*first, *by_key.values())


def section_order(group: Group) -> list[str]:
    """Names the sections of the sidebar and the overview in their display order (#735).

    The sidebar menus and the areas of the overview are both sorted by this list, so they can never
    drift apart: "Für mich" first, then the enabled modules, then "Ausleihe", "Weiteres" last (only
    the overview has it).

    :param group: Group to ask.
    :return: Keys: ``MINE_AREA_KEY``, one module key per enabled module, ``LOANS_AREA_KEY``,
        ``OTHER_AREA_KEY``.
    """
    return [
        MINE_AREA_KEY,
        *(module.key for module in ordered_modules(group)),
        LOANS_AREA_KEY,
        OTHER_AREA_KEY,
    ]


def group_nav_sections(ctx: GroupContext, current_path: str) -> list[NavSection]:
    """Builds the folding menus of the daily work in the sidebar (#466).

    :param ctx: Group, user and permissions of the request.
    :param current_path: Path of the current request, marks the active entry.
    :return: "Für mich" with the member's own pages, one menu per module (a module with
        ``nav_menu`` adds its entries to that module's menu) and "Ausleihe"; the address book is
        an entry in the menu of ``address_book_host``. Menus without a visible entry are left
        out. Without the read permission of a module only its entries with ``mine`` or
        ``standalone`` and a permission of their own count, without membership (app admin) no
        entry with ``mine``.
    """
    base = f"/g/{ctx.group.slug}"
    modules = ordered_modules(ctx.group)
    keys = {module.key for module in modules}
    mine: list[NavLink] = []
    menus: dict[str, list[NavLink]] = {}
    for module in modules:
        readable = module.read_permission is None or ctx.can(module.read_permission)
        owner = module.nav_menu if module.nav_menu in keys else module.key
        for entry in module.nav:
            if not (readable or ((entry.mine or entry.standalone) and entry.permission)):
                continue
            if not entry.visible_to(ctx):
                continue
            # An app admin without membership has no own things, those pages answer 404
            if entry.mine and not ctx.is_member:
                continue
            link = _resolve(entry, base, current_path)
            (mine if entry.mine else menus.setdefault(owner, [])).append(link)
    host = address_book_host(ctx.group)
    if host is not None and host.address_book is not None and may_read_addresses(ctx):
        # Also for who may read nothing else there: the entry is at the same place for everybody
        links = menus.setdefault(host.key, [])
        links.insert(
            _place_after([link.key for link in links], host.address_book.nav_after),
            _resolve(ADDRESSES_ENTRY, base, current_path),
        )
    if offers_shared_tasks(ctx):
        mine.append(_resolve(TASKS_ENTRY, base, current_path))
    found: dict[str, NavSection] = {}
    if mine:
        key, label, icon = MINE_SECTION
        found[key] = NavSection(key, _(label), icon, tuple(mine))
    for module in modules:
        if menus.get(module.key):
            found[module.key] = NavSection(
                module.key, shown(module.label), module.nav_icon, tuple(menus[module.key])
            )
    loans = group_core_nav(ctx, current_path)
    if loans:
        key, label, icon = LOANS_SECTION
        found[key] = NavSection(key, _(label), icon, tuple(loans))
    return [found[key] for key in section_order(ctx.group) if key in found]


def may_see_loans(ctx: GroupContext) -> bool:
    """Tells whether the user may see the loans of any module (#735): the rule of "Ausleihe".

    The menu "Ausleihe" in the sidebar and the area of the same name in the overview both
    depend on it.

    :param ctx: Group, user and permissions of the request.
    :return: ``True`` when a usable module has a loan kind whose permission the user holds.
    """
    return any(
        ctx.can(kind.permission) for module in usable_modules(ctx) for kind in module.loan_kinds
    )


def group_core_nav(ctx: GroupContext, current_path: str) -> list[NavLink]:
    """Builds the entries of the menu "Ausleihe", which spans the modules.

    :param ctx: Group, user and permissions of the request.
    :param current_path: Path of the current request, marks the active entry.
    :return: "Ausgeliehen" and "Nach Person" (#433) when the user may see loans of any module,
        else nothing.
    """
    if not may_see_loans(ctx):
        return []
    # Loans of all modules in one list, a part of the core
    url = f"/g/{ctx.group.slug}{LOANS_PATH}"
    people = f"/g/{ctx.group.slug}{LOAN_PEOPLE_PATH}"
    on_people = current_path == people or current_path.startswith(people + "/")
    # The pages per person lie below /loans, but have their own entry
    active = not on_people and (current_path == url or current_path.startswith(url + "/"))
    return [
        NavLink("loans", _("Ausgeliehen"), "box-arrow-up-right", url, active),
        NavLink("loan_people", _("Nach Person"), "people", people, on_people),
    ]


def group_nav(ctx: GroupContext, current_path: str) -> list[NavLink]:
    """Lists every entry of the daily work, the menus of ``group_nav_sections`` one after another.

    :param ctx: Group, user and permissions of the request.
    :param current_path: Path of the current request, marks the active entry.
    :return: Entries the user may see, in the order of the sidebar.
    """
    return [link for section in group_nav_sections(ctx, current_path) for link in section.links]


def mine_nav_entries(ctx: GroupContext) -> list[NavEntry]:
    """Lists the entries of the sidebar menu "Für mich" the user sees (#735).

    The one rule for the menu and for the tiles of the area "Für mich" in the overview.

    :param ctx: Group, user and permissions of the request.
    :return: The visible entries with ``mine``, module entries first, then the page of all tasks;
        nothing for an app admin without membership.
    """
    if not ctx.is_member:
        return []
    entries: list[NavEntry] = []
    for module in ordered_modules(ctx.group):
        readable = module.read_permission is None or ctx.can(module.read_permission)
        entries.extend(
            entry
            for entry in module.nav
            if entry.mine and (readable or entry.permission) and entry.visible_to(ctx)
        )
    if offers_shared_tasks(ctx):
        entries.append(TASKS_ENTRY)
    return entries


def _standalone_tile_shown(module: ModuleSpec, tile: OverviewTile, ctx: GroupContext) -> bool:
    """Tells whether a tile of a module the user may not read is shown all the same (#856).

    The menu offers a ``standalone`` entry to its holders without the read permission of the
    module (``group_nav_sections``); its tile follows the same rule, so overview and menu never
    disagree.

    :param module: Module the tile belongs to.
    :param tile: Tile of the module.
    :param ctx: Group context of the request.
    :return: ``True`` when the path of the tile is that of a standalone entry the user sees.
    """
    path = tile.path.split("?")[0]
    return any(
        entry.standalone and entry.permission and entry.path == path and entry.visible_to(ctx)
        for entry in module.nav
    )


def overview_sections(
    db: Session | None, ctx: GroupContext, *, include_hidden: bool = False, calendar: bool = False
) -> list[OverviewSection]:
    """Builds the overview of a group for the API: the tiles of all modules by area (#668).

    The areas stand in the order of the sidebar (``section_order``, #735): "Für mich", the modules,
    "Ausleihe", "Weiteres"; the member cannot change it. The member's own layout
    (``Membership.overview_prefs``, #672) orders the tiles inside an area and hides tiles; see
    ``tutti.overview_prefs.merge_order`` for where tiles missing from the saved list land. An area
    order stored by an older release is ignored. Rights come first: a tile the user may not see is
    never part of the result, hidden or not. An app admin who is no member has no layout and gets
    the default.

    :param db: Database session of the request, for the personal tiles; ``None`` leaves them out.
    :param ctx: Group context of the request.
    :param include_hidden: ``True`` keeps the tiles the member hid, marked ``hidden=True`` (edit
        mode, API); otherwise they are left out and an area with nothing left disappears.
    :param calendar: ``True`` closes "Für mich" with the tile of the calendar subscription where
        the group offers one (``offers_calendar``): for the API, whose clients know the tile
        (#1364). The web links the page from the profile only.
    :return: Areas in sidebar order (the areas of one module in the order the module lists
        them), with the tiles the user may see, in the member's order, by default registry order;
        areas without a visible tile are left out, and so are the tiles of modules that are off.
        Tiles naming an unknown area land in "Weiteres".
        A module's tiles need its read permission, except the tile of a ``standalone`` menu entry
        (the regulations, #752, and the general meetings, #856): it shows exactly when the sidebar
        shows that entry.
    """
    base = f"/g/{ctx.group.slug}"
    modules = ordered_modules(ctx.group)
    areas: dict[str, OverviewArea] = {}
    # Which section of the sidebar an area belongs to: its module, or the core
    owner: dict[str, str] = {}
    for module in modules:
        for area in module.overview_areas:
            if areas.setdefault(area.key, area) is area:
                owner[area.key] = module.key
    for area in CORE_OVERVIEW_AREAS:
        areas.setdefault(area.key, area)
        owner.setdefault(area.key, area.key)
    tiles: list[OverviewTile] = []
    personal: list[OverviewTile] = []
    for module in modules:
        readable = module.read_permission is None or ctx.can(module.read_permission)
        # The ``standalone`` test is only a shortcut: ``_standalone_tile_shown`` decides per tile
        if readable or any(entry.standalone for entry in module.nav):
            # A tile whose area is not there (the module it belongs to is off) moves to the
            # module's own area, where the sidebar shows the module's own menu too (#735)
            own = module.overview_areas[0].key if module.overview_areas else ""
            tiles.extend(
                replace(tile, area=own) if own and tile.area and tile.area not in areas else tile
                for tile in module.tiles
                if readable or _standalone_tile_shown(module, tile, ctx)
            )
        if db is not None and module.personal_tiles is not None:
            for tile in module.personal_tiles(db, ctx):
                (personal if tile.area in ("", MINE_AREA_KEY) else tiles).append(
                    replace(tile, area=tile.area or MINE_AREA_KEY)
                )
    # Every entry of the sidebar menu "Für mich" is a tile too (#735), in the order of the menu. A
    # personal tile with figures takes the place of the plain tile for the same page.
    by_path = {tile.path: tile for tile in personal}
    mine = mine_nav_entries(ctx)
    if calendar and offers_calendar(ctx):
        mine.append(CALENDAR_ENTRY)
    tiles.extend(
        by_path.pop(entry.path, None)
        or OverviewTile(
            entry.label,
            entry.path,
            icon=entry.icon,
            description=entry.description,
            area=MINE_AREA_KEY,
            key=entry.key,
        )
        for entry in mine
    )
    tiles.extend(by_path.values())
    if may_see_loans(ctx):
        tiles.extend(LOAN_TILES)
    host = address_book_host(ctx.group)
    if host is not None and host.address_book is not None and may_read_addresses(ctx):
        area = host.overview_areas[0].key if host.overview_areas else ""
        tiles.insert(
            _place_after([tile.key for tile in tiles], host.address_book.nav_after),
            replace(ADDRESSES_TILE, area=area),
        )
    prefs = read_prefs(getattr(ctx.membership, "overview_prefs", None) if ctx.is_member else None)
    grouped: dict[str, list[OverviewLink]] = {}
    for tile in tiles:
        if tile.permission and not ctx.can(tile.permission):
            continue
        hidden = bool(tile.key) and tile.key in prefs.hidden
        if hidden and not include_hidden:
            continue
        key = tile.area if tile.area in areas else OTHER_AREA_KEY
        grouped.setdefault(key, []).append(
            OverviewLink(
                shown(tile.label),
                base + tile.path,
                tile.icon,
                shown(tile.description) if tile.description else "",
                tile.key,
                hidden,
            )
        )
    slot = {key: index for index, key in enumerate(section_order(ctx.group))}
    position = {key: index for index, key in enumerate(areas)}
    sections = []
    for key in sorted(grouped, key=lambda key: (slot[owner[key]], position[key])):
        links = grouped[key]
        # Tiles without a key cannot be named in a layout: they stay behind the keyed ones
        keyed = {link.key: link for link in links if link.key}
        ordered = [keyed[k] for k in merge_order(list(keyed), prefs.tiles.get(key, ()))]
        ordered.extend(link for link in links if not link.key)
        sections.append(OverviewSection(areas[key], tuple(ordered)))
    return sections


def terms_scope_sections(group: Group) -> list[tuple[str, str, tuple[TermsScope, ...]]]:
    """Collects the scopes of loan terms of the modules a group has on (#419).

    :param group: The group.
    :return: Key and label of each module with its scopes, in registry order; modules without
        scopes are left out.
    """
    sections = []
    for module in enabled_modules(group):
        scopes = tuple(scope for kind in module.loan_kinds for scope in kind.terms_scopes)
        if scopes:
            sections.append((module.key, shown(module.label), scopes))
    return sections


def all_terms_scopes() -> dict[str, TermsScope]:
    """Lists the scopes of loan terms of every module, switched on or not, for the import.

    :return: Scope by key, in registry order, also under each of its former keys (#466).
    """
    return {
        key: scope
        for module in MODULES
        for kind in module.loan_kinds
        for scope in kind.terms_scopes
        for key in (scope.key, *scope.former_keys)
    }


# Pages of the group administration that belong to the core (#466), paths below /g/{slug}.
# "Gruppe": what makes up the group
GROUP_ADMIN_ENTRIES = (
    NavEntry("settings", N_("Allgemein"), "gear", "/admin/settings", GROUP_ADMIN),
    NavEntry("members", N_("Mitglieder"), "people", "/admin/members", GROUP_ADMIN),
    NavEntry("roles", N_("Rollen"), "shield-check", "/admin/roles", ROLES_ADMIN),
)
# The export of what the core stores about the group (#728), last in "Gruppe" (after the instruments
# when they belong there); modules get theirs from ``module_export_entry``
GROUP_EXPORT_ENTRY = NavEntry(
    "export-allgemein", N_("Export"), "box-arrow-down", "/admin/export/allgemein", GROUP_ADMIN
)
# Instruments and their names on parts: set up for the score archive, so shown in its section while
# the group has it on, for whoever writes in the archive (``noten.schreiben``, #666). Without the
# score archive they stay a task of who runs the group, under "Gruppe" (members still name their
# instruments). ``may_manage_instruments`` is the rule the routes apply, the two entries follow it.
INSTRUMENTS_ENTRY = NavEntry(
    "instruments",
    N_("Instrumente & Stimmen"),
    "music-note-beamed",
    "/admin/instruments",
    GROUP_ADMIN,
)
SCORES_INSTRUMENTS_ENTRY = NavEntry(
    "instruments",
    N_("Instrumente & Stimmen"),
    "music-note-beamed",
    "/admin/instruments",
    "noten.schreiben",
)
# Loan terms per scope (#419) and the lines to sign on the slip (#420): shown to whoever may change
# the text of at least one scope or runs the group, so it has no single permission and is added by
# ``group_admin_sections`` itself. The page is titled "Leihbedingungen & Unterschriften", the entry
# keeps the short name so it fits the sidebar.
LOAN_TERMS_ENTRY = NavEntry(
    "loan-terms", N_("Leihbedingungen"), "file-earmark-text", "/admin/loan-terms"
)
# The shop list of the group (#490), shared by the purchase data of every module: shown to whoever
# may maintain it (``shops_routes.may_manage_shops``), so it has no single permission and is added
# by ``group_admin_sections`` itself
SHOPS_ENTRY = NavEntry("shops", N_("Shops & Händler"), "shop", "/admin/shops")
# Its section "Einkauf", after the loan terms, so the first page of the administration stays the
# one of the modules
PURCHASES_SECTION = ("purchases", N_("Einkauf"), "cart")
# "Auswertung": figures about the group. The statistics open for whoever may write in a module or
# runs the group (``may_see_stats``, #666), so that entry has no single permission and is added by
# ``group_admin_sections`` itself; the usage of the account stays with who runs the group.
STATS_ENTRY = NavEntry("stats", N_("Statistik"), "bar-chart", "/admin/stats")
CHANGE_LOG_ENTRY = NavEntry(
    "change-log", N_("Änderungen"), "clock-history", "/admin/change-log", LOG_READ
)
USAGE_ENTRY = NavEntry("usage", N_("Verbrauch"), "speedometer2", "/admin/usage", GROUP_ADMIN)
# Key of the module whose section takes the instruments
SCORES_MODULE = "noten"
INVENTORY_MODULE = "inventar"

# Sections of the app administration, paths below /admin; only app admins reach it
APP_ADMIN_ENTRIES = (
    # First and the entry of /admin: installation, version, source code and licence, room for
    # general topics to come
    NavEntry("general", N_("Allgemein"), "info-circle", "/general"),
    NavEntry("groups", N_("Gruppen"), "collection", "/groups"),
    NavEntry("instruments", N_("Instrumente"), "music-note-beamed", "/instruments"),
    NavEntry("accounts", N_("Konten"), "building", "/accounts"),
    NavEntry("catalog", N_("Referenzkatalog"), "journal-bookmark", "/catalog"),
    NavEntry("quotas", N_("Kontingente"), "speedometer2", "/quotas"),
    NavEntry("stats", N_("Statistik"), "bar-chart", "/stats"),
    # Last on purpose: the factory reset of the whole instance (#531), not in the demo
    NavEntry("reset", N_("Zurücksetzen"), "exclamation-octagon", "/reset"),
)


def module_export_entry(module: ModuleSpec) -> tuple[NavEntry, ...]:
    """Builds the entry "Export" of a module in the administration (#728).

    :param module: The module.
    :return: One entry for the page of its single export, shown to holders of its
        ``export_permission``; empty for a module that cannot be exported on its own.
    """
    if module.table_export is None or module.export_permission is None:
        return ()
    return (
        NavEntry(
            f"export-{module.key}",
            N_("Export"),
            "box-arrow-down",
            f"/admin/export/{module.key}",
            module.export_permission,
        ),
    )


def _links(
    entries: Iterable[NavEntry], base: str, current_path: str, ctx: GroupContext | None
) -> list[NavLink]:
    """Resolves entries to links below a base path and marks the active one.

    :param entries: Entries in display order.
    :param base: Path the entry paths are relative to.
    :param current_path: Path of the current request.
    :param ctx: Group context whose permissions filter the entries, ``None`` to show all.
    :return: Links for the entries the user may see.
    """
    return [
        _resolve(entry, base, current_path)
        for entry in entries
        if ctx is None or entry.visible_to(ctx)
    ]


def may_manage_shops(ctx: GroupContext) -> bool:
    """Tells whether the user may maintain the shop list of the group (#490).

    The list is shared by the purchase data of all modules, so it opens for whoever may write in
    one of the modules the group has on that record purchases (``ModuleSpec.shop_permission``).

    :param ctx: Group context of the request.
    :return: ``True`` for such a user; the board holds every permission.
    """
    return any(
        module.shop_permission is not None and ctx.can(module.shop_permission)
        for module in enabled_modules(ctx.group)
    )


def address_book_host(group: Group) -> ModuleSpec | None:
    """Names the module whose menu holds the entry of the shared address book (#1435).

    It depends on the group alone and never on the rights of the reader, so everybody in a club
    finds the entry at the same place (decision of 30.12.2026): in the committee, and in the
    bookkeeping only while the group has no committee. The order of the menus does not matter.

    :param group: The group.
    :return: The first module in registry order that uses the address book and is on, ``None``
        without one.
    """
    return next(
        (module for module in enabled_modules(group) if module.address_book is not None), None
    )


def _place_after(keys: list[str], after: str) -> int:
    """Finds the place of an entry the core adds to the menu of a module.

    :param keys: Keys of the entries that are there.
    :param after: Key of the entry it follows.
    :return: Index to insert at; the end when that entry is not there.
    """
    return keys.index(after) + 1 if after in keys else len(keys)


def uses_addresses(group: Group) -> bool:
    """Tells whether the group has an address book: a module it has on uses one (#1435).

    :param group: The group.
    :return: ``True`` with such a module.
    """
    return address_book_host(group) is not None


def may_read_addresses(ctx: GroupContext) -> bool:
    """Tells whether the user may read the shared address book of the group (#1435).

    The one rule for the page, the API, the sidebar entry and the tile.

    :param ctx: Group context of the request.
    :return: ``True`` for who holds ``AddressBookUse.read`` of a module the group has on.
    """
    return any(
        module.address_book is not None and ctx.can(module.address_book.read)
        for module in enabled_modules(ctx.group)
    )


def may_write_addresses(ctx: GroupContext) -> bool:
    """Tells whether the user may add, change and delete entries of the address book (#1435).

    :param ctx: Group context of the request.
    :return: ``True`` for who holds both rights of ``AddressBookUse`` of one module that is on.
    """
    return any(
        module.address_book is not None
        and ctx.can(module.address_book.read)
        and ctx.can(module.address_book.write)
        for module in enabled_modules(ctx.group)
    )


def write_permissions(module: ModuleSpec) -> frozenset[str]:
    """Names the permissions of a module that are a right to write in it (#666).

    Every permission of the module except its read right (``read_permission``), those the
    standard member role holds (``for_members``) and the personal ones that only concern the
    member's own things (``Permission.personal``). Lending, sharing, templates, helpers and the
    import wizard count: whoever holds one of them works in the module and is no mere reader.

    :param module: The module.
    :return: Permission keys, empty for a module with nothing but reading.
    """
    return frozenset(
        permission.key
        for permission in module.permissions
        if not permission.for_members
        and not permission.personal
        and permission.key != module.read_permission
    )


def writable_modules(ctx: GroupContext) -> tuple[ModuleSpec, ...]:
    """Lists the modules of the group in which the user holds a right to write.

    :param ctx: Group context of the request.
    :return: Specs of the switched-on modules, in registry order, with at least one of their
        ``write_permissions`` held. The board holds all of them. Whoever may not read the module
        does not work in it: a right to its budget alone (``buchhaltung.budget``) opens nothing.
    """
    return tuple(
        module
        for module in enabled_modules(ctx.group)
        if (module.read_permission is None or ctx.can(module.read_permission))
        and any(ctx.can(key) for key in write_permissions(module))
    )


def may_see_stats(ctx: GroupContext) -> bool:
    """Tells whether the statistics of the group open for the user (#666).

    :param ctx: Group context of the request.
    :return: ``True`` for who runs the group (``gruppe.verwalten``) and for whoever may write in
        at least one switched-on module; plain members and pure readers do not see them.
    """
    return ctx.can(GROUP_ADMIN) or bool(writable_modules(ctx))


def stats_module_keys(ctx: GroupContext) -> frozenset[str] | None:
    """Names the modules whose figures the user sees on the statistics (#666).

    Figures about stock, loans and money of a module go only to those who work in it, so a
    Notenwart sees no inventory purchase prices.

    :param ctx: Group context of the request.
    :return: Keys of the modules the user writes in, ``None`` for who runs the group (everything).
    """
    if ctx.can(GROUP_ADMIN):
        return None
    return frozenset(module.key for module in writable_modules(ctx))


def may_manage_instruments(ctx: GroupContext) -> bool:
    """Tells whether the user may maintain the instruments and their names on parts (#666).

    The list belongs to the score archive: while the group has it on, whoever writes in it
    (``noten.schreiben``) maintains it; without the archive it stays with who runs the group.

    :param ctx: Group context of the request.
    :return: ``True`` when the matching right is held; the board holds both.
    """
    if module_enabled(ctx.group, SCORES_MODULE):
        return ctx.can("noten.schreiben")
    return ctx.can(GROUP_ADMIN)


def may_read_instruments(ctx: GroupContext) -> bool:
    """Tells whether the user may read the shared instrument list (#1398).

    Whoever enters items in the inventory chooses the instrument of an item from it, without
    maintaining the list.

    :param ctx: Group context of the request.
    :return: ``True`` for who maintains the list or writes in the inventory of the group.
    """
    return may_manage_instruments(ctx) or (
        module_enabled(ctx.group, INVENTORY_MODULE) and ctx.can("inventar.schreiben")
    )


# Dependencies of the routes that follow these rules, for the web pages and the API; they name
# ``gruppe.verwalten`` and ``noten.schreiben`` as the permission the route sweep of the tests knows
# them by, the rule above decides
InstrumentsAccess = Annotated[
    GroupContext, Depends(RequireRight("noten.schreiben", may_manage_instruments))
]
ApiInstrumentsAccess = Annotated[
    GroupContext, Depends(RequireApiRight("noten.schreiben", may_manage_instruments))
]
ApiInstrumentsReadAccess = Annotated[
    GroupContext, Depends(RequireApiRight("noten.schreiben", may_read_instruments))
]
GroupStatsAccess = Annotated[GroupContext, Depends(RequireRight(GROUP_ADMIN, may_see_stats))]
ApiGroupStatsAccess = Annotated[GroupContext, Depends(RequireApiRight(GROUP_ADMIN, may_see_stats))]


def group_admin_sections(ctx: GroupContext, current_path: str) -> list[NavSection]:
    """Builds the sections of the group administration (#466).

    :param ctx: Group, user and role of the request.
    :param current_path: Path of the current request, marks the active page.
    :return: "Gruppe", one section per module with pages that set it up (``admin_nav``, the
        score archive with the instruments), "Ausleihe" with the loan terms (when the group has
        scopes of them and the page opens for the user, ``slip_settings.may_open_terms_page``),
        "Einkauf" with the shop list (#490, ``may_manage_shops``) and "Auswertung" (statistics for
        ``may_see_stats``, the change log, #1458, usage for who runs the group); only pages the
        role allows, sections without one are left out.
    """
    # Imported here: loans.terms reads the scopes from this registry
    from tutti.loans.slip_settings import may_open_terms_page

    base = f"/g/{ctx.group.slug}"
    modules = ordered_modules(ctx.group)
    scores_on = any(module.key == SCORES_MODULE for module in modules)
    group_entries = (
        *GROUP_ADMIN_ENTRIES,
        *(() if scores_on else (INSTRUMENTS_ENTRY,)),
        GROUP_EXPORT_ENTRY,
    )
    evaluation = ((STATS_ENTRY,) if may_see_stats(ctx) else ()) + (
        CHANGE_LOG_ENTRY,
        USAGE_ENTRY,
    )
    has_scopes = any(scopes for _key, _label, scopes in terms_scope_sections(ctx.group))
    candidates = [
        ("group", N_("Gruppe"), "people", group_entries),
        *(
            (
                module.key,
                module.label,
                module.nav_icon,
                (SCORES_INSTRUMENTS_ENTRY,) * (module.key == SCORES_MODULE)
                + module.admin_nav
                + (
                    module_export_entry(module)
                    if module.read_permission is None or ctx.can(module.read_permission)
                    else ()
                ),
            )
            for module in modules
        ),
        (*LOANS_SECTION, (LOAN_TERMS_ENTRY,) if has_scopes and may_open_terms_page(ctx) else ()),
        (*PURCHASES_SECTION, (SHOPS_ENTRY,) if may_manage_shops(ctx) else ()),
        ("evaluation", N_("Auswertung"), "bar-chart", evaluation),
    ]
    sections = []
    for key, label, icon, entries in candidates:
        links = _links(entries, base, current_path, ctx)
        if links:
            sections.append(NavSection(key, shown(label), icon, tuple(links)))
    return sections


def separate_logs(ctx: GroupContext) -> list[NavLink]:
    """Lists the logs the modules keep apart from the change log of the group (#1458).

    :param ctx: Group, user and role of the request.
    :return: Links to the pages the user may open.
    """
    entries = [entry for module in usable_modules(ctx) for entry in module.separate_logs]
    return _links(entries, f"/g/{ctx.group.slug}", "", ctx)


def group_admin_nav(ctx: GroupContext, current_path: str) -> list[NavLink]:
    """Lists every page of the group administration, the sections one after another.

    :param ctx: Group, user and role of the request.
    :param current_path: Path of the current request, marks the active page.
    :return: Pages the user may open, in the order of ``group_admin_sections``.
    """
    return [link for section in group_admin_sections(ctx, current_path) for link in section.links]


@dataclass(frozen=True)
class GroupSidebar:
    """What the sidebar of a group shows for one request (#466).

    :param sections: Menus of the daily work (``group_nav_sections``).
    :param admin_sections: Sections of the administration (``group_admin_sections``).
    :param in_admin: Whether the page belongs to the administration; the sidebar then lists its
        sections instead of the menus.
    """

    sections: tuple[NavSection, ...]
    admin_sections: tuple[NavSection, ...]
    in_admin: bool

    @property
    def mine(self) -> NavSection | None:
        """Gives the member's own pages, listed right below the start page (#1365).

        :return: The section "Für mich", ``None`` without any page.
        """
        return next((each for each in self.sections if each.key == MINE_AREA_KEY), None)

    @property
    def menus(self) -> tuple[NavSection, ...]:
        """Lists the folding menus: the modules and the loans.

        :return: ``sections`` without "Für mich".
        """
        return tuple(each for each in self.sections if each.key != MINE_AREA_KEY)

    @property
    def admin_url(self) -> str | None:
        """Gives the target of the entry "Verwaltung": the first page the user may open.

        :return: Its path, ``None`` without any page of the administration.
        """
        return self.admin_sections[0].links[0].url if self.admin_sections else None

    @property
    def page_names(self) -> tuple[str, ...]:
        """Names the current page for the title of the window, the narrowest name first (#1103).

        :return: Entry and menu ("Termine", "Ausschuss"), once when both have the same name; empty
            for a page without an entry, e.g. the start page.
        """
        for section in self.admin_sections if self.in_admin else self.sections:
            for link in section.links:
                if link.active:
                    return tuple(dict.fromkeys((link.label, section.label)))
        return ()


def group_sidebar(ctx: GroupContext, menu_path: str, page_path: str) -> GroupSidebar:
    """Decides between the menus of the daily work and the administration (#466).

    :param ctx: Group, user and permissions of the request.
    :param menu_path: Path that marks the active entry (a page may name another one).
    :param page_path: Path of the current request.
    :return: Both lists; the administration is shown when no menu entry is active and the page is
        one of its pages or lies below ``/g/{slug}/admin`` (the PDF import lies there too, but has
        an entry in the menu "Noten").
    """
    sections = tuple(group_nav_sections(ctx, menu_path))
    admin_sections = tuple(group_admin_sections(ctx, menu_path))
    admin_root = f"/g/{ctx.group.slug}/admin"
    in_admin = not any(section.active for section in sections) and (
        any(section.active for section in admin_sections)
        or page_path == admin_root
        or page_path.startswith(admin_root + "/")
    )
    return GroupSidebar(sections, admin_sections, in_admin)


def app_admin_nav(current_path: str) -> list[NavLink]:
    """Builds the side navigation of the app administration.

    :param current_path: Path of the current request, marks the active section.
    :return: All sections of the app administration.
    """
    return _links(APP_ADMIN_ENTRIES, "/admin", current_path, None)
