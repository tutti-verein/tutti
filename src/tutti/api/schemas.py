# SPDX-License-Identifier: AGPL-3.0-or-later
"""Response models of the core endpoints; they define the OpenAPI schema the apps generate from."""

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import Field

from tutti.api.models import Omittable, OptionalText, RequestModel, ResponseModel, Shown
from tutti.api.paging import PageOut
from tutti.groups.design import HEX_COLOR, PRINT_FONTS
from tutti.groups.membership import MAX_EMAIL
from tutti.groups.role_admin import MAX_NAME_LENGTH as MAX_ROLE_NAME
from tutti.groups.service import MAX_SLUG_LENGTH
from tutti.input_limits import MAX_ENTRIES, MAX_IDS, MAX_NAME_LENGTH
from tutti.models import AccountState, ExportState, OnboardingState, QuotaMetric, Role
from tutti.overview_prefs import (
    KEY_PATTERN,
    MAX_AREAS,
    MAX_HIDDEN,
    MAX_KEY_LENGTH,
    MAX_TILES_PER_AREA,
)
from tutti.palette import ACCENTS


def _module_keys() -> list[str]:
    """Lists the keys of all modules.

    :return: The keys in the order of the registry.
    """
    # Imported here: the modules import the bodies of the API
    from tutti.modules import MODULES

    return [module.key for module in MODULES]


def _permission_keys() -> list[str]:
    """Lists the permissions a role may hold.

    :return: The keys, sorted.
    """
    from tutti.groups.role_admin import catalog_keys

    return sorted(catalog_keys())


ModuleKey = Annotated[str, Shown(one_of=_module_keys)]
AccentKey = Annotated[str, Shown(one_of=lambda: [accent.key for accent in ACCENTS])]
TileKey = Annotated[str, Shown(max_length=MAX_KEY_LENGTH, pattern=f"^{KEY_PATTERN.pattern}$")]
RoleIds = Annotated[list[uuid.UUID], Shown(max_items=MAX_ENTRIES)]
PrintColor = Annotated[str, Shown(pattern=f"^{HEX_COLOR.pattern}$")]


class ModuleInfo(ResponseModel):
    """A module a group has switched on."""

    key: str = Field(description="Stable identifier of the module, e.g. `noten`")
    label: str = Field(description="Name of the module in the interface")


class ModuleOrderIn(RequestModel):
    """The order of the modules of a group, set by a group admin (#738)."""

    modules: list[ModuleKey] = Field(
        max_length=50,
        description="Module keys, first to last; keys of switched-off modules are allowed, "
        "modules left out follow in the default order",
    )


class ModuleOrderOut(ResponseModel):
    """The switched-on modules of a group in display order (#738)."""

    modules: list[ModuleInfo] = Field(
        description="Modules switched on for the group, in display order (sidebar, tiles)"
    )


class OverviewTileOut(ResponseModel):
    """A tile of a group: a page the user may open (#668)."""

    key: str = Field(
        description="Stable identifier of the tile, e.g. `scores`; stays the same across releases"
    )
    title: str = Field(description="Title in the language of the request")
    description: OptionalText = Field(
        description="One short sentence in the language of the request, may be `null`"
    )
    icon: str = Field(
        description="Name of a Bootstrap Icons icon without prefix, e.g. `file-music`; the app "
        "maps it to its own symbol set (SF Symbols, Material)"
    )
    path: str = Field(
        description="Web path below the group, e.g. `/music` or `/scores?status=incomplete`; "
        "no `/g/{slug}` in front"
    )
    hidden: bool = Field(
        default=False,
        description="The member hid the tile on their overview (#672); only set with "
        "`include_hidden=true`, an app shows it in its edit mode, dimmed, so it can be shown "
        "again",
    )


class OverviewAreaOut(ResponseModel):
    """A heading of the overview with the tiles the user may see in it (#668)."""

    key: str = Field(description="Stable identifier of the area, e.g. `music` or `mine`")
    title: str = Field(description="Heading in the language of the request")
    icon: str = Field(description="Name of a Bootstrap Icons icon, see `OverviewTileOut.icon`")
    position: int = Field(
        description="Position among the areas, lower first (the list is sorted); the order of "
        "the list is what counts, `position` rises along it. The areas stand in the order of the "
        "sidebar (#735): own things, the modules, loans, other; a member cannot change it"
    )
    tiles: list[OverviewTileOut] = Field(
        description="Tiles in the member's order (#672), never empty; hidden ones only with "
        "`include_hidden=true`, marked with `hidden`"
    )


class OverviewPreferencesIn(RequestModel):
    """The personal layout of the overview of one group, set as a whole (#672).

    Only tiles are ordered and hidden. The order of the areas follows the sidebar (#735) and is
    not part of the layout.
    """

    tiles: Annotated[
        dict[str, Annotated[list[TileKey], Shown(max_items=MAX_TILES_PER_AREA)]],
        Shown(max_items=MAX_AREAS),
    ] = Field(
        default_factory=dict,
        description="Tile keys in the wanted order, by area key; tiles not named follow behind "
        "their default predecessor",
    )
    hidden: list[TileKey] = Field(
        default_factory=list,
        max_length=MAX_HIDDEN,
        description="Keys of the tiles to hide; an empty list shows everything",
    )


class GroupInfo(ResponseModel):
    """A group of the user with their role and the modules the group uses."""

    id: uuid.UUID = Field(
        description="Id of the group, for requests that name a group by id (e.g. the recipient of "
        "an inventory share)"
    )
    slug: str = Field(description="Short name of the group, part of every group path")
    name: str
    membership_id: uuid.UUID | None = Field(
        description="Membership of the user in this group, to find their own entry where an "
        "answer names people by `membership_id`; `null` for the app admin outside the group"
    )
    role: Role = Field(
        description=(
            "Level of the user in this group: `editor` with the Notenwart role, else `member`. "
            "Only a summary, it knows neither the board nor module roles; show `role_names`"
        )
    )
    role_names: list[str] = Field(
        description=(
            "Names of the roles the user holds, for display: board first, then module roles, "
            "then own roles of the group; `Mitglied` only without another role, empty for the "
            "app admin outside the group"
        )
    )
    modules: list[ModuleInfo] = Field(
        description="Modules switched on for the group, in display order: the order the group "
        "admins set (`PUT /g/{slug}/modules/order`), else the default order"
    )
    permissions: list[str] = Field(
        description="Permission keys the user holds in this group (all their roles added up)"
    )
    read_only: bool = Field(
        description="The account of the group is read-only: every write request answers 403"
    )


class OnboardingStepInfo(ResponseModel):
    """A step of setting up the profile after the first login (#534)."""

    key: str = Field(description="Stable identifier of the step: `instruments`")
    label: str = Field(description="Name of the step in the interface")
    done: bool = Field(description="Done in at least one group of the user")


class OnboardingInfo(ResponseModel):
    """Where the user stands with setting up their profile after the first login (#534)."""

    state: OnboardingState = Field(
        description=(
            '`welcome`: new user, show the welcome note; `open`: chose "later", show a quiet '
            "hint; `done` or `skipped`: show nothing"
        )
    )
    pending: bool = Field(
        description="`true` while the app should point to the profile: welcome or open, a step open"
    )
    steps: list[OnboardingStepInfo] = Field(
        description="Steps in their order; only filled while the state is `welcome` or `open`"
    )


class OnboardingInput(RequestModel):
    """A choice in the onboarding."""

    state: Literal["open", "done", "skipped"] = Field(
        description=(
            "`open`: later (a finished onboarding stays finished), `done`: set up, "
            "`skipped`: never show it again"
        )
    )


class AvatarOut(ResponseModel):
    """The own profile picture after an upload (#611)."""

    avatar_path: str | None = Field(
        description="Path of the new picture (`/api/v1/me/avatar?v=<checksum>`), needs the token"
    )


class Me(ResponseModel):
    """The signed-in user, with everything an app needs to build its navigation."""

    id: uuid.UUID
    display_name: str
    email: str | None
    is_admin: bool = Field(
        description="App admin; holds every permission in every group of the instance"
    )
    accent: str = Field(description="Key of the accent color: petrol, red, orange, yellow, ...")
    color_mode: Literal["light", "dark", "system"] | None = Field(
        None,
        description="Own color mode of the interface: `light`, `dark` or `system`; `null` while "
        "the user has not chosen (the device decides)",
    )
    language: Literal["de", "en"] | None = Field(
        None,
        description="Own language of the web pages: `de` or `en`; `null` follows the browser. "
        "The API itself answers in the language of `Accept-Language`",
    )
    start_group: str | None = Field(
        None,
        description="Slug of the group the start page opens right away, `null` shows the list "
        "of groups",
    )
    avatar_path: str | None = Field(
        description="Path of the profile picture (needs the token), `null` shows initials"
    )
    score_columns: list[str] | None = Field(
        description="Fields the score list shows next to the title, `null` for the default"
    )
    onboarding: OnboardingInfo = Field(
        description="Setting up the profile after the first login (#534), the same as on the web"
    )
    show_recordings: bool = Field(
        False,
        description='"Meine Mappe" shows the recording link of each piece (#530), chosen on '
        "the folder page",
    )
    groups: list[GroupInfo]


class MePatch(RequestModel):
    """Personal settings of the signed-in user, changed with ``PATCH /api/v1/me`` (#922).

    Only the fields that are sent change. An explicit `null` takes a choice back: `color_mode`
    then follows the device, `language` follows the browser. The accent cannot be taken back.
    """

    accent: Omittable[AccentKey] = Field(
        None, description="Key of an accent of the palette, see `GET /api/v1/me`"
    )
    color_mode: Literal["light", "dark", "system"] | None = Field(
        None, description="`light`, `dark` or `system`; `null` takes the choice back"
    )
    language: Literal["de", "en"] | None = Field(
        None, description="`de` or `en`; `null` lets the browser decide again"
    )


class PermissionOut(ResponseModel):
    """A permission a role can grant."""

    key: str = Field(description="Stable identifier such as `noten.schreiben`")
    label: str = Field(description="Short German description for the role editor")
    module: str | None = Field(description="Key of the module that owns it, `null` for the core")


class RoleOut(ResponseModel):
    """A role of a group with the permissions it grants."""

    id: uuid.UUID
    name: str
    standard: bool = Field(
        description="Standard role (`member`, `editor`): managed by the app, read-only"
    )
    permissions: list[str] = Field(description="Permission keys, sorted")
    member_count: int = Field(description="Number of members holding the role")


class RoleInput(RequestModel):
    """Name and permissions of an own role, to create or replace it."""

    name: Annotated[str, Shown(max_length=MAX_ROLE_NAME)] = Field(
        description="Unique within the group (case-insensitive), up to 60 characters"
    )
    permissions: Annotated[
        list[Annotated[str, Shown(one_of=_permission_keys)]], Shown(max_items=MAX_IDS)
    ] = Field(default_factory=list, description="Permission keys from `GET /permissions`")


class MemberOut(ResponseModel):
    """A member of a group with the roles they hold."""

    id: uuid.UUID = Field(description="Id of the membership")
    display_name: str
    email: str | None
    role_ids: list[uuid.UUID] = Field(description="Ids of the roles the member holds")
    register_role_ids: list[uuid.UUID] = Field(
        default_factory=list,
        description="The part of `role_ids` the card index gave because a function runs "
        "(source `register`); they end with the function and cannot be taken away by hand. "
        "All others are `manual`",
    )


class MemberRolesInput(RequestModel):
    """The roles a member holds from now on."""

    role_ids: RoleIds = Field(description="At least one role of the group")


class RoleLogEntry(ResponseModel):
    """One change of a role or of the roles of a member."""

    at: datetime
    actor: str = Field(description="Display name of the user who changed it, at that time")
    action: str = Field(
        description=(
            "`role.create`, `role.update`, `role.delete`, `member.add`, `member.roles`, "
            "`member.remove`, `register.link` or `register.unlink`"
        )
    )
    subject: str = Field(description="Name of the role or of the member concerned")
    detail: str | None = Field(description="What changed, in German")


class RoleLogPage(PageOut[RoleLogEntry]):
    """One page of the log of the roles."""


class AccountGroupOut(ResponseModel):
    """A group of an account."""

    slug: str
    name: str


class LeadingGroupOut(ResponseModel):
    """A module that runs in one group of an account only, with that group (#691)."""

    key: str = Field(description="Key of the module")
    label: str = Field(description="Name of the module in the interface")
    group: AccountGroupOut | None = Field(
        description="The leading group, `null` while no group has switched the module on yet"
    )
    enabled: bool = Field(description="The leading group has the module switched on")


class LeadingGroupIn(RequestModel):
    """The group that leads a module from now on (#691)."""

    group: Annotated[str, Shown(max_length=MAX_SLUG_LENGTH)] = Field(
        description="Slug of a group of the account"
    )


class AccountOut(ResponseModel):
    """An account the user owns, with its groups."""

    id: uuid.UUID
    name: str
    state: AccountState
    groups: list[AccountGroupOut]
    leading_groups: list[LeadingGroupOut] = Field(
        description="Modules that belong to the whole club and run in one group only"
    )
    usage: list["UsageOut"] = Field(description="All counters of the account")


class ExportOut(ResponseModel):
    """An export job of an account."""

    id: uuid.UUID
    status: ExportState
    created_at: datetime
    finished_at: datetime | None
    expires_at: datetime | None = Field(description="Until when the file can be downloaded")
    size_bytes: int | None
    error: str | None = Field(description="Why a failed export failed, in German")


class ExportPage(PageOut[ExportOut]):
    """One page of the exports."""


class UsageOut(ResponseModel):
    """One counter of an account with its limit."""

    metric: QuotaMetric
    used: int = Field(description="Current value (bytes for `storage`)")
    limit: int | None = Field(description="Limit, `null` for unlimited or when limits are off")
    percent: int | None = Field(description="Share of the limit that is used, `null` without limit")
    level: Literal["ok", "warning", "full"] = Field(
        description="`ok`, `warning` (from 80 percent) or `full` (new uploads are refused)"
    )


class DayValue(ResponseModel):
    """A figure on one day."""

    day: date
    value: int


class TopScoreSetOut(ResponseModel):
    """A frequently downloaded score set."""

    title: str
    downloads: int


class ModuleFigureOut(ResponseModel):
    """One figure a module announces for the statistics."""

    key: str = Field(description="Stored name, starts with the module key, e.g. `inventar.items`")
    label: str = Field(description="German name of the figure")
    value: int = Field(
        description="Newest snapshot value, or the sum of the last 30 days for a counting figure"
    )
    kind: Literal["snapshot", "last_30_days"] = Field(
        description="`snapshot` for a nightly value, `last_30_days` for a summed counting figure"
    )


class ModuleStatsOut(ResponseModel):
    """The figures of one module the group has switched on."""

    module: str = Field(description="Key of the module")
    label: str = Field(description="Name of the module")
    figures: list[ModuleFigureOut]


class StatsOut(ResponseModel):
    """The statistics of a group; only counted figures, never who did what."""

    snapshot_day: date | None = Field(
        description="Day of the newest nightly snapshot, `null` before the first night"
    )
    current: dict[str, int] = Field(
        description=(
            "Snapshot figures of that day: `sets_complete`, `sets_incomplete`, `sets_missing`, "
            "`parts`, `storage_bytes`, `setlists`, `members`, `active_7`, `active_30`"
        )
    )
    last_30_days: dict[str, int] = Field(
        description=(
            "Counting figures of the last 30 days: `downloads`, `import_jobs`, `import_pages`, "
            "`import_wait_seconds`, `import_run_seconds`, `import_parts`, "
            "`import_parts_unchanged`"
        )
    )
    downloads_per_day: list[DayValue]
    top_score_sets: list[TopScoreSetOut] = Field(
        description="The most downloaded score sets of the last 30 days, at most 10"
    )
    import_unchanged_percent: int | None = Field(
        description="Share of imported parts confirmed unchanged, `null` without imports"
    )
    import_average_wait_seconds: int | None
    import_average_run_seconds: int | None
    modules: list[ModuleStatsOut] = Field(
        description=(
            "Figures of the modules the group has switched on, one entry per module that "
            "announces figures; empty when none does"
        )
    )


class GroupStatsOut(ResponseModel):
    """Statistics of one group of an account."""

    slug: str
    name: str
    stats: StatsOut


class AccountStatsOut(ResponseModel):
    """Statistics of an account: its groups and the history against the quota."""

    groups: list[GroupStatsOut]
    quota_history: dict[str, list[DayValue]] = Field(
        description=(
            "Per figure (`quota_storage`, `quota_members`, `quota_groups`, `quota_import_pages`) "
            "the values of the last 90 days"
        )
    )


class McpAssistantInfo(ResponseModel):
    """An AI assistant the operator set up for the MCP server (``MCP_ASSISTANTS``)."""

    key: str = Field(
        description="Key of the assistant: `claude`, `chatgpt`, `gemini`, `copilot`, "
        "`mistral` or `perplexity`"
    )
    label: str = Field(description="Name of the assistant, e.g. `Claude`")


class McpInfo(ResponseModel):
    """What a member enters in an AI assistant to connect it to the MCP server (#456)."""

    url: str = Field(
        description="Address members enter in the assistant: the server in the MCP gateway "
        "(`MCP_GATEWAY_URL`), otherwise the server itself (`MCP_PUBLIC_URL`)"
    )
    client_id: str | None = Field(
        description="Client id of the public OAuth client at the identity provider "
        "(`MCP_OIDC_CLIENT_ID`), entered as client id without secret; `null` behind a gateway, "
        "which holds the client"
    )
    gateway: bool = Field(
        description="`true` when members connect through an MCP gateway instead of directly"
    )
    assistants: list[McpAssistantInfo] = Field(
        description="Assistants whose callback addresses are registered at the identity "
        "provider, in the order of `MCP_ASSISTANTS`; empty when the operator named none"
    )


class ServerInfo(ResponseModel):
    """Public description of the installation the native app reads before the login."""

    name: str = Field(description="Name of the installation for the server list of the app")
    api_versions: list[str] = Field(description="Supported API versions, e.g. `v1`")
    issuer: OptionalText = Field(
        description="Issuer of the identity provider (`iss` of the tokens)"
    )
    discovery_url: str = Field(description="OpenID discovery document of the issuer")
    client_id: str = Field(description="Client id of the native app at the identity provider")
    audience: str = Field(description="Value the access tokens must carry in `aud`")
    scopes: list[str] = Field(description="Scopes the app asks for at the login")
    deployment_mode: str = Field(
        description="Always `selfhost`: Tutti only runs on its own server. Kept so existing "
        "apps keep working"
    )
    features: list[str] = Field(description="Switched-on features the app may use")
    source_url: str | None = Field(description="Source code of this installation (AGPL)")
    short_link_url: str = Field(
        description="Pattern of the short links in QR codes, `{code}` stands for the code; the "
        "app recognises scanned links of this server by it and resolves them with "
        "GET /api/v1/links/{code}"
    )
    app_redirect_uri: str = Field(
        description="Redirect URI of the native apps, always `tutti://oauth`; the operator "
        "registers it at the identity provider, the app may check it against its own"
    )
    mcp: McpInfo | None = Field(
        default=None,
        description="How members connect an AI assistant to the MCP server; null while "
        "`MCP_OIDC_CLIENT_ID` is not set",
    )
    languages: list[str] = Field(
        description="Languages of texts and messages (`de`, `en`); the app sends one of them "
        "in `Accept-Language`, the answers name theirs in `Content-Language` (#559)"
    )
    default_language: str = Field(
        description="Language for clients that ask for none of `languages` (`DEFAULT_LANGUAGE`)"
    )


class MemberCandidateOut(ResponseModel):
    """A signed-in user the group may take in (#919)."""

    id: uuid.UUID = Field(description="Id of the user, `user_id` of `POST /members`")
    display_name: str
    email: str | None


class MemberAddInput(RequestModel):
    """Takes a signed-in user into the group (#919)."""

    user_id: uuid.UUID = Field(description="A user of `GET /members/candidates`")
    email: str | None = Field(
        None,
        max_length=MAX_EMAIL,
        description="The address `GET /members/candidates?email=` found the user by; needed for "
        "somebody who waits without a group when the installation has several accounts",
    )
    role_ids: RoleIds = Field(
        default_factory=list,
        description="Roles the member gets, only for a caller with `gruppe.rollen` (else 403); "
        "left out the member starts as `Mitglied`",
    )


class OpenLoansOut(ResponseModel):
    """What a member still has of the group (#424, #919)."""

    total: int = Field(description="Number of open loans over all kinds")
    phrase: OptionalText = Field(
        description="The numbers by kind as one sentence part, `null` without"
    )


class LeaveOut(ResponseModel):
    """Answer of leaving a group (#919)."""

    open_loans: OpenLoansOut = Field(
        description="What the member still has to give back; leaving works anyway"
    )


class GroupSettingsIn(RequestModel):
    """Name and print design of a group, as under Administration → General (#918)."""

    name: Annotated[str, Shown(max_length=MAX_NAME_LENGTH)] = Field(
        min_length=1, description="Display name of the group"
    )
    print_primary_color: PrintColor = Field(description="Primary color of printouts as `#rrggbb`")
    print_accent_color: PrintColor = Field(description="Accent color of printouts as `#rrggbb`")
    print_font: Annotated[str, Shown(one_of=lambda: PRINT_FONTS)] = Field(
        description="Font of printouts, a key of `print_fonts` of the settings"
    )


class GroupSlugIn(RequestModel):
    """The new short name of a group (#918)."""

    slug: str = Field(
        max_length=MAX_SLUG_LENGTH,
        description="New short name, normalised like at creation; the old address redirects",
    )


class GroupModulesIn(RequestModel):
    """The modules a group switches on (#918)."""

    modules: list[ModuleKey] = Field(
        max_length=50,
        description="Keys of the modules that are on afterwards; modules left out are off, "
        "their data stays",
    )


class GroupModuleSwitchOut(ResponseModel):
    """A module with its state in a group (#918)."""

    key: str
    label: str = Field(description="Name of the module in the interface")
    enabled: bool = Field(description="Switched on for the group")
    available: bool = Field(
        description="The quota profile of the account includes the module; one that is not cannot "
        "be switched on"
    )
    leading_group: str | None = Field(
        description="Name of another group of the account that leads the module; it runs there and "
        "cannot be switched on here. `null` for every other module"
    )


class GroupSettingsOut(ResponseModel):
    """All settings of a group under Administration → General (#918)."""

    name: str
    slug: str
    print_primary_color: str = Field(description="`#rrggbb`")
    print_accent_color: str = Field(description="`#rrggbb`")
    print_font: str = Field(description="Key of the print font, one of `print_fonts`")
    print_fonts: list[str] = Field(description="Keys of the print fonts the group may choose")
    modules: list[GroupModuleSwitchOut] = Field(description="Every module, in default order")
    logo_name: str | None = Field(
        description="Name of the uploaded logo file, empty without logo or when unknown"
    )
    has_logo: bool
    logo_uploaded_at: datetime | None = Field(description="When the logo was uploaded")
    heading_font_name: str | None = Field(
        description="Display name of the heading font of printouts, empty without one"
    )
