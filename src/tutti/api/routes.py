# SPDX-License-Identifier: AGPL-3.0-or-later
"""Core endpoints of the API under /api/v1.

Modules bring their own endpoints; the core only has what the app needs before any module data.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from tutti import i18n
from tutti.access import (
    ApiGroupAccess,
    ApiMemberAccess,
    ApiUser,
    GroupContext,
    all_permission_keys,
    is_assistant_call,
    without_assistant_blocked,
)
from tutti.api.answers import JPEG, PNG, WEBP, file_answer
from tutti.api.errors import refusal, refused_field
from tutti.api.schemas import (
    AvatarOut,
    GroupInfo,
    McpAssistantInfo,
    McpInfo,
    Me,
    MePatch,
    ModuleInfo,
    OnboardingInfo,
    OnboardingInput,
    OnboardingStepInfo,
    OverviewAreaOut,
    OverviewPreferencesIn,
    OverviewTileOut,
    ServerInfo,
)
from tutti.auth.providers import APP_REDIRECT_URI
from tutti.config import Settings
from tutti.db import DbSession
from tutti.display_text import shown
from tutti.groups.roles import held_role_names
from tutti.groups.routes import avatar_response, remove_own_picture, save_own_picture
from tutti.groups.service import visible_groups
from tutti.i18n import SUPPORTED, _
from tutti.links.service import link_url
from tutti.mcp_setup import (
    configured_assistants,
    connect_url,
    gateway_url,
    mcp_enabled,
    member_client_id,
)
from tutti.models import AccountState, Membership, OnboardingState, Role, User
from tutti.modules import ordered_modules, overview_sections
from tutti.onboarding import choose_state, onboarding_status
from tutti.overview_edit import OverviewNotCustomizable, reset_layout, save_layout
from tutti.overview_prefs import InvalidOverviewPrefs
from tutti.palette import accent_by_key
from tutti.preferences import (
    COLOR_MODES,
    InvalidPreferenceError,
    set_accent,
    set_color_mode,
    set_language,
)
from tutti.quotas.entitlements import limits_enforced
from tutti.storage import RejectedUploadError

router = APIRouter(prefix="/api/v1", tags=["api"])


def server_features(settings: Settings) -> list[str]:
    """Lists the switched-on features of the installation that change what the app may do.

    :param settings: Settings of the installation.
    :return: Feature keys, sorted.
    """
    # The delta sync of the offline folder (GET /api/v1/g/{slug}/sync), that of the inventory
    # (GET /api/v1/g/{slug}/inventory/sync, where the group has the module), that of the planning
    # (GET /api/v1/g/{slug}/organisation/sync, #451), the committee sync
    # (GET /api/v1/g/{slug}/committee/sync, #601), that of the books and of the own expense claims
    # (GET /api/v1/g/{slug}/accounting/sync, #706), that of the card index
    # (GET /api/v1/g/{slug}/register/sync) and short links in QR codes (GET /api/v1/links/{code})
    features = {
        "accounting_sync",
        "committee_sync",
        # Old group slugs redirect to the current one (302 for reading, 307 otherwise, #830)
        "group_slug_redirects",
        # A writing request with an Idempotency-Key can be sent again (#1061)
        "idempotency_keys",
        "inventory_sync",
        "organisation_sync",
        "register_sync",
        "score_sync",
        "short_links",
    }
    # Limits apply with quotas and on a demo installation, 409 quota_exceeded is possible then
    if limits_enforced(settings):
        features.add("quotas")
    # Demo installation: the app offers the demo users (POST /api/v1/demo/token) instead of the IdP
    if settings.demo_mode:
        features.add("demo")
    # Calendar subscription with a secret link (/api/v1/me/calendar, #604), on unless switched off
    if settings.calendar_feeds_enabled:
        features.add("calendar_feed")
    # "app_membership" (invitation links and join requests) is gone: members are taken in by
    # the board from the web, clients without the key show no way to join
    return sorted(features)


@router.get("/server")
def server(request: Request) -> ServerInfo:
    """Describes the installation for the login of the native app, without any login.

    The app knows no fixed server: the user enters the address, the app reads issuer, client id
    and audience here and logs in with them. The answer holds nothing secret and nothing about
    users or groups.

    :param request: Current request, its app holds the settings.
    :return: The description.
    :raises HTTPException: 404 when the API is switched off, like every API route.
    """
    settings: Settings = request.app.state.settings
    if not settings.oidc_api_audience:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    issuer = settings.api_issuer.rstrip("/")
    return ServerInfo(
        name=settings.instance_name,
        api_versions=["v1"],
        issuer=settings.api_issuer,
        discovery_url=f"{issuer}/.well-known/openid-configuration",
        client_id=settings.oidc_api_client_id or settings.oidc_api_audience,
        audience=settings.oidc_api_audience,
        # OIDC_API_SCOPES, by default the scopes of the web login
        scopes=settings.oidc_api_scopes,
        deployment_mode="selfhost",
        features=server_features(settings),
        source_url=settings.source_url or None,
        short_link_url=link_url(settings, "{code}"),
        app_redirect_uri=APP_REDIRECT_URI,
        mcp=mcp_info(settings),
        languages=list(i18n.SUPPORTED),
        default_language=settings.default_language,
    )


def mcp_info(settings: Settings) -> McpInfo | None:
    """Describes how members connect an AI assistant, for ``GET /api/v1/server`` (#456).

    :param settings: Settings of the installation.
    :return: Address, client id and assistants, ``None`` while neither ``MCP_OIDC_CLIENT_ID``
        nor ``MCP_GATEWAY_URL`` is set.
    """
    if not mcp_enabled(settings):
        return None
    return McpInfo(
        url=connect_url(settings),
        client_id=member_client_id(settings) or None,
        gateway=bool(gateway_url(settings)),
        assistants=[
            McpAssistantInfo(key=assistant.key, label=assistant.label)
            for assistant in configured_assistants(settings)
        ],
    )


@router.get("/ping")
def ping(user: ApiUser) -> dict[str, str]:
    """Checks that the token is accepted, for the app to test a fresh login.

    :param user: User of the Bearer token.
    :return: The subject of the user.
    """
    return {"status": "ok", "sub": user.oidc_subject}


@router.get("/g/{slug}/ping")
def group_ping(context: ApiGroupAccess) -> dict[str, str]:
    """Checks that the token's user belongs to the group and reports their role.

    :param context: Group context of the Bearer token's user.
    :return: The slug of the group and the role of the user in it.
    """
    return {"slug": context.group.slug, "role": context.role.value}


def overview_areas(
    request: Request, context: GroupContext, db: DbSession, *, include_hidden: bool
) -> list[OverviewAreaOut]:
    """Builds the overview of the member in their own order (#672).

    :param request: Current request, for the settings (calendar subscription on or off).
    :param context: Group context of the Bearer token's user.
    :param db: Database session of the request, for the personal tiles.
    :param include_hidden: ``True`` keeps the tiles the member hid, marked ``hidden``; otherwise
        they are left out and ``hidden`` is always false.
    :return: Areas in sidebar order with their tiles; paths are relative to the group.
        ``position`` is the place in the list (rising in list order).
    """
    base = f"/g/{context.group.slug}"
    return [
        OverviewAreaOut(
            key=section.area.key,
            title=section.title,
            icon=section.area.icon,
            position=position,
            tiles=[
                OverviewTileOut(
                    key=tile.key,
                    title=tile.title,
                    description=tile.description,
                    icon=tile.icon,
                    path=tile.url.removeprefix(base),
                    hidden=tile.hidden,
                )
                for tile in section.tiles
            ],
        )
        for position, section in enumerate(
            overview_sections(
                db,
                context,
                include_hidden=include_hidden,
                calendar=request.app.state.settings.calendar_feeds_enabled,
            )
        )
    ]


@router.get("/g/{slug}/overview")
def group_overview(
    request: Request,
    context: ApiGroupAccess,
    db: DbSession,
    include_hidden: Annotated[
        bool, Query(description="Include the tiles the member hid, marked `hidden: true`")
    ] = False,
) -> list[OverviewAreaOut]:
    """Lists the tiles of the group, sorted into areas (#668, #672).

    The web shows the blocks of ``/mine/blocks`` instead (#1365). Only modules the group has on,
    only tiles the user may open, areas without a tile left out, the member's own things under
    "mine". Areas come in the order of the sidebar (#735), tiles in the order the member chose.
    Tiles they hid are left out (``hidden`` is then always false), so
    clients that know nothing of the layout keep working; with ``include_hidden=true`` they come
    with ``hidden`` set, for the edit mode of an app. Titles follow the language of the request
    (`Accept-Language`).

    :param request: Current request.
    :param context: Group context of the Bearer token's user.
    :param db: Database session of the request, for the personal tiles.
    :param include_hidden: Also list the hidden tiles, marked ``hidden``.
    :return: Areas in display order with their tiles; paths are relative to the group.
    """
    return overview_areas(request, context, db, include_hidden=include_hidden)


@router.put("/g/{slug}/overview/preferences")
def set_overview_preferences(
    request: Request, body: OverviewPreferencesIn, context: ApiMemberAccess, db: DbSession
) -> list[OverviewAreaOut]:
    """Sets the member's own layout of the overview of this group as a whole (#672).

    Keys the member does not have right now (module off, no right) are kept and work again when
    they come back; rights are never touched. The layout belongs to the membership, so it is
    separate for every group.

    :param request: Current request.
    :param body: Tiles per area and hidden tiles, by key.
    :param context: Group context of the Bearer token's user, a member.
    :param db: Database session of the request.
    :return: The overview after the change, like ``GET /g/{slug}/overview?include_hidden=true``
        (the app is in its edit mode and needs the hidden tiles).
    :raises HTTPException: 422 for malformed keys or lists that are too long.
    """
    try:
        save_layout(db, context, body.tiles, body.hidden)
    except InvalidOverviewPrefs as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    except OverviewNotCustomizable as error:  # pragma: no cover - guarded by the dependency
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error
    db.commit()
    return overview_areas(request, context, db, include_hidden=True)


@router.delete("/g/{slug}/overview/preferences")
def reset_overview_preferences(
    request: Request, context: ApiMemberAccess, db: DbSession
) -> list[OverviewAreaOut]:
    """Resets the member's layout of the overview of this group to the default (#672).

    Registry order, nothing hidden. Works without a stored layout, too.

    :param request: Current request.
    :param context: Group context of the Bearer token's user, a member.
    :param db: Database session of the request.
    :return: The default overview, like ``GET /g/{slug}/overview?include_hidden=true``.
    """
    reset_layout(db, context)
    db.commit()
    return overview_areas(request, context, db, include_hidden=True)


@router.get("/me")
def me(
    request: Request,
    user: ApiUser,
    db: DbSession,
    assistant: Annotated[bool, Depends(is_assistant_call)],
) -> Me:
    """Describes the signed-in user: profile, groups with roles and the modules of each group.

    The app builds its navigation from this, like the web builds it from the same registry. Only
    groups of the user appear, a group they do not belong to does not exist for them. The app
    admin sees every group with every permission.

    :param request: Current request, its app holds the installation default of the accent.
    :param user: User of the Bearer token.
    :param db: Database session of the request.
    :param assistant: Whether the call comes through the MCP server (never in the app users
        reach): the permissions are those of an assistant, without the confidential items of the
        committee (#602).
    :return: The profile.
    """
    memberships = {
        membership.group_id: membership
        for membership in db.scalars(
            select(Membership)
            .where(Membership.user_id == user.id)
            .options(selectinload(Membership.roles))
        )
    }
    everything = sorted(all_permission_keys())
    groups = []
    visible = visible_groups(db, user)
    for group in visible:
        membership = memberships.get(group.id)
        if user.is_admin:
            held = everything
        elif membership is not None:
            held = sorted({key for r in membership.roles for key in r.permission_keys})
        else:
            held = []
        if assistant:
            held = without_assistant_blocked(held)
        groups.append(
            GroupInfo(
                id=group.id,
                slug=group.slug,
                name=group.name,
                membership_id=membership.id if membership is not None else None,
                # The admin outside a group counts as Notenwart, the level that holds rights
                role=membership.role if membership is not None else Role.EDITOR,
                role_names=held_role_names(membership.roles) if membership is not None else [],
                read_only=group.account.state == AccountState.READ_ONLY,
                permissions=held,
                modules=[
                    ModuleInfo(key=m.key, label=shown(m.label)) for m in ordered_modules(group)
                ],
            )
        )
    default_accent = request.app.state.settings.accent
    return Me(
        id=user.id,
        display_name=user.display_name,
        email=user.email,
        is_admin=user.is_admin,
        accent=accent_by_key(user.accent or default_accent).key,
        color_mode=user.color_mode if user.color_mode in COLOR_MODES else None,
        language=user.language if user.language in SUPPORTED else None,
        start_group=next((g.slug for g in visible if g.id == user.default_group_id), None),
        avatar_path=own_avatar_path(user),
        score_columns=user.score_columns,
        onboarding=onboarding_info(db, user),
        show_recordings=user.show_recordings,
        groups=groups,
    )


@router.patch("/me")
def update_me(
    request: Request,
    body: MePatch,
    user: ApiUser,
    db: DbSession,
    assistant: Annotated[bool, Depends(is_assistant_call)],
) -> Me:
    """Changes the personal settings of the user: accent, color mode and language (#922).

    They are stored at the account, so they hold on every device and in the web pages. Only the
    fields that are sent change; `null` takes back the color mode or the language.

    :param request: Current request.
    :param body: The fields to change.
    :param user: User of the Bearer token.
    :param db: Database session of the request.
    :param assistant: Whether the call comes through the MCP server.
    :return: The profile after the change, like ``GET /api/v1/me``.
    :raises HTTPException: 422 for an accent that is not in the palette or `null`.
    """
    sent = body.model_fields_set
    try:
        if "accent" in sent:
            if body.accent is None:
                raise InvalidPreferenceError(
                    _("Die Akzentfarbe lässt sich nicht zurücknehmen."), "accent"
                )
            set_accent(user, body.accent)
        # The demo users are shared, so these two never reach the account there (like the web)
        keeps = not request.app.state.settings.demo_mode
        if "color_mode" in sent and keeps:
            set_color_mode(user, body.color_mode)
        if "language" in sent and keeps:
            set_language(user, body.language)
    except InvalidPreferenceError as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    db.commit()
    return me(request, user, db, assistant)


def onboarding_info(db: DbSession, user: User) -> OnboardingInfo:
    """Describes the onboarding of the user for the app (#534).

    :param db: Database session of the request.
    :param user: The user.
    :return: State, whether to point to the profile, and the steps while it runs.
    """
    current = onboarding_status(db, user)
    return OnboardingInfo(
        state=current.state,
        pending=current.pending,
        steps=[
            OnboardingStepInfo(key=step.key, label=str(step.label), done=done)
            for step, done in (current.steps if current.active else [])
        ],
    )


@router.put("/me/onboarding")
def set_onboarding(body: OnboardingInput, user: ApiUser, db: DbSession) -> OnboardingInfo:
    """Stores a choice in the onboarding: later, done or skipped (#534).

    The web and the apps share the state, a note dismissed in one is gone in the other. ``open``
    never brings back a finished onboarding.

    :param body: The chosen state.
    :param user: User of the Bearer token.
    :param db: Database session of the request.
    :return: The onboarding after the change.
    """
    choose_state(user, OnboardingState(body.state))
    db.commit()
    return onboarding_info(db, user)


@router.get(
    "/me/avatar",
    response_class=Response,
    responses=file_answer(PNG, JPEG, WEBP, ranges=True, etag=True),
)
def own_avatar(request: Request, user: ApiUser) -> Response:
    """Sends the own profile picture through the delivery path of the web.

    :param request: Current request.
    :param user: User of the Bearer token.
    :return: The picture, or 304 when the app has it already.
    :raises HTTPException: 404 when the user has no picture.
    """
    return avatar_response(request, user)


@router.put("/me/avatar")
def upload_own_avatar(
    request: Request,
    user: ApiUser,
    db: DbSession,
    file: Annotated[UploadFile, File(description="Picture as PNG, JPEG or WebP, at most 1 MB")],
) -> AvatarOut:
    """Stores a picture as the own profile picture, replacing an earlier one (#611).

    The picture is checked by its content and shrunk to at most 256 px; it goes before the
    picture of the identity provider and Gravatar and no login replaces it.

    :param request: Current request.
    :param user: User of the Bearer token.
    :param db: Database session of the request.
    :param file: The picture.
    :return: The path of the new picture.
    :raises HTTPException: 404 when uploading is switched off, 422 for a file that is too large
        or no usable picture, 429 over the upload limit.
    """
    try:
        save_own_picture(request, user, file)
    except RejectedUploadError as error:
        raise refused_field("file", error.message) from error
    db.commit()
    return AvatarOut(avatar_path=own_avatar_path(user))


@router.delete("/me/avatar", status_code=status.HTTP_204_NO_CONTENT)
def delete_own_avatar(request: Request, user: ApiUser, db: DbSession) -> Response:
    """Removes the own uploaded profile picture; the next login fetches the other sources again.

    Works with uploading switched off, too.

    :param request: Current request.
    :param user: User of the Bearer token.
    :param db: Database session of the request.
    :return: Empty answer.
    :raises HTTPException: 404 without an own uploaded picture.
    """
    remove_own_picture(request, user)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def own_avatar_path(user: User) -> str | None:
    """Builds the API path of the own picture, with the checksum that changes with the picture.

    :param user: The user.
    :return: The path, ``None`` without a picture.
    """
    if user.picture_sha256 is None:
        return None
    return f"/api/v1/me/avatar?v={user.picture_sha256[:12]}"
