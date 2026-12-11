# SPDX-License-Identifier: AGPL-3.0-or-later
"""Response models of the core endpoints; they define the OpenAPI schema the apps generate from."""

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from tutti.models import AccountState, ExportState, OnboardingState, QuotaMetric, Role


class ModuleInfo(BaseModel):
    """A module a group has switched on."""

    key: str = Field(description="Stable identifier of the module, e.g. `noten`")
    label: str = Field(description="Name of the module in the interface")


class ModuleOrderIn(BaseModel):
    """The order of the modules of a group, set by a group admin (#738)."""

    modules: list[str] = Field(
        max_length=50,
        description="Module keys, first to last; keys of switched-off modules are allowed, "
        "modules left out follow in the default order",
    )


class ModuleOrderOut(BaseModel):
    """The switched-on modules of a group in display order (#738)."""

    modules: list[ModuleInfo] = Field(
        description="Modules switched on for the group, in display order (sidebar, start page)"
    )


class OverviewTileOut(BaseModel):
    """A tile of the overview page of a group (#668)."""

    key: str = Field(
        description="Stable identifier of the tile, e.g. `scores`; stays the same across releases"
    )
    title: str = Field(description="Title in the language of the request")
    description: str = Field(
        description="One short sentence in the language of the request, may be empty"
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


class OverviewAreaOut(BaseModel):
    """A heading of the overview page with the tiles the user may see in it (#668)."""

    key: str = Field(description="Stable identifier of the area, e.g. `music` or `mine`")
    title: str = Field(description="Heading in the language of the request")
    icon: str = Field(description="Name of a Bootstrap Icons icon, see `OverviewTileOut.icon`")
    order: int = Field(
        description="Position among the areas, lower first (the list is sorted); the order of "
        "the list is what counts, `order` rises along it. The areas stand in the order of the "
        "sidebar (#735): own things, the modules, loans, other; a member cannot change it"
    )
    tiles: list[OverviewTileOut] = Field(
        description="Tiles in the member's order (#672), never empty; hidden ones only with "
        "`include_hidden=true`, marked with `hidden`"
    )


class OverviewPreferencesIn(BaseModel):
    """The personal layout of the overview of one group, set as a whole (#672).

    Only tiles are ordered and hidden. The order of the areas follows the sidebar (#735) and is
    not part of the layout; a field ``areas`` sent by an older client is ignored (extra fields
    are not rejected by this model).
    """

    tiles: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Tile keys in the wanted order, by area key; tiles not named follow behind "
        "their default predecessor",
    )
    hidden: list[str] = Field(
        default_factory=list,
        max_length=500,
        description="Keys of the tiles to hide; an empty list shows everything",
    )


class GroupInfo(BaseModel):
    """A group of the user with their role and the modules the group uses."""

    slug: str = Field(description="Short name of the group, part of every group path")
    name: str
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


class OnboardingStepInfo(BaseModel):
    """A step of setting up the profile after the first login (#534)."""

    key: str = Field(description="Stable identifier of the step: `instruments`")
    label: str = Field(description="Name of the step in the interface")
    done: bool = Field(description="Done in at least one group of the user")


class OnboardingInfo(BaseModel):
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


class OnboardingInput(BaseModel):
    """A choice in the onboarding."""

    state: Literal["open", "done", "skipped"] = Field(
        description=(
            "`open`: later (a finished onboarding stays finished), `done`: set up, "
            "`skipped`: never show it again"
        )
    )


class AvatarOut(BaseModel):
    """The own profile picture after an upload (#611)."""

    avatar_url: str | None = Field(
        description="Path of the new picture (`/api/v1/me/avatar?v=<checksum>`), needs the token"
    )


class Me(BaseModel):
    """The signed-in user, with everything an app needs to build its navigation."""

    id: uuid.UUID
    display_name: str
    email: str | None
    is_admin: bool = Field(
        description="App admin; holds every permission in every group of the instance"
    )
    accent: str = Field(description="Key of the accent color: petrol, red, orange, yellow, ...")
    avatar_url: str | None = Field(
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


class PermissionOut(BaseModel):
    """A permission a role can grant."""

    key: str = Field(description="Stable identifier such as `noten.schreiben`")
    label: str = Field(description="Short German description for the role editor")
    module: str | None = Field(description="Key of the module that owns it, `null` for the core")


class RoleOut(BaseModel):
    """A role of a group with the permissions it grants."""

    id: uuid.UUID
    name: str
    standard: bool = Field(
        description="Standard role (`member`, `editor`): managed by the app, read-only"
    )
    permissions: list[str] = Field(description="Permission keys, sorted")
    member_count: int = Field(description="Number of members holding the role")


class RoleInput(BaseModel):
    """Name and permissions of an own role, to create or replace it."""

    name: str = Field(description="Unique within the group (case-insensitive), up to 60 characters")
    permissions: list[str] = Field(
        default_factory=list, description="Permission keys from `GET /permissions`"
    )


class MemberOut(BaseModel):
    """A member of a group with the roles they hold."""

    id: uuid.UUID = Field(description="Id of the membership")
    display_name: str
    email: str | None
    role_ids: list[uuid.UUID] = Field(description="Ids of the roles the member holds")
    # Still required in the schema: generated v1 clients keep the field as it was
    from_oidc: Literal[False] = Field(
        description="Always `false`: memberships are kept in the app, the IdP grants none. "
        "Kept for clients of v1",
    )


class MemberRolesInput(BaseModel):
    """The roles a member holds from now on."""

    role_ids: list[uuid.UUID] = Field(description="At least one role of the group")


class RoleLogEntry(BaseModel):
    """One change of a role or of the roles of a member."""

    at: datetime
    actor: str = Field(description="Display name of the user who changed it, at that time")
    action: str = Field(
        description=(
            "`role.create`, `role.update`, `role.delete`, `member.add`, `member.roles` "
            "or `member.remove`"
        )
    )
    subject: str = Field(description="Name of the role or of the member concerned")
    detail: str | None = Field(description="What changed, in German")


class AccountGroupOut(BaseModel):
    """A group of an account."""

    slug: str
    name: str


class AccountOut(BaseModel):
    """An account the user owns, with its groups."""

    id: uuid.UUID
    name: str
    state: AccountState
    groups: list[AccountGroupOut]
    usage: list["UsageOut"] = Field(description="All counters of the account")


class ExportOut(BaseModel):
    """An export job of an account."""

    id: uuid.UUID
    state: ExportState
    created_at: datetime
    finished_at: datetime | None
    expires_at: datetime | None = Field(description="Until when the file can be downloaded")
    size_bytes: int | None
    error: str | None = Field(description="Why a failed export failed, in German")


class UsageOut(BaseModel):
    """One counter of an account with its limit."""

    metric: QuotaMetric
    used: int = Field(description="Current value (bytes for `storage`)")
    limit: int | None = Field(description="Limit, `null` for unlimited or when limits are off")
    percent: int | None = Field(description="Share of the limit that is used, `null` without limit")
    level: str = Field(
        description="`ok`, `warning` (from 80 percent) or `full` (new uploads are refused)"
    )


class DayValue(BaseModel):
    """A figure on one day."""

    day: date
    value: int


class TopScoreSetOut(BaseModel):
    """A frequently downloaded score set."""

    title: str
    downloads: int


class ModuleFigureOut(BaseModel):
    """One figure a module announces for the statistics."""

    key: str = Field(description="Stored name, starts with the module key, e.g. `inventar.items`")
    label: str = Field(description="German name of the figure")
    value: int = Field(
        description="Newest snapshot value, or the sum of the last 30 days for a counting figure"
    )
    kind: Literal["snapshot", "last_30_days"] = Field(
        description="`snapshot` for a nightly value, `last_30_days` for a summed counting figure"
    )


class ModuleStatsOut(BaseModel):
    """The figures of one module the group has switched on."""

    module: str = Field(description="Key of the module")
    label: str = Field(description="Name of the module")
    figures: list[ModuleFigureOut]


class StatsOut(BaseModel):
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


class GroupStatsOut(BaseModel):
    """Statistics of one group of an account."""

    slug: str
    name: str
    stats: StatsOut


class AccountStatsOut(BaseModel):
    """Statistics of an account: its groups and the history against the quota."""

    groups: list[GroupStatsOut]
    quota_history: dict[str, list[DayValue]] = Field(
        description=(
            "Per figure (`quota_storage`, `quota_members`, `quota_groups`, `quota_import_pages`) "
            "the values of the last 90 days"
        )
    )


class McpAssistantInfo(BaseModel):
    """An AI assistant the operator set up for the MCP server (``MCP_ASSISTANTS``)."""

    key: str = Field(
        description="Key of the assistant: `claude`, `chatgpt`, `gemini`, `copilot`, "
        "`mistral` or `perplexity`"
    )
    label: str = Field(description="Name of the assistant, e.g. `Claude`")


class McpInfo(BaseModel):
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


class ServerInfo(BaseModel):
    """Public description of the installation the native app reads before the login."""

    name: str = Field(description="Name of the installation for the server list of the app")
    api_versions: list[str] = Field(description="Supported API versions, e.g. `v1`")
    issuer: str = Field(description="Issuer of the identity provider (`iss` of the tokens)")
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
