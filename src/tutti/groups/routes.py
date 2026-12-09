# SPDX-License-Identifier: AGPL-3.0-or-later
"""Routes for groups: start page, overview, logo, print design, profile and old admin addresses.

``global_router`` holds the routes outside of a group, ``group_router`` those below
``/g/{slug}``. The administration lives in ``tutti.admin``; the former addresses of its
pages stay here as redirects.
"""

import uuid
from collections.abc import Sequence
from typing import Annotated, Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from tutti.access import (
    READ_ONLY_MESSAGE,
    AdminUser,
    GroupAccess,
    GroupAccessForLeaving,
    GroupContext,
    MemberAccess,
)
from tutti.app_setup import setup_context
from tutti.auth.session import CurrentUser, safe_next_path
from tutti.avatars import (
    MAX_PICTURE_BYTES,
    PICTURE_HEADERS,
    PICTURE_MEDIA_TYPES,
    PICTURE_SOURCE_MANUAL,
    delete_picture,
    picture_source,
    prepare_upload,
    store_picture,
    stored_picture_key,
)
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.flash import flash
from tutti.groups.accounts import owned_accounts
from tutti.groups.design import (
    HEADING_FONT_HEADERS,
    HEADING_FONT_MEDIA_TYPE,
    LOGO_HEADERS,
    design_css,
    logo_media_type,
)
from tutti.groups.membership import leave_group
from tutti.groups.role_admin import RoleError
from tutti.groups.service import visible_groups
from tutti.i18n import N_, _
from tutti.loans.service import OpenLoansSummary, open_loans_of_member, summarise_open_loans
from tutti.mcp_setup import mcp_setup_context
from tutti.models import (
    AccountState,
    Group,
    Instrument,
    MemberInstrument,
    Membership,
    OnboardingState,
    User,
)
from tutti.modules import OverviewSection, overview_sections
from tutti.onboarding import choose_state, finish_if_complete, onboarding_status
from tutti.overview_edit import (
    OverviewNotCustomizable,
    UnknownOverviewKey,
    move_area,
    move_tile,
    reset_layout,
    set_tile_hidden,
)
from tutti.overview_prefs import KEY_PATTERN
from tutti.parts import MAX_PART_LENGTH, MAX_TUNING_LENGTH, clean_part, clean_tuning
from tutti.permissions import GROUP_ADMIN
from tutti.quotas.usage import usage_of
from tutti.ratelimit import enforce
from tutti.responses import file_with_etag
from tutti.storage import RejectedUploadError
from tutti.templating import templates

global_router = APIRouter()
group_router = APIRouter(prefix="/g/{slug}")


def redirect_to(path: str) -> RedirectResponse:
    """Redirects with 303, so the browser follows a form post with GET.

    :param path: Target path.
    :return: Redirect response.
    """
    return RedirectResponse(path, status.HTTP_303_SEE_OTHER)


def not_found() -> HTTPException:
    """Creates the 404 error used for objects outside of the group.

    :return: Exception to raise.
    """
    return HTTPException(status.HTTP_404_NOT_FOUND)


def moved_to(path: str) -> RedirectResponse:
    """Redirects a former address with 307, which keeps the method and is not cached for good.

    :param path: New path.
    :return: Redirect response.
    """
    return RedirectResponse(path, status.HTTP_307_TEMPORARY_REDIRECT)


def start_group(user: User, groups: Sequence[Group], owns_accounts: bool) -> Group | None:
    """Picks the group the start page opens right away (#255).

    The default group of the profile comes first, while the user still sees it. Otherwise the
    only group opens, unless the user owns an account, whose link is on the start page.

    :param user: Logged-in user.
    :param groups: Groups the user sees (``visible_groups``).
    :param owns_accounts: Whether the user owns an account.
    :return: The group to open, ``None`` for the list.
    """
    chosen = next((group for group in groups if group.id == user.default_group_id), None)
    if chosen is not None:
        return chosen
    if len(groups) == 1 and not owns_accounts:
        return groups[0]
    return None


@global_router.get("/", response_class=HTMLResponse)
def home(
    request: Request,
    user: CurrentUser,
    db: DbSession,
    show_all: Annotated[bool, Query(alias="all")] = False,
) -> Response:
    """Shows the start page with the groups of the user, or opens the start group.

    :param request: Current request.
    :param user: Logged-in user.
    :param db: Database session of the request.
    :param show_all: ``True`` shows the list even with a start group (``/?all=1``).
    :return: Rendered start page, or a redirect to the start group.
    """
    groups = visible_groups(db, user)
    accounts = owned_accounts(db, user)
    group = None if show_all else start_group(user, groups, bool(accounts))
    if group is not None:
        return redirect_to(f"/g/{group.slug}")
    return templates.TemplateResponse(
        request,
        "home.html",
        {"user": user, "groups": groups, "owned_accounts": accounts},
    )


@global_router.get("/groups/new")
def legacy_new_group(user: AdminUser) -> Response:
    """Redirects the former address of the form for a new group.

    :param user: Logged-in app admin.
    :return: Redirect to the form in the app administration.
    """
    return moved_to("/admin/groups/new")


@group_router.get("", response_class=HTMLResponse)
def group_overview(request: Request, ctx: GroupAccess, db: DbSession) -> HTMLResponse:
    """Shows the start page of a group.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: Rendered overview.
    """
    warnings = []
    if ctx.can(GROUP_ADMIN):
        # Admins hear about a counter at 80 percent, before an upload is refused
        lines = usage_of(db, request.app.state.settings, ctx.group.account_id)
        warnings = [line for line in lines if line.level != "ok"]
    sections = overview_sections(db, ctx, include_hidden=ctx.is_member)
    hidden_count = sum(link.hidden for section in sections for link in section.tiles)
    return templates.TemplateResponse(
        request,
        "groups/overview.html",
        {
            "ctx": ctx,
            "usage_warnings": warnings,
            # Tiles of the modules by area, with the member's own things (#210); tiles the member
            # hid (#672) are left out here and only counted for the hint below the areas
            "sections": without_hidden_tiles(sections) if hidden_count else sections,
            "hidden_count": hidden_count,
            # The edit mode saves the layout; a read-only account cannot, so no way leads there
            "can_customize": ctx.is_member and not read_only(ctx),
        },
    )


def read_only(ctx: GroupContext) -> bool:
    """Tells whether the account of the group is read-only, so nothing may be saved (#672).

    :param ctx: Group context of the request.
    :return: ``True`` for an account in the state ``read_only``.
    """
    return ctx.group.account.state == AccountState.READ_ONLY


def without_hidden_tiles(sections: Sequence[OverviewSection]) -> list[OverviewSection]:
    """Drops the tiles the member hid and the areas that have nothing left (#672).

    :param sections: Result of ``overview_sections`` with hidden tiles included.
    :return: The sections as the normal overview shows them.
    """
    shown = []
    for section in sections:
        tiles = tuple(link for link in section.tiles if not link.hidden)
        if tiles:
            shown.append(OverviewSection(section.area, tiles))
    return shown


def edit_path(ctx: GroupContext, anchor: str = "") -> str:
    """Builds the address of the edit mode of the overview.

    :param ctx: Group context of the request.
    :param anchor: Id of the element the browser scrolls to, without ``#``.
    :return: Path, with a fragment when an anchor is given.
    """
    return f"/g/{ctx.group.slug}/overview/edit" + (f"#{anchor}" if anchor else "")


@group_router.get("/overview/edit", response_class=HTMLResponse)
def overview_edit(request: Request, ctx: MemberAccess, db: DbSession) -> HTMLResponse:
    """Shows the edit mode of the overview (#672); only members have a layout to edit.

    :param request: Current request.
    :param ctx: Group context of a member; an app admin without membership gets 404.
    :param db: Database session of the request.
    :return: The edit page.
    :raises HTTPException: 403 in a read-only account, where the layout cannot be saved.
    """
    if read_only(ctx):
        raise HTTPException(status.HTTP_403_FORBIDDEN, READ_ONLY_MESSAGE)
    return templates.TemplateResponse(
        request,
        "groups/overview_edit.html",
        {"ctx": ctx, "sections": overview_sections(db, ctx, include_hidden=True)},
    )


def overview_key(value: str) -> str:
    """Checks the shape of an area or tile key sent by a form.

    :param value: Submitted key.
    :return: The key.
    :raises HTTPException: 404 for a malformed key, like for an unknown one.
    """
    if not KEY_PATTERN.fullmatch(value):
        raise not_found()
    return value


def after_overview_edit(db: DbSession, ctx: GroupContext, anchor: str = "") -> RedirectResponse:
    """Saves the change and sends the browser back to the edit mode (htmx follows and swaps it).

    :param db: Database session of the request, committed here.
    :param ctx: Group context of the request.
    :param anchor: Id of the element the browser scrolls to.
    :return: Redirect to the edit mode.
    """
    db.commit()
    return redirect_to(edit_path(ctx, anchor))


@group_router.post("/overview/edit/area/move")
def overview_move_area(
    ctx: MemberAccess,
    db: DbSession,
    area: Annotated[str, Form(max_length=40)],
    direction: Annotated[Literal["up", "down"], Form()],
) -> RedirectResponse:
    """Moves an area of the overview one step.

    :param ctx: Group context of a member.
    :param db: Database session of the request.
    :param area: Key of the area.
    :param direction: ``up`` or ``down``.
    :return: Redirect to the edit mode.
    :raises HTTPException: 404 for an unknown area.
    """
    try:
        move_area(db, ctx, overview_key(area), direction)
    except UnknownOverviewKey:
        raise not_found() from None
    return after_overview_edit(db, ctx, f"area-{area}")


@group_router.post("/overview/edit/tile/move")
def overview_move_tile(
    ctx: MemberAccess,
    db: DbSession,
    tile: Annotated[str, Form(max_length=40)],
    direction: Annotated[Literal["up", "down"], Form()],
) -> RedirectResponse:
    """Moves a tile one step inside its area.

    :param ctx: Group context of a member.
    :param db: Database session of the request.
    :param tile: Key of the tile.
    :param direction: ``up`` or ``down``.
    :return: Redirect to the edit mode.
    :raises HTTPException: 404 for an unknown tile.
    """
    try:
        move_tile(db, ctx, overview_key(tile), direction)
    except UnknownOverviewKey:
        raise not_found() from None
    return after_overview_edit(db, ctx, f"tile-{tile}")


@group_router.post("/overview/edit/tile/visibility")
def overview_tile_visibility(
    ctx: MemberAccess,
    db: DbSession,
    tile: Annotated[str, Form(max_length=40)],
    hidden: Annotated[bool, Form()] = False,
) -> RedirectResponse:
    """Hides a tile or shows it again.

    :param ctx: Group context of a member.
    :param db: Database session of the request.
    :param tile: Key of the tile.
    :param hidden: ``true`` to hide the tile, anything else shows it.
    :return: Redirect to the edit mode.
    :raises HTTPException: 404 for an unknown tile.
    """
    try:
        set_tile_hidden(db, ctx, overview_key(tile), hidden)
    except UnknownOverviewKey:
        raise not_found() from None
    return after_overview_edit(db, ctx, f"tile-{tile}")


@group_router.post("/overview/edit/reset")
def overview_reset(ctx: MemberAccess, db: DbSession) -> RedirectResponse:
    """Restores the default layout: registry order, nothing hidden.

    :param ctx: Group context of a member.
    :param db: Database session of the request.
    :return: Redirect to the edit mode.
    """
    try:
        reset_layout(db, ctx)
    except OverviewNotCustomizable:
        raise not_found() from None
    return after_overview_edit(db, ctx, "overview-reset")


def group_asset_key(group: Group, name: str) -> str:
    """Builds the storage key of a logo or font of a group.

    :param group: The group.
    :param name: Stored file name.
    :return: Key ``<group_id>/<name>``.
    """
    return f"{group.id}/{name}"


def logo_response(request: Request, group: Group) -> Response:
    """Sends the logo of a group with headers that keep SVG scripts from running.

    :param request: Current request.
    :param group: Group whose logo is sent.
    :return: The logo file.
    :raises HTTPException: 404 when the group has no logo or the file is missing.
    """
    if group.logo_path is None:
        raise not_found()
    try:
        return file_store(request.app.state.settings).response(
            request,
            group_asset_key(group, group.logo_path),
            logo_media_type(group.logo_path),
            LOGO_HEADERS,
        )
    except FileNotFoundError as error:
        raise not_found() from error


def heading_font_response(request: Request, group: Group, headers: dict[str, str]) -> Response:
    """Sends the heading font of a group, with an ETag so the browser can revalidate.

    :param request: Current request.
    :param group: Group whose heading font is sent.
    :param headers: Cache headers of the caller, the share link forbids any caching.
    :return: The font file, or 304 when the browser already has this one.
    :raises HTTPException: 404 when the group has no heading font or the file is missing.
    """
    if group.print_heading_font_path is None:
        raise not_found()
    name = group.print_heading_font_path
    store = file_store(request.app.state.settings)
    key = group_asset_key(group, name)
    if store.size(key) is None:
        raise not_found()
    # The file name is random and a new upload gets a new one, so it identifies the content
    try:
        return file_with_etag(
            request, store, key, HEADING_FONT_MEDIA_TYPE, name.rsplit(".", 1)[0], headers
        )
    except FileNotFoundError as error:
        raise not_found() from error


def avatar_response(request: Request, user: User) -> Response:
    """Sends the profile picture of a user.

    :param request: Current request.
    :param user: User whose picture is sent.
    :return: The picture, or 304 when the browser has it already.
    :raises HTTPException: 404 when the user has no picture.
    """
    settings = request.app.state.settings
    key = stored_picture_key(settings, user)
    if key is None or user.picture_sha256 is None or user.picture_type is None:
        raise not_found()
    try:
        return file_with_etag(
            request,
            file_store(settings),
            key,
            PICTURE_MEDIA_TYPES[user.picture_type],
            user.picture_sha256,
            PICTURE_HEADERS,
        )
    except FileNotFoundError as error:
        raise not_found() from error


@global_router.get("/me/avatar")
def own_avatar(request: Request, user: CurrentUser) -> Response:
    """Sends the own profile picture, for the user menu and the profile page.

    :param request: Current request.
    :param user: Logged-in user.
    :return: The picture.
    :raises HTTPException: 404 when the user has no picture.
    """
    return avatar_response(request, user)


def save_own_picture(request: Request, user: User, upload: UploadFile) -> None:
    """Checks an uploaded picture and stores it as the own picture of the user (#611).

    Web and API share this: the switch, the rate limit, the checks and the storage.

    :param request: Current request, its app holds the settings.
    :param user: The user who uploads, changed but not committed here.
    :param upload: The uploaded file.
    :raises HTTPException: 404 when ``PROFILE_PICTURE_UPLOAD`` is off, 429 over the upload limit.
    :raises RejectedUploadError: When the file is no usable picture.
    """
    settings = request.app.state.settings
    if not settings.profile_picture_upload:
        raise not_found()
    enforce(request, "upload", str(user.id))
    content = upload.file.read(MAX_PICTURE_BYTES + 1)
    prepared, picture_type = prepare_upload(content)
    store_picture(settings, user, prepared, picture_type, PICTURE_SOURCE_MANUAL)


def remove_own_picture(request: Request, user: User) -> None:
    """Deletes the own picture of the user; the next login fetches IdP or Gravatar again (#611).

    Only an own upload can be removed, a picture of the IdP or Gravatar would come back at the
    next login anyway. Works with ``PROFILE_PICTURE_UPLOAD`` off, too.

    :param request: Current request, its app holds the settings.
    :param user: The user, changed but not committed here.
    :raises HTTPException: 404 when the user has no own picture.
    """
    if user.picture_source != PICTURE_SOURCE_MANUAL:
        raise not_found()
    delete_picture(request.app.state.settings, user)


@global_router.post("/me/avatar")
def upload_own_avatar(
    request: Request,
    user: CurrentUser,
    db: DbSession,
    picture: Annotated[UploadFile, File()],
    next_path: Annotated[str, Form(alias="next")] = "/",
) -> RedirectResponse:
    """Stores a picture the member uploaded as the own profile picture (#611).

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in user.
    :param db: Database session of the request.
    :param picture: The uploaded image.
    :param next_path: Local path to return to, the profile page.
    :return: Redirect back, with the message or the reason for the refusal.
    :raises HTTPException: 404 when uploading is switched off.
    """
    try:
        save_own_picture(request, user, picture)
    except RejectedUploadError as error:
        flash(request, error.message, "danger")
    else:
        db.commit()
        flash(request, _("Profilbild gespeichert."))
    return redirect_to(safe_next_path(next_path))


@global_router.post("/me/avatar/delete")
def delete_own_avatar(
    request: Request,
    user: CurrentUser,
    db: DbSession,
    next_path: Annotated[str, Form(alias="next")] = "/",
) -> RedirectResponse:
    """Removes the own uploaded profile picture (#611).

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in user.
    :param db: Database session of the request.
    :param next_path: Local path to return to, the profile page.
    :return: Redirect back with a message.
    :raises HTTPException: 404 without an own picture.
    """
    remove_own_picture(request, user)
    db.commit()
    flash(request, _("Profilbild entfernt."))
    return redirect_to(safe_next_path(next_path))


# Messages after a choice in the onboarding (#534)
ONBOARDING_MESSAGES = {
    OnboardingState.OPEN: N_(
        "Alles klar. Dein Profil kannst du jederzeit unter „Mein Profil“ einrichten."
    ),
    OnboardingState.DONE: N_("Dein Profil ist eingerichtet."),
    OnboardingState.SKIPPED: N_(
        "Der Hinweis erscheint nicht mehr. Dein Profil findest du unter „Mein Profil“."
    ),
}


@global_router.post("/me/onboarding")
def set_onboarding(
    request: Request,
    user: CurrentUser,
    db: DbSession,
    state: Annotated[OnboardingState, Form()],
    next_path: Annotated[str, Form(alias="next")] = "/",
) -> Response:
    """Stores a choice in the onboarding: later, done or skipped (#534).

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in user.
    :param db: Database session of the request.
    :param state: ``open`` (later), ``done`` or ``skipped``.
    :param next_path: Local path to return to.
    :return: Redirect back to the page.
    :raises HTTPException: 400 for ``welcome``, which only the first login sets.
    """
    try:
        choose_state(user, state)
    except ValueError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST) from error
    db.commit()
    flash(request, _(ONBOARDING_MESSAGES[state]))
    return redirect_to(safe_next_path(next_path))


def get_member_of_group(membership_id: uuid.UUID, ctx: GroupAccess, db: DbSession) -> Membership:
    """Loads a membership of the path, restricted to the group of the path.

    Any member of the group may see it, a user id alone never reaches another group.

    :param membership_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The membership.
    :raises HTTPException: 404 when it belongs to another group.
    """
    member = db.scalar(
        select(Membership).where(
            Membership.id == membership_id, Membership.group_id == ctx.group.id
        )
    )
    if member is None:
        raise not_found()
    return member


MemberOfGroup = Annotated[Membership, Depends(get_member_of_group)]


def own_open_loans(db: DbSession, ctx: GroupContext) -> OpenLoansSummary:
    """Lists what the member asking still has of the group, before they leave (#424).

    The names of their own objects of a kind need its ``LoanKind.own_permission`` (scores
    ``noten.lesen``, inventory ``inventar.eigene``, so the group decides as for "Meine
    Ausrüstung"); without it the member sees only the number. Leaving stays possible either way.

    :param db: Database session of the request.
    :param ctx: Group context of a member.
    :return: Open loans by kind, empty for an app admin without membership.
    """
    if not ctx.is_member:
        return OpenLoansSummary(kinds=())
    return summarise_open_loans(
        open_loans_of_member(db, ctx.group, ctx.membership),
        lambda kind: kind.own_permission is None or ctx.can(kind.own_permission),
    )


@group_router.post("/leave")
def leave(request: Request, ctx: GroupAccessForLeaving, db: DbSession) -> Response:
    """Lets the user leave the group; the last owner cannot.

    Open loans do not stop it (#424): the message after leaving names what is still to give back.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context of the user.
    :param db: Database session of the request.
    :return: Redirect to the start page, or back to the profile with the reason.
    """
    if not ctx.is_member:
        # The app admin outside the group has nothing to leave
        raise not_found()
    # Leaving stays possible with open loans (#424); the profile listed them before the button
    still_open = own_open_loans(db, ctx)
    try:
        leave_group(db, ctx.group, ctx.membership)
    except RoleError as error:
        flash(request, error.message, "danger")
        return redirect_to(f"/g/{ctx.group.slug}/profile")
    db.commit()
    if still_open.total:
        flash(
            request,
            _("Du hast {name} verlassen. Gib bitte noch {phrase} zurück.").format(
                name=ctx.group.name, phrase=still_open.phrase
            ),
            "warning",
        )
    else:
        flash(request, _("Du hast {name} verlassen.").format(name=ctx.group.name))
    return redirect_to("/")


@group_router.get("/members/{membership_id}/avatar")
def member_avatar(request: Request, ctx: GroupAccess, member: MemberOfGroup) -> Response:
    """Sends the profile picture of a member of the same group.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param member: Membership from the path.
    :return: The picture.
    :raises HTTPException: 404 when the member has no picture.
    """
    return avatar_response(request, member.user)


@group_router.get("/logo")
def group_logo(request: Request, ctx: GroupAccess) -> Response:
    """Sends the logo of the group.

    :param request: Current request.
    :param ctx: Group context of the request.
    :return: The logo file.
    :raises HTTPException: 404 when there is no logo.
    """
    return logo_response(request, ctx.group)


@group_router.get("/heading-font")
def group_heading_font(request: Request, ctx: GroupAccess) -> Response:
    """Sends the heading font of the print design to every member, the print view needs it.

    :param request: Current request.
    :param ctx: Group context of the request.
    :return: The font as WOFF2.
    :raises HTTPException: 404 when the group has no heading font.
    """
    return heading_font_response(request, ctx.group, HEADING_FONT_HEADERS)


@group_router.get("/design.css")
def group_design(ctx: GroupAccess) -> Response:
    """Serves the print design of the group as CSS, since the CSP forbids inline styles.

    :param ctx: Group context of the request.
    :return: CSS response.
    """
    font_url = f"/g/{ctx.group.slug}/heading-font" if ctx.group.print_heading_font_path else None
    return Response(
        design_css(ctx.group, font_url),
        media_type="text/css",
        headers=HEADING_FONT_HEADERS,
    )


@group_router.get("/settings")
def legacy_settings(ctx: GroupAccess) -> Response:
    """Redirects the former address of the settings.

    :param ctx: Group context of the request.
    :return: Redirect to the settings of the group administration.
    """
    return moved_to(f"/g/{ctx.group.slug}/admin/settings")


@group_router.get("/members")
def legacy_members(ctx: GroupAccess) -> Response:
    """Redirects the former address of the member management.

    :param ctx: Group context of the request.
    :return: Redirect to the members of the group administration.
    """
    return moved_to(f"/g/{ctx.group.slug}/admin/members")


@group_router.get("/instruments")
def legacy_instruments(ctx: GroupAccess) -> Response:
    """Redirects the former address of the instrument list.

    :param ctx: Group context of the request.
    :return: Redirect to the instruments of the group administration.
    """
    return moved_to(f"/g/{ctx.group.slug}/admin/instruments")


def get_own_instrument(
    member_instrument_id: uuid.UUID, ctx: MemberAccess, db: DbSession
) -> MemberInstrument:
    """Loads an instrument entry of the path, restricted to the own membership.

    :param member_instrument_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The instrument entry.
    :raises HTTPException: 404 when it belongs to another member.
    """
    own_instrument = db.get(MemberInstrument, member_instrument_id)
    if own_instrument is None or own_instrument.membership_id != ctx.membership.id:
        raise not_found()
    return own_instrument


OwnInstrument = Annotated[MemberInstrument, Depends(get_own_instrument)]


@group_router.get("/profile", response_class=HTMLResponse)
def profile_page(request: Request, ctx: MemberAccess, db: DbSession) -> HTMLResponse:
    """Shows the own profile with the instruments played in the group.

    While the onboarding of a new member runs (#534) the page opens with its steps.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: Rendered profile page.
    """
    instruments = db.scalars(select(Instrument).order_by(Instrument.sort_order)).all()
    return templates.TemplateResponse(
        request,
        "groups/profile.html",
        {
            "ctx": ctx,
            "onboarding": onboarding_status(db, ctx.user),
            "instruments": instruments,
            "open_loans": own_open_loans(db, ctx),
            "picture_source": picture_source(request.app.state.settings, ctx.user),
            "picture_upload": request.app.state.settings.profile_picture_upload,
            **setup_context(request.app.state.settings),
            **mcp_setup_context(request.app.state.settings),
        },
    )


@group_router.post("/profile/start-group")
def set_start_group(
    request: Request,
    ctx: MemberAccess,
    db: DbSession,
    start: Annotated[bool, Form()] = False,
) -> Response:
    """Makes the group the start group of the user, or takes that back (#255).

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context of a member.
    :param db: Database session of the request.
    :param start: ``True`` opens this group at the start, ``False`` the list again.
    :return: Redirect to the profile page.
    """
    user = db.get(User, ctx.user.id)
    assert user is not None
    if start:
        user.default_group_id = ctx.group.id
        message = _("{name} öffnet sich jetzt beim Start.").format(name=ctx.group.name)
    else:
        if user.default_group_id == ctx.group.id:
            user.default_group_id = None
        message = _("Beim Start erscheint wieder die Übersicht deiner Gruppen.")
    db.commit()
    flash(request, message)
    return redirect_to(f"/g/{ctx.group.slug}/profile")


@group_router.post("/profile/instruments")
def add_own_instrument(
    request: Request,
    ctx: MemberAccess,
    db: DbSession,
    instrument_id: Annotated[uuid.UUID, Form()],
    tuning: Annotated[str | None, Form(max_length=MAX_TUNING_LENGTH)] = None,
    part: Annotated[str | None, Form(max_length=MAX_PART_LENGTH)] = None,
) -> Response:
    """Adds an instrument to the own profile, existing entries are kept.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param instrument_id: Instrument from the form.
    :param tuning: Tuning ("B"), empty for every tuning of the instrument.
    :param part: Part designation ("2", "Solo"), empty for all parts.
    :return: Redirect to the profile page.
    :raises HTTPException: 404 when the instrument does not exist.
    """
    instrument = db.get(Instrument, instrument_id)
    if instrument is None:
        raise not_found()

    is_part = not instrument.is_score
    db.add(
        MemberInstrument(
            membership_id=ctx.membership.id,
            instrument_id=instrument_id,
            tuning=clean_tuning(tuning) if is_part else None,
            part=clean_part(part) if is_part else None,
        )
    )
    try:
        db.commit()
    except IntegrityError:
        # The entry already exists, which is the state the user asked for
        db.rollback()
    else:
        flash(request, _("Instrument hinzugefügt."))
    # The instrument is the step of the onboarding (#534); with it the profile is set up. The
    # user of the context belongs to this session, so the change is committed with it
    if finish_if_complete(db, ctx.user):
        db.commit()
        flash(request, _("Dein Profil ist eingerichtet."))
    return redirect_to(f"/g/{ctx.group.slug}/profile")


@group_router.post("/profile/instruments/{member_instrument_id}/delete")
def remove_own_instrument(
    request: Request, ctx: MemberAccess, own: OwnInstrument, db: DbSession
) -> Response:
    """Removes an instrument from the own profile.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context of the request.
    :param own: Instrument entry from the path.
    :param db: Database session of the request.
    :return: Redirect to the profile page.
    """
    db.delete(own)
    db.commit()
    flash(request, _("Instrument entfernt."))
    return redirect_to(f"/g/{ctx.group.slug}/profile")
