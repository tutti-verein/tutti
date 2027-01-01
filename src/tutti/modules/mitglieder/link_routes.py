# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages that connect the card index to logins (#713): the "Zugang" section and the claim flow.

Two routers. ``router`` lies below ``/g/{slug}/register/people`` and holds the write routes of the
section "Zugang" on the master sheet (create and revoke the access link, link and unlink a login),
all with ``mitglieder.bearbeiten``. The link is shown once, on the answer of the POST that creates
it, with a copy button and a QR code drawn inline; the database holds only its hash.

``claim_router`` lies outside of a group, like the printed short links, because the person who
opens ``/register/link/<token>`` belongs to no group yet. Without login the user is led to the
login and back; then a confirm page asks "Bist du <Name>, Mitglied Nr. <n>?" and only the POST
links the login (``access_links.claim_link``). A token that is unknown, expired, used or revoked
answers the normal 404 page, so a guess learns nothing; refusals of the claim name nobody.
"""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Form, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select

from tutti import clock
from tutti.access import READ_ONLY_MESSAGE
from tutti.auth.session import CurrentUser
from tutti.db import DbSession
from tutti.filestore import content_disposition, file_store
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.history.actor import set_actor
from tutti.i18n import _
from tutti.links.qr import qr_svg
from tutti.models import (
    Account,
    AccountState,
    Group,
    Membership,
    MembershipSource,
    RegisterAccessLink,
    RegisterPerson,
)
from tutti.modules.mitglieder import access_links, user_link
from tutti.modules.mitglieder import people as service
from tutti.modules.mitglieder.access import RegisterWriteAccess, register_groups
from tutti.modules.mitglieder.access_sheet_pdf import load_sheet, render_access_sheet
from tutti.modules.mitglieder.membership_sync import wanted_areas
from tutti.modules.mitglieder.people_routes import writable_person
from tutti.ratelimit import enforce
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/register/people", tags=["register"])
claim_router = APIRouter(prefix="/register/link", tags=["register"])

# Path of the claim page; the token is the last part
CLAIM_PATH = "/register/link"


def refuse_link(request: Request, error: user_link.UserLinkError, target: str) -> RedirectResponse:
    """Answers a refused link or unlink: a red toast, back to the sheet.

    :param request: Current request; the message is queued in its session.
    :param error: What the service refused; its text names nobody.
    :param target: Path of the sheet the form was sent from.
    :return: Redirect with 303.
    :raises HTTPException: 404 for an unknown login or a record of another club (no text).
    """
    if error.status == status.HTTP_404_NOT_FOUND:
        raise not_found() from error
    flash(request, error.message, "danger", field="user_id")
    return redirect_to(target)


@router.post("/{person_id}/access-link", response_class=HTMLResponse, response_model=None)
def create_access_link_route(
    request: Request, ctx: RegisterWriteAccess, db: DbSession, person_id: uuid.UUID
) -> Response:
    """Creates a personal access link and shows it once.

    The page is the answer of the POST itself: the token exists in the clear only here and cannot
    be read again, a reload asks the browser to send the form again (and would make a new link).

    :param request: Current request, its settings hold the public address.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: Id from the path.
    :return: The page with the link, a copy button and the QR code; on a refusal a redirect back
        to the sheet with a red toast.
    :raises HTTPException: 404 for a person of another club.
    """
    person = writable_person(ctx, db, person_id)
    target = f"/g/{ctx.group.slug}/register/people/{person.id}"
    try:
        link, token = access_links.create_link(db, ctx, person)
    except user_link.UserLinkError as error:
        db.rollback()
        return refuse_link(request, error, target)
    db.commit()
    url = request.app.state.settings.base_url.rstrip("/") + f"{CLAIM_PATH}/{token}"
    return templates.TemplateResponse(
        request,
        "mitglieder/access_link.html",
        {
            "ctx": ctx,
            "person": person,
            "name": service.display_name(person),
            "back": target,
            "url": url,
            "expires_at": link.expires_at,
            "qr": qr_svg(url).decode(),
            "token": token,
        },
        headers={"Cache-Control": "no-store"},
    )


@router.post("/{person_id}/access-link/sheet.pdf", response_model=None)
def access_link_sheet_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    token: Annotated[str, Form(max_length=200)],
) -> Response:
    """Sends the print sheet with the new access link and its QR code.

    The token is not stored, so the sheet can only be drawn from the page that showed it: the
    form of that page sends the token back and it must belong to the open link of this person.

    :param request: Current request, its settings hold the public address and the file store.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: Id from the path.
    :param token: The token of the link, from the hidden field of the page.
    :return: The PDF, never cached.
    :raises HTTPException: 404 for a person of another club or a token that is not an open link
        of this person.
    """
    person = writable_person(ctx, db, person_id)
    link = access_links.resolve_link(db, token)
    if link is None or link.person_id != person.id:
        raise not_found()
    settings = request.app.state.settings
    sheet = load_sheet(
        ctx.group,
        file_store(settings),
        service.display_name(person),
        person.member_number,
        settings.base_url.rstrip("/") + f"{CLAIM_PATH}/{token}",
        clock.to_local(link.expires_at).date(),
    )
    return Response(
        render_access_sheet(sheet),
        media_type="application/pdf",
        headers={
            "Content-Disposition": content_disposition("attachment", "zugang.pdf"),
            "Cache-Control": "no-store",
        },
    )


@router.post("/{person_id}/access-link/revoke", response_model=None)
def revoke_access_link_route(
    request: Request, ctx: RegisterWriteAccess, db: DbSession, person_id: uuid.UUID
) -> RedirectResponse:
    """Revokes the open access link of a person.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: Id from the path.
    :return: Redirect to the sheet, with a toast.
    :raises HTTPException: 404 for a person of another club.
    """
    person = writable_person(ctx, db, person_id)
    target = f"/g/{ctx.group.slug}/register/people/{person.id}#zugang"
    try:
        revoked = access_links.revoke_link(db, ctx, person)
    except user_link.UserLinkError as error:
        db.rollback()
        return refuse_link(request, error, target)
    db.commit()
    flash(request, _("Zugangslink widerrufen.") if revoked else _("Es gab keinen offenen Link."))
    return redirect_to(target)


@router.post("/{person_id}/user", response_model=None)
def link_user_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    user_id: Annotated[uuid.UUID, Form()],
) -> RedirectResponse:
    """Links the person to the login the keeper picked; never automatic.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: Id from the path.
    :param user_id: The login from the list of candidates.
    :return: Redirect to the sheet, with a toast.
    :raises HTTPException: 404 for a person of another club or an unknown login.
    """
    person = writable_person(ctx, db, person_id)
    target = f"/g/{ctx.group.slug}/register/people/{person.id}"
    try:
        user_link.link_user(db, ctx, person, user_id, request.app.state.settings)
    except user_link.UserLinkError as error:
        db.rollback()
        return refuse_link(request, error, f"{target}#zugang")
    db.commit()
    flash(request, _("Benutzer verbunden."))
    return redirect_to(f"{target}#zugang")


@router.post("/{person_id}/user/unlink", response_model=None)
def unlink_user_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    wrong_link: Annotated[bool, Form()] = False,
) -> RedirectResponse:
    """Cuts the link of the person to their login; memberships made by hand stay.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: Id from the path.
    :param wrong_link: The login never was this person (``user_link.detach_user``).
    :return: Redirect to the sheet, with a toast.
    :raises HTTPException: 404 for a person of another club.
    """
    person = writable_person(ctx, db, person_id)
    target = f"/g/{ctx.group.slug}/register/people/{person.id}#zugang"
    try:
        user_link.unlink_user(db, ctx, person, wrong_link=wrong_link)
    except user_link.UserLinkError as error:
        db.rollback()
        return refuse_link(request, error, target)
    db.commit()
    flash(request, _("Verbindung gelöst."))
    return redirect_to(target)


def open_claim(db: DbSession, token: str) -> tuple[RegisterAccessLink, RegisterPerson]:
    """Finds the open link of a token and its record, or answers the normal 404 page.

    :param db: Database session of the request.
    :param token: The token from the URL.
    :return: The link and the person it belongs to.
    :raises HTTPException: 404 for an unknown, expired, used or revoked token, a deleted record,
        a club that switched the module off everywhere and a club that is being deleted (all
        alike).
    """
    link = access_links.resolve_link(db, token)
    person = access_links.person_of(db, link) if link else None
    account = db.get(Account, link.account_id) if link else None
    if (
        link is None
        or person is None
        or account is None
        or account.state == AccountState.DELETION
        or not register_groups(db, link.account_id)
    ):
        raise not_found()
    return link, person


def _area_groups(
    db: DbSession, person: RegisterPerson, day: date, groups: list[Group]
) -> list[uuid.UUID]:
    """Finds the groups of the register whose area the person belongs to on a day.

    :param db: Database session of the request.
    :param person: The record of the link.
    :param day: The day the areas are read on.
    :param groups: Groups of the club with the module on.
    :return: Their ids, empty without a running area.
    """
    found = wanted_areas(db, [person.id], [group.id for group in groups], day)
    return sorted(found.get(person.id, set()))


def claim_context(db: DbSession, person: RegisterPerson, token: str) -> dict:
    """Builds what the confirm page shows.

    :param db: Database session of the request.
    :param person: The record of the link.
    :param token: The token, for the form action.
    :return: Template context: name, member number and the name of the club.
    """
    account = db.get(Account, person.account_id)
    # The app names a club by its groups, the account name ("Standard" in a fresh install) is only
    # the last fallback: first the group of the person's running area, else the first group with
    # the module (alphabetical)
    module_groups = register_groups(db, person.account_id)
    area_ids = _area_groups(db, person, clock.today(), module_groups)
    group_name = next((g.name for g in module_groups if g.id in area_ids), None) or next(
        (g.name for g in module_groups), None
    )
    return {
        "name": service.display_name(person),
        "member_number": person.member_number,
        "club": group_name or (account.name if account else ""),
        "action": f"{CLAIM_PATH}/{token}",
    }


@claim_router.get("/{token}", response_class=HTMLResponse)
def claim_page(request: Request, user: CurrentUser, db: DbSession, token: str) -> HTMLResponse:
    """Asks the signed-in user "Bist du <Name>, Mitglied Nr. <n>?".

    Without login the user goes to the login and comes back here (``CurrentUser``). Nothing is
    linked by this GET.

    :param request: Current request.
    :param user: The signed-in user.
    :param db: Database session of the request.
    :param token: The token from the URL.
    :return: The confirm page.
    :raises HTTPException: 404 for any token that does not work, 429 when tried too fast.
    """
    enforce(request, "links", str(user.id))
    _link, person = open_claim(db, token)
    return templates.TemplateResponse(
        request,
        "mitglieder/claim.html",
        claim_context(db, person, token),
        headers={"Cache-Control": "no-store", "Referrer-Policy": "same-origin"},
    )


@claim_router.post("/{token}", response_model=None)
def claim_route(request: Request, user: CurrentUser, db: DbSession, token: str) -> Response:
    """Links the signed-in user to the record of the link and joins their groups.

    :param request: Current request.
    :param user: The signed-in user who confirmed.
    :param db: Database session of the request.
    :param token: The token from the URL.
    :return: Redirect to the group of the first membership the card index made, else to the start
        page, with a toast. A refusal (the login or the record is linked already) shows its text,
        which names nobody, on the confirm page; the link stays valid.
    :raises HTTPException: 404 for any token that does not work, 429 when tried too fast.
    """
    enforce(request, "links", str(user.id))
    # No group context sets it here; the history of the record names who used the link (#1458)
    set_actor(db, user)
    link, person = open_claim(db, token)
    try:
        # A read-only club takes nobody in; the text names nobody
        if db.get(Account, link.account_id).state == AccountState.READ_ONLY:
            raise user_link.UserLinkError(str(READ_ONLY_MESSAGE), status.HTTP_403_FORBIDDEN)
        access_links.claim_link(db, link, user, settings=request.app.state.settings)
    except user_link.UserLinkError as error:
        db.rollback()
        if error.status == status.HTTP_404_NOT_FOUND:
            raise not_found() from error
        return templates.TemplateResponse(
            request,
            "mitglieder/claim.html",
            {**claim_context(db, person, token), "error": error.message, "refused": True},
            status_code=error.status,
            headers={"Cache-Control": "no-store", "Referrer-Policy": "same-origin"},
        )
    db.commit()
    group = db.scalar(
        select(Group)
        .join(Membership, Membership.group_id == Group.id)
        .where(
            Membership.user_id == user.id,
            Membership.source == MembershipSource.REGISTER,
            Group.account_id == link.account_id,
        )
        .order_by(Group.name)
        .limit(1)
    )
    flash(request, _("Du bist jetzt mit der Mitgliederverwaltung verbunden."))
    return redirect_to(f"/g/{group.slug}" if group else "/")
