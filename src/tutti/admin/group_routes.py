# SPDX-License-Identifier: AGPL-3.0-or-later
"""Group administration below ``/g/{slug}/admin`` for the editors of a group (U4).

Sections: settings with print design, logo and the switch for modules, members, the instrument
list as far as editors may change it, usage and statistics. Settings, members and usage depend on
``GroupAdminAccess``; the instruments on ``InstrumentsAccess`` (whoever writes in the score archive)
and the statistics on ``GroupStatsAccess`` (whoever writes in a module, #666); objects named in the
path are loaded through dependencies that filter by the group. Removing a member who still has
objects of the group asks first and lists them (#424).
"""

import logging
import uuid
from collections.abc import Mapping
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from tutti.access import GroupAdminAccess, GroupContext, RequirePermission, context_again
from tutti.admin import instruments
from tutti.db import DbSession
from tutti.display_text import shown
from tutti.filestore import file_store
from tutti.flash import flash
from tutti.forms import errors_at
from tutti.groups.account_export import csv_bytes
from tutti.groups.account_lock import GroupMovedError
from tutti.groups.accounts import accounts_visible
from tutti.groups.design import (
    PRINT_FONTS,
    logo_info,
)
from tutti.groups.membership import (
    MAX_EMAIL,
    MemberAddError,
    RemovalForbiddenError,
    check_removal,
    find_newcomer,
    membership_of_group,
    take_in,
    users_without_membership,
)
from tutti.groups.membership import (
    remove_member as remove_member_from_group,
)
from tutti.groups.module_order import ModuleOrderError, reset_module_order, save_module_order
from tutti.groups.role_admin import (
    Actor,
    RoleError,
    list_roles,
    lock_leaving,
    role_in_group,
)
from tutti.groups.routes import not_found, redirect_to
from tutti.groups.service import SLUG_UNAVAILABLE, SlugError, rename_group_slug
from tutti.groups.settings import (
    GroupSettingsError,
    dropped_modules,
    remove_heading_font,
    remove_logo,
    replace_heading_font,
    replace_logo,
    save_group_settings,
    save_modules,
)
from tutti.i18n import _
from tutti.input_limits import InputLimitError
from tutti.loans.service import OpenLoansSummary, open_loan_counts
from tutti.loans.service import removal_summary as loans_removal_summary
from tutti.models import (
    GroupRole,
    InstrumentSection,
    MemberInstrument,
    Membership,
    User,
)
from tutti.modules import (
    MODULES,
    GroupStatsAccess,
    InstrumentsAccess,
    ModuleNeededError,
    member_admission,
    members_managed_by,
    ordered_modules,
    stats_module_keys,
)
from tutti.modules.leading import ModuleTakenError, led_elsewhere
from tutti.permissions import GROUP_ADMIN, ROLES_ADMIN
from tutti.print_design import ensure_print_logo, is_svg_logo
from tutti.quotas.usage import QuotaExceededError, usage_of
from tutti.stats.labels import label_for
from tutti.stats.overview import stats_charts
from tutti.stats.page import build_stats_page
from tutti.stats.read import export_rows, group_stats, metric_visible, restrict_stats
from tutti.storage import RejectedUploadError
from tutti.templating import templates

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/g/{slug}/admin")

# Longest search text of the member list, longer input is cut
MAX_SEARCH = 100
# The previews show the saved design, so the browser asks again each time, after an upload too
PREVIEW_HEADERS = {"Cache-Control": "no-cache"}


def admin_path(ctx: GroupContext, section: str) -> str:
    """Builds the path of a section of the group administration.

    :param ctx: Group context of the request.
    :param section: Section path starting with a slash, for example ``/members``.
    :return: Path below ``/g/{slug}/admin``.
    """
    return f"/g/{ctx.group.slug}/admin{section}"


@router.get("")
def admin_entry(ctx: GroupAdminAccess) -> Response:
    """Sends the editor to the entry section, the settings.

    :param ctx: Group context, editor role.
    :return: Redirect to the settings.
    """
    return redirect_to(admin_path(ctx, "/settings"))


def render_settings(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    errors: dict[str, str] | None = None,
    slug_errors: dict[str, str] | None = None,
    typed: Mapping[str, str] | None = None,
) -> HTMLResponse:
    """Renders the settings page, with status 400 when an error is shown.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param errors: Messages by field (``errors_at``).
    :param slug_errors: The same for the form that renames the slug (its modal opens again).
    :param typed: What a refused form had in its fields by name; it stays there.
    :return: Rendered settings page.
    """
    # An SVG logo that cannot be turned into a print PNG stays off the PDFs (#681)
    store = file_store(request.app.state.settings)
    logo_unprintable = is_svg_logo(ctx.group) and not ensure_print_logo(store, ctx.group)
    return templates.TemplateResponse(
        request,
        "admin/settings.html",
        {
            "ctx": ctx,
            "errors": errors,
            "slug_errors": slug_errors,
            "typed": typed or {},
            "PRINT_FONTS": PRINT_FONTS,
            "MODULES": MODULES,
            "led_elsewhere": led_elsewhere(db, ctx.group),
            "ordered_modules": ordered_modules(ctx.group),
            "logo_unprintable": logo_unprintable,
            "logo_info": logo_info(store, ctx.group),
        },
        status_code=status.HTTP_400_BAD_REQUEST if errors or slug_errors else status.HTTP_200_OK,
    )


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, ctx: GroupAdminAccess, db: DbSession) -> HTMLResponse:
    """Shows name, short name and print design of the group.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param db: Database session of the request.
    :return: Rendered settings page.
    """
    return render_settings(request, ctx, db)


@router.get("/settings/preview", response_class=HTMLResponse)
def print_head_preview(request: Request, ctx: GroupAdminAccess) -> HTMLResponse:
    """Shows the head of a printout with the saved print design, for the frame on the settings page.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :return: Page that always stays light, like the printout.
    """
    return templates.TemplateResponse(
        request,
        "admin/print_preview.html",
        {
            "ctx": ctx,
            "group": ctx.group,
            "design_url": f"/g/{ctx.group.slug}/design.css",
            "logo_url": f"/g/{ctx.group.slug}/logo",
        },
        headers=PREVIEW_HEADERS,
    )


@router.get("/settings/font-sample", response_class=HTMLResponse)
def heading_font_sample(request: Request, ctx: GroupAdminAccess) -> HTMLResponse:
    """Shows the heading font in use on a few lines, for the frame on the settings page.

    The font may only appear in the print view, so the sample is a page of its own that the
    settings page embeds, like the preview of the print head.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :return: Page that always stays light, like the printout.
    """
    return templates.TemplateResponse(
        request,
        "admin/font_sample.html",
        {
            "ctx": ctx,
            "group": ctx.group,
            "design_url": f"/g/{ctx.group.slug}/design.css",
            "logo_url": f"/g/{ctx.group.slug}/logo",
        },
        headers=PREVIEW_HEADERS,
    )


@router.post("/settings", response_model=None)
def update_settings(
    request: Request,
    ctx: GroupAdminAccess,
    db: DbSession,
    name: Annotated[str, Form(min_length=1)],
    print_primary_color: Annotated[str, Form()],
    print_accent_color: Annotated[str, Form()],
    print_font: Annotated[str, Form()],
) -> Response:
    """Saves name and print design of the group.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param db: Database session of the request.
    :param name: Display name.
    :param print_primary_color: Primary color as ``#rrggbb``.
    :param print_accent_color: Accent color as ``#rrggbb``.
    :param print_font: Key of ``PRINT_FONTS``.
    :return: Redirect to the settings page, or the page with an error.
    """
    try:
        save_group_settings(ctx.group, name, print_primary_color, print_accent_color, print_font)
    except (GroupSettingsError, InputLimitError) as error:
        typed = {
            "name": name,
            "print_primary_color": print_primary_color,
            "print_accent_color": print_accent_color,
            "print_font": print_font,
        }
        return render_settings(request, ctx, db, errors_at(error), typed=typed)
    db.commit()
    flash(request, _("Einstellungen gespeichert."))
    return redirect_to(admin_path(ctx, "/settings"))


@router.post("/settings/slug", response_model=None)
def update_slug(
    request: Request,
    ctx: GroupAdminAccess,
    db: DbSession,
    new_slug: Annotated[str, Form(alias="slug")],
    confirm: Annotated[str, Form()] = "",
) -> Response:
    """Changes the slug of the group; the old one keeps redirecting (#830).

    :param request: Current request.
    :param ctx: Group context, board (``gruppe.verwalten``).
    :param db: Database session of the request.
    :param new_slug: Form field ``slug``, the new slug as entered, normalised like at creation.
    :param confirm: Value ``1`` of the confirmation checkbox, required.
    :return: Redirect to the settings below the new slug, or the page with an error.
    """
    if confirm != "1":
        return render_settings(
            request, ctx, db, slug_errors={"confirm": _("Bitte die Änderung bestätigen.")}
        )
    try:
        current = rename_group_slug(db, ctx.group, new_slug)
    except (SlugError, InputLimitError) as error:
        db.rollback()
        return render_settings(request, ctx, db, slug_errors=errors_at(error))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return render_settings(request, ctx, db, slug_errors={"slug": _(SLUG_UNAVAILABLE)})
    flash(request, _("Kurzname geändert. Die alte Adresse leitet weiter."))
    return RedirectResponse(f"/g/{current}/admin/settings", status.HTTP_303_SEE_OTHER)


@router.post("/settings/modules")
def update_modules(
    request: Request,
    ctx: GroupAdminAccess,
    db: DbSession,
    modules: Annotated[list[str] | None, Form()] = None,
) -> Response:
    """Switches the modules of the group on or off.

    Only the visibility changes: the data of a module that is off stays and comes back when the
    module is switched on again. Unknown keys are ignored, nothing ticked is a valid choice.
    Modules the quota profile of the account does not include cannot be switched on; one that is on
    and still needed by a partner group stays on, and a message says so (#1110).

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context, editor role.
    :param db: Database session of the request.
    :param modules: Keys of the ticked modules.
    :return: Redirect to the settings page, or the page with a message when another group of the
        account leads one of the modules (#691), a module is still needed (#1110) or the group has
        just moved to another account.
    """
    try:
        save_modules(request.app.state.settings, db, ctx.group, modules or [])
    except (ModuleTakenError, ModuleNeededError, GroupMovedError) as error:
        db.rollback()
        return render_settings(request, ctx, db, errors_at(error))
    db.commit()
    flash(request, _("Module gespeichert."))
    kept = dropped_modules(request.app.state.settings, db, ctx.group)
    if kept:
        flash(
            request,
            _(
                "Noch eingeschaltet, obwohl das Konto es nicht mehr enthält: {modules}. Eine "
                "Partnergruppe hat davon noch etwas ausgegeben. Hat sie alles zurückgenommen, "
                "schaltet das nächste Speichern es aus."
            ).format(modules=", ".join(shown(module.label) for module in kept)),
            "info",
        )
    return redirect_to(admin_path(ctx, "/settings"))


@router.post("/settings/modules/order/move")
def move_module(
    request: Request,
    ctx: GroupAdminAccess,
    db: DbSession,
    module: Annotated[str, Form()],
    direction: Annotated[str, Form()],
) -> Response:
    """Moves one enabled module a step up or down in the order of the group (#738).

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context, editor role.
    :param db: Database session of the request.
    :param module: Key of the module to move.
    :param direction: ``up`` or ``down``.
    :return: Redirect to the settings page; an unknown module or direction changes nothing.
    """
    keys = [spec.key for spec in ordered_modules(ctx.group)]
    step = {"up": -1, "down": 1}.get(direction)
    if module not in keys or step is None:
        flash(request, _("Bitte die Eingaben prüfen."))
        return redirect_to(admin_path(ctx, "/settings"))
    index = keys.index(module)
    target = index + step
    if 0 <= target < len(keys):
        # Swap the two keys inside the full stored order, so switched-off modules keep their
        # place (like the API PUT, which stores the list as sent)
        full = list(ctx.group.module_order or [])
        full += [key for key in keys if key not in full]
        first, second = full.index(keys[index]), full.index(keys[target])
        full[first], full[second] = full[second], full[first]
        try:
            save_module_order(ctx.group, full)
        except ModuleOrderError as error:
            flash(request, str(error))
            return redirect_to(admin_path(ctx, "/settings"))
        db.commit()
        flash(request, _("Reihenfolge gespeichert."))
    return redirect_to(admin_path(ctx, "/settings"))


@router.post("/settings/modules/order/reset")
def reset_modules_order(request: Request, ctx: GroupAdminAccess, db: DbSession) -> Response:
    """Returns the modules of the group to the default order (#738).

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context, editor role.
    :param db: Database session of the request.
    :return: Redirect to the settings page.
    """
    reset_module_order(ctx.group)
    db.commit()
    flash(request, _("Standardreihenfolge wiederhergestellt."))
    return redirect_to(admin_path(ctx, "/settings"))


@router.post("/settings/logo", response_model=None)
def upload_logo(
    request: Request,
    ctx: GroupAdminAccess,
    db: DbSession,
    logo: Annotated[UploadFile, File()],
) -> Response:
    """Replaces the logo of the group and deletes the previous file.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param db: Database session of the request.
    :param logo: Uploaded image.
    :return: Redirect to the settings, or the settings page with an error.
    """
    try:
        replace_logo(db, request.app.state.settings, ctx.group, ctx.user, logo.file, logo.filename)
    except (QuotaExceededError, RejectedUploadError) as error:
        db.rollback()
        return render_settings(request, ctx, db, {"logo": error.message})
    db.commit()
    flash(request, _("Logo gespeichert."))
    return redirect_to(admin_path(ctx, "/settings"))


@router.post("/settings/logo/delete")
def delete_logo(request: Request, ctx: GroupAdminAccess, db: DbSession) -> Response:
    """Removes the logo of the group.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param db: Database session of the request.
    :return: Redirect to the settings page.
    """
    remove_logo(db, request.app.state.settings, ctx.group)
    db.commit()
    flash(request, _("Logo entfernt."))
    return redirect_to(admin_path(ctx, "/settings"))


@router.post("/settings/heading-font", response_model=None)
def upload_heading_font(
    request: Request,
    ctx: GroupAdminAccess,
    db: DbSession,
    heading_font: Annotated[UploadFile, File()],
) -> Response:
    """Replaces the heading font of the print design and deletes the previous file.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param db: Database session of the request.
    :param heading_font: Uploaded font, TTF, OTF, WOFF or WOFF2.
    :return: Redirect to the settings, or the settings page with an error.
    """
    try:
        replace_heading_font(
            db, request.app.state.settings, ctx.group, heading_font.file, heading_font.filename
        )
    except (QuotaExceededError, RejectedUploadError) as error:
        db.rollback()
        return render_settings(request, ctx, db, {"heading_font": error.message})
    db.commit()
    flash(request, _("Schmuckschrift gespeichert."))
    return redirect_to(admin_path(ctx, "/settings"))


@router.post("/settings/heading-font/delete")
def delete_heading_font(request: Request, ctx: GroupAdminAccess, db: DbSession) -> Response:
    """Removes the heading font, the headings of the printout use the print font again.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param db: Database session of the request.
    :return: Redirect to the settings page.
    """
    remove_heading_font(db, request.app.state.settings, ctx.group)
    db.commit()
    flash(request, _("Schmuckschrift entfernt."))
    return redirect_to(admin_path(ctx, "/settings"))


def get_group_member(membership_id: uuid.UUID, ctx: GroupAdminAccess, db: DbSession) -> Membership:
    """Loads the membership of the path, restricted to the group.

    :param membership_id: Id from the path.
    :param ctx: Group context, editor role.
    :param db: Database session of the request.
    :return: The membership.
    :raises HTTPException: 404 when it belongs to another group.
    """
    member = membership_of_group(db, ctx.group.id, membership_id)
    if member is None:
        raise not_found()
    return member


GroupMember = Annotated[Membership, Depends(get_group_member)]


@router.get("/usage", response_class=HTMLResponse)
def usage_page(request: Request, ctx: GroupAdminAccess, db: DbSession) -> HTMLResponse:
    """Shows the usage of the account of the group: storage, members, groups and import pages.

    :param request: Current request.
    :param ctx: Group context, group admin.
    :param db: Database session of the request.
    :return: Rendered page.
    """
    return templates.TemplateResponse(
        request,
        "admin/usage.html",
        {
            "ctx": ctx,
            "lines": usage_of(db, request.app.state.settings, ctx.group.account_id),
            "quotas_enabled": request.app.state.settings.quotas_enabled,
        },
    )


@router.get("/stats", response_class=HTMLResponse)
def stats_page(request: Request, ctx: GroupStatsAccess, db: DbSession) -> HTMLResponse:
    """Shows the statistics of the group: stock, use, downloads and imports.

    :param request: Current request.
    :param ctx: Group context of a member who may write in a module or runs the group (#666).
    :param db: Database session of the request.
    :return: Rendered page; the figures come from the daily table, the charts of spending and
        due dates live from the modules (``stats_charts``). Both show only the modules the
        member writes in, everything for who runs the group.
    """
    stats = restrict_stats(group_stats(db, ctx.group, charts=True), stats_module_keys(ctx))
    page = build_stats_page(ordered_modules(ctx.group), stats, stats_charts(db, ctx))
    return templates.TemplateResponse(
        request,
        "admin/stats.html",
        {"ctx": ctx, "stats": stats, "page": page},
    )


@router.get("/stats.csv")
def stats_csv(ctx: GroupStatsAccess, db: DbSession) -> Response:
    """Exports the stored figures of the group as CSV (UTF-8 with BOM, semicolon).

    :param ctx: Group context of a member who may write in a module or runs the group (#666).
    :param db: Database session of the request.
    :return: The CSV file, with the figures of the modules the member writes in (all of them for
        who runs the group).
    """
    keys = stats_module_keys(ctx)
    rows = [
        [day.isoformat(), label_for(metric), value]
        for _group, day, metric, value in export_rows(db, [ctx.group.id])
        if metric_visible(metric, keys)
    ]
    return Response(
        csv_bytes(rows, ["Tag", "Kennzahl", "Wert"]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="statistik-{ctx.group.slug}.csv"'},
    )


@router.get("/members", response_class=HTMLResponse)
def members_page(
    request: Request,
    ctx: GroupAdminAccess,
    db: DbSession,
    q: str = "",
    role: str = "",
    email: str = "",
) -> HTMLResponse:
    """Shows the members of the group and the signed-in users the board can take in.

    Roles appear as badges only; owners change them on a page per member (#469), so the list stays
    short however many modules bring a role.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param db: Database session of the request.
    :param q: Part of the name or e-mail address to search for, empty for all.
    :param role: Id of a role of the group to filter by; unknown values are ignored.
    :param email: Exact address of somebody to take in, empty for the usual list (#1125).
    :return: Rendered member page.
    """
    roles = list_roles(db, ctx.group)
    chosen_role = next((entry for entry in roles if str(entry.id) == role), None)
    query = (
        select(Membership)
        .join(User)
        .where(Membership.group_id == ctx.group.id)
        .options(
            selectinload(Membership.user),
            selectinload(Membership.roles),
            selectinload(Membership.instruments).selectinload(MemberInstrument.instrument),
        )
        .order_by(User.display_name.collate("german"))
    )
    search = q.strip()[:MAX_SEARCH]
    if search:
        query = query.where(
            or_(
                User.display_name.icontains(search, autoescape=True),
                User.email.icontains(search, autoescape=True),
            )
        )
    if chosen_role is not None:
        query = query.where(Membership.roles.any(GroupRole.id == chosen_role.id))
    members = db.scalars(query).all()
    total = db.scalar(
        select(func.count()).select_from(Membership).where(Membership.group_id == ctx.group.id)
    )
    address = email.strip()[:MAX_EMAIL]
    newcomers = users_without_membership(db, ctx.group, email=address, sees_all=ctx.user.is_admin)
    return templates.TemplateResponse(
        request,
        "admin/members.html",
        {
            "ctx": ctx,
            "members": members,
            "total": total,
            "roles": roles,
            "q": search,
            "chosen_role": chosen_role,
            # Where a module keeps the memberships (#713) its dialog takes newcomers in (#1375)
            "managed": members_managed_by(ctx.group) is not None,
            "admission": member_admission(db, ctx, newcomers),
            "newcomers": newcomers,
            "email": address,
            # Nobody knows which club a waiting user belongs to: the board names their address
            "ask_email": accounts_visible(db) and not ctx.user.is_admin,
            # Only numbers: the list is for every group admin, the objects need the loan right
            "open_loans": open_loan_counts(db, ctx.group),
        },
    )


@router.post("/members")
def take_in_member(
    request: Request,
    ctx: GroupAdminAccess,
    db: DbSession,
    user_id: Annotated[uuid.UUID, Form()],
    role: Annotated[list[uuid.UUID] | None, Form()] = None,
    email: Annotated[str, Form()] = "",
) -> Response:
    """Takes a signed-in user into the group.

    The new member starts as "Mitglied". Owners (``gruppe.rollen``) may name other roles (the API
    and older forms do), and are led to the role page of the new member afterwards (#469); for
    everybody else the roles named are ignored, like any role change is the business of owners.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context of an admin.
    :param db: Database session of the request.
    :param user_id: User to take in.
    :param role: Ids of the roles the member gets, honoured only for owners.
    :param email: Address the page found the user by (#1125).
    :return: Redirect to the role page of the new member for owners, else to the member page.
    :raises HTTPException: 404 for an unknown user, also one the page does not offer, or a role of
        another group.
    """
    user = find_newcomer(db, ctx.group, user_id, email=email, sees_all=ctx.user.is_admin)
    if user is None:
        raise not_found()
    chosen = [role_in_group(db, ctx.group, role_id) for role_id in dict.fromkeys(role or [])]
    if None in chosen:
        raise not_found()
    owner = ctx.can(ROLES_ADMIN)
    try:
        membership = take_in(
            db,
            ctx.group,
            user,
            [entry for entry in chosen if entry is not None],
            may_choose_roles=owner,
            actor=Actor.of(ctx.user),
            settings=request.app.state.settings,
        )
    except (MemberAddError, QuotaExceededError) as error:
        db.rollback()
        flash(request, error.message, "danger")
        return redirect_to(admin_path(ctx, "/members"))
    db.commit()
    if owner:
        flash(
            request,
            _("{name} aufgenommen. Wähle jetzt die Rollen.").format(name=user.display_name),
        )
        return redirect_to(admin_path(ctx, f"/members/{membership.id}/roles"))
    flash(request, _("{name} aufgenommen.").format(name=user.display_name))
    return redirect_to(admin_path(ctx, "/members"))


def check_removable(
    request: Request, db: DbSession, ctx: GroupContext, member: Membership
) -> GroupContext:
    """Checks that the admin asking may take this member out of the group, and holds the member.

    :param request: Current request.
    :param db: Database session of the request.
    :param ctx: Group context, group admin.
    :param member: Membership from the path.
    :return: The context as it is after the wait (#1241).
    :raises HTTPException: 403 when a group admin without the roles right removes an owner or the
        caller is no longer a group admin, 400 for the last owner.
    :raises tutti.db.RowGoneError: when the membership has ended meanwhile.
    """
    lock_leaving(db, ctx.group, member)
    ctx = RequirePermission(GROUP_ADMIN)(context_again(request, db, ctx))
    try:
        check_removal(db, ctx.group, member, may_remove_owner=ctx.can(ROLES_ADMIN))
    except RemovalForbiddenError as error:
        raise HTTPException(status.HTTP_403_FORBIDDEN) from error
    except RoleError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, error.message) from error
    return ctx


def removal_summary(db: DbSession, ctx: GroupContext, member: Membership) -> OpenLoansSummary:
    """Collects what the member still has of the group, as far as the admin may see it (#424).

    Removing needs only ``gruppe.verwalten``; the objects of a kind are shown only to those who
    may see who has them (``LoanKind.permission``), the others learn only the number.

    :param db: Database session of the request.
    :param ctx: Group context, group admin.
    :param member: Membership from the path.
    :return: Open loans by kind.
    """
    return loans_removal_summary(db, ctx, member)


def removal_page(
    request: Request, ctx: GroupContext, member: Membership, summary: OpenLoansSummary
) -> HTMLResponse:
    """Renders the question before removing a member, with what they still have.

    :param request: Current request.
    :param ctx: Group context, group admin.
    :param member: Membership to remove.
    :param summary: Its open loans.
    :return: Rendered confirmation page.
    """
    return templates.TemplateResponse(
        request,
        "admin/member_remove.html",
        {"ctx": ctx, "member": member, "summary": summary},
    )


@router.get("/members/{membership_id}/remove", response_class=HTMLResponse)
def confirm_removal(
    request: Request, ctx: GroupAdminAccess, member: GroupMember, db: DbSession
) -> HTMLResponse:
    """Asks before removing a member who still has objects of the group (#424).

    :param request: Current request.
    :param ctx: Group context, group admin.
    :param member: Membership from the path.
    :param db: Database session of the request.
    :return: Rendered confirmation page.
    :raises HTTPException: 403 when a group admin without the roles right removes an owner,
        400 for the last owner.
    """
    ctx = check_removable(request, db, ctx, member)
    return removal_page(request, ctx, member, removal_summary(db, ctx, member))


@router.post("/members/{membership_id}/remove")
def remove_member(
    request: Request,
    ctx: GroupAdminAccess,
    member: GroupMember,
    db: DbSession,
    confirm: Annotated[bool, Form()] = False,
) -> Response:
    """Removes a member from the group.

    A member who still has objects of the group is removed only with ``confirm``; without it the
    page asks first and lists them (#424). Their loans stay open with the name of the member.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context, editor role.
    :param member: Membership from the path.
    :param db: Database session of the request.
    :param confirm: Whether the admin confirmed the removal despite open loans.
    :return: Redirect to the member page, or the confirmation page.
    :raises HTTPException: 403 when a group admin without the roles right removes an owner,
        400 for the last owner.
    """
    ctx = check_removable(request, db, ctx, member)
    summary = removal_summary(db, ctx, member)
    if summary.total and not confirm:
        return removal_page(request, ctx, member, summary)
    name = member.user.display_name
    remove_member_from_group(db, ctx.group, member, Actor.of(ctx.user))
    db.commit()
    if summary.total:
        flash(
            request,
            _(
                "{name} entfernt. Noch offen: {what}. Die Ausleihen bleiben mit dem Namen"
                " stehen, bis sie zurückgenommen werden."
            ).format(name=name, what=summary.phrase),
            "warning",
        )
    else:
        flash(request, _("Mitglied entfernt."))
    return redirect_to(admin_path(ctx, "/members"))


@router.get("/instruments", response_class=HTMLResponse)
def instruments_page(request: Request, ctx: InstrumentsAccess, db: DbSession) -> HTMLResponse:
    """Shows the shared instrument list; whoever may maintain it adds instruments and synonyms.

    :param request: Current request.
    :param ctx: Group context of a member who writes in the score archive, or who runs the group
        while the archive is off (#666).
    :param db: Database session of the request.
    :return: Rendered instrument page.
    """
    return templates.TemplateResponse(
        request,
        "admin/instruments.html",
        {
            "ctx": ctx,
            "instruments": instruments.list_instruments(db),
            "base": admin_path(ctx, "/instruments"),
            "can_manage": False,
            "can_add": not accounts_visible(db),
            "account_id": ctx.group.account_id,
        },
    )


@router.post("/instruments/order")
def order_instruments(
    request: Request,
    ctx: InstrumentsAccess,
    db: DbSession,
    ids: Annotated[list[uuid.UUID] | None, Form()] = None,
) -> Response:
    """Saves the order of the instrument list, as the drag and drop of the page sends it.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context, see ``instruments_page``.
    :param db: Database session of the request.
    :param ids: Instrument ids in the new order; a missing field counts as empty.
    :return: Redirect to the instrument page.
    """
    instruments.refuse_shared_list(db)
    instruments.reorder_instruments(db, ids or [])
    flash(request, _("Reihenfolge gespeichert."))
    return redirect_to(admin_path(ctx, "/instruments"))


@router.post("/instruments/{instrument_id}/move")
def move_instrument(
    request: Request,
    ctx: InstrumentsAccess,
    instrument: instruments.InstrumentByPath,
    db: DbSession,
    direction: Annotated[str, Form()],
) -> Response:
    """Moves an instrument one place up or down (the way without JavaScript).

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context, see ``instruments_page``.
    :param instrument: Instrument from the path.
    :param db: Database session of the request.
    :param direction: ``up`` or ``down``.
    :return: Redirect to the instrument page.
    """
    instruments.refuse_shared_list(db)
    instruments.move_instrument(db, instrument, direction)
    flash(request, _("Reihenfolge gespeichert."))
    return redirect_to(admin_path(ctx, "/instruments") + f"#instrument-{instrument.id}")


@router.post("/instruments/{instrument_id}/edit")
def edit_instrument(
    request: Request,
    ctx: InstrumentsAccess,
    instrument: instruments.InstrumentByPath,
    db: DbSession,
    section: Annotated[InstrumentSection, Form()],
) -> Response:
    """Changes the register section of an instrument.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context, see ``instruments_page``.
    :param instrument: Instrument from the path.
    :param db: Database session of the request.
    :param section: New register section.
    :return: Redirect to the instrument page.
    """
    instruments.refuse_shared_list(db)
    instruments.update_instrument(db, instrument, section)
    flash(request, _("Instrument gespeichert."))
    return redirect_to(admin_path(ctx, "/instruments") + f"#instrument-{instrument.id}")


@router.post("/instruments")
def add_instrument(
    request: Request,
    ctx: InstrumentsAccess,
    db: DbSession,
    name: Annotated[str, Form(min_length=1)],
    section: Annotated[InstrumentSection, Form()] = InstrumentSection.SONSTIGES,
    after: Annotated[str, Form()] = "",
) -> Response:
    """Adds an instrument at a place of the list (#904).

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context, see ``instruments_page``.
    :param db: Database session of the request.
    :param name: Name of the instrument.
    :param section: Register section.
    :param after: Id of the instrument it follows, ``start`` or empty, see
        ``instruments.add_instrument``.
    :return: Redirect to the instrument page.
    :raises HTTPException: 403 when the installation has several accounts: the instrument list
        is shared by all of them, so only the app admin changes it then.
    """
    instruments.refuse_shared_list(db)
    instruments.add_instrument(db, name, section, after)
    flash(request, _("Instrument hinzugefügt."))
    return redirect_to(admin_path(ctx, "/instruments"))


@router.post("/instruments/{instrument_id}/synonyms/{synonym_id}/delete")
def delete_own_synonym(
    request: Request, ctx: InstrumentsAccess, synonym: instruments.SynonymByPath, db: DbSession
) -> Response:
    """Deletes a synonym of the account of the group; standard synonyms stay.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context, see ``instruments_page``.
    :param synonym: Synonym from the path.
    :param db: Database session of the request.
    :return: Redirect to the instrument page.
    :raises HTTPException: 404 for a standard synonym or one of another account.
    """
    if synonym.account_id != ctx.group.account_id:
        raise not_found()
    instrument_id = synonym.instrument_id
    instruments.delete_synonym(db, synonym)
    flash(request, _("Schreibweise entfernt."))
    return redirect_to(admin_path(ctx, "/instruments") + f"#instrument-{instrument_id}")


@router.post("/instruments/{instrument_id}/synonyms")
def add_synonym(
    request: Request,
    ctx: InstrumentsAccess,
    instrument: instruments.InstrumentByPath,
    db: DbSession,
    synonym: Annotated[str, Form(min_length=1)],
) -> Response:
    """Adds a synonym to an instrument.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context, see ``instruments_page``.
    :param instrument: Instrument from the path.
    :param db: Database session of the request.
    :param synonym: New spelling.
    :return: Redirect to the instrument page.
    """
    instruments.add_synonym(db, instrument, synonym, ctx.group.account_id)
    flash(request, _("Schreibweise hinzugefügt."))
    return redirect_to(admin_path(ctx, "/instruments") + f"#instrument-{instrument.id}")
