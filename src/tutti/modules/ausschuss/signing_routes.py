# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages for signing the minutes below ``/g/{slug}/committee`` (#756).

Two routers. The personal one (``ModuleSpec.load_personal_routers``: the registry checks the module
switch only, every route names its right) holds the page to sign (``GET`` and ``POST
/meetings/{id}/sign``) and the verification page (``GET /meetings/{id}/verify``). They are open to
whoever reads the module (``ausschuss.lesen``) and to the people the signature is asked of, also
with ``ausschuss.eigene`` alone: whoever has a line to sign (or holds the device for a person
without an account) reads exactly the snapshot to sign, without the confidential items when the
right is missing; anybody else gets 404 like a meeting of another group. The regular router holds
the reading of an earlier version (``GET /meetings/{id}/versions/{id}``, reading right) and saving
the settings of the group (``POST /signing-settings``, ``ausschuss.vorlagen``).

Signing is for oneself: the person named signs logged in with their own account, a person without
an account on the device of the keeper of the minutes. A form carries the checksum of the snapshot
the page showed; when the minutes changed since, the page answers 409 and shows the new version
with a hint instead of signing a text the person never saw. The drawing comes as path data and is
checked by ``signature_drawing.checked_drawing``.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel

from tutti.access import GroupAccess, GroupContext, RequireRight
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import CommitteeMeeting, MeetingStatus, SignatureKind, SignatureRole
from tutti.modules.ausschuss.access import (
    CONFIDENTIAL,
    OWN,
    READ,
    CommitteeTemplatesAccess,
    refuse_assistant,
)
from tutti.modules.ausschuss.common import CommitteeError
from tutti.modules.ausschuss.history_text import ATTENDANCE_STATUS_LABELS, ITEM_OUTCOME_LABELS
from tutti.modules.ausschuss.loading import meeting_in_group
from tutti.modules.ausschuss.meeting_routes import MeetingByPath, meeting_path
from tutti.modules.ausschuss.meetings import MEETING_STATUS_LABELS
from tutti.modules.ausschuss.setup_forms import committee_path, refuse
from tutti.modules.ausschuss.signing import (
    SignatureConflict,
    SignatureForbidden,
    SigningSettings,
    involved_user_ids,
    sign_minutes,
    store_signing_settings,
    versions_of,
)
from tutti.modules.ausschuss.signing_views import (
    short_checksum,
    signing_page,
    verify_page,
    version_document,
)
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])
settings_router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])

# Statuses in which the minutes have a snapshot to read and to sign
SIGNED_STATUSES = (MeetingStatus.SIGNING, MeetingStatus.FINAL)


class SignForm(BaseModel):
    """The own signature as a form: the line, the kind, the drawing and the checksum seen."""

    role: str = ""
    kind: str = "drawn"
    svg: str = ""
    snapshot_sha256: str = ""


class SigningSettingsForm(BaseModel):
    """What the group allows when signing; a checkbox that is not ticked is not sent."""

    sign_without_drawing: bool = False
    sign_on_device: bool = False


def can_open_signing(ctx: GroupContext) -> bool:
    """Tells whether the caller may reach the pages of signing at all.

    :param ctx: Group context of the request.
    :return: ``True`` with ``ausschuss.lesen`` or ``ausschuss.eigene``; whether the caller has a
        part in the meeting is decided per meeting (``get_signing_meeting``).
    """
    return ctx.can(READ) or ctx.can(OWN)


SigningAccess = Annotated[GroupContext, Depends(RequireRight(OWN, can_open_signing))]


def get_signing_meeting(
    meeting_id: uuid.UUID, ctx: SigningAccess, db: DbSession
) -> CommitteeMeeting:
    """Loads the meeting of the path for a reader or a person asked to sign.

    :param meeting_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The meeting, in ``signing`` or ``final``.
    :raises HTTPException: 404 for a meeting of another group, for minutes that are not closed,
        and for a caller who neither reads the module nor is asked to sign (or to hold the
        device) in this meeting.
    """
    try:
        meeting = meeting_in_group(db, ctx.group, meeting_id)
    except LookupError:
        raise not_found() from None
    if meeting.status not in SIGNED_STATUSES or meeting.snapshot is None:
        raise not_found()
    if ctx.can(READ):
        return meeting
    if ctx.can(OWN) and ctx.is_member and ctx.user.id in involved_user_ids(db, meeting):
        return meeting
    raise not_found()


SigningMeeting = Annotated[CommitteeMeeting, Depends(get_signing_meeting)]


def sign_path(ctx: GroupContext, meeting: CommitteeMeeting, tail: str = "") -> str:
    """Builds the path of the page to sign.

    :param ctx: Group context.
    :param meeting: The meeting.
    :param tail: Anchor to add.
    :return: ``/g/<slug>/committee/meetings/<id>/sign`` plus the tail.
    """
    return meeting_path(ctx, meeting, f"/sign{tail}")


def render_sign_page(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    meeting: CommitteeMeeting,
    *,
    notice: str | None = None,
    code: int = status.HTTP_200_OK,
) -> HTMLResponse:
    """Renders the page to sign.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param meeting: The meeting.
    :param notice: A hint above the page, e.g. why a signature was refused.
    :param code: Status of the answer; 409 for a refused signature.
    :return: The page.
    """
    return templates.TemplateResponse(
        request,
        "ausschuss/sign.html",
        {
            "ctx": ctx,
            "meeting": meeting,
            "page": signing_page(db, ctx, meeting),
            "notice": notice,
            "status_labels": MEETING_STATUS_LABELS,
            "attendance_labels": ATTENDANCE_STATUS_LABELS,
            "outcome_labels": ITEM_OUTCOME_LABELS,
            "base": meeting_path(ctx, meeting),
            "sign_url": sign_path(ctx, meeting),
            "can_read": ctx.can(READ),
            "can_confidential": ctx.can(CONFIDENTIAL),
        },
        status_code=code,
    )


@router.get("/meetings/{meeting_id}/sign", response_class=HTMLResponse)
def show_sign_page(
    request: Request, ctx: SigningAccess, db: DbSession, meeting: SigningMeeting
) -> HTMLResponse:
    """Shows the closed minutes to read and the lines to sign, with the buttons of the own ones.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.lesen`` or ``ausschuss.eigene``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The page; 404 for minutes that are not closed or a meeting the caller has no part in.
    """
    return render_sign_page(request, ctx, db, meeting)


@router.post("/meetings/{meeting_id}/sign", response_model=None)
def sign_route(
    request: Request,
    ctx: SigningAccess,
    db: DbSession,
    meeting: SigningMeeting,
    form: Annotated[SignForm, Form()],
) -> HTMLResponse | RedirectResponse:
    """Gives the own signature under the minutes; after the last one they become ``final``.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.lesen`` or ``ausschuss.eigene``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param form: Line, kind, the drawing and the checksum of the snapshot the page showed.
    :return: A redirect to the page with a toast; the page again with a hint and status 409 when
        the minutes changed since, the line is signed or the minutes wait for nothing; a redirect
        with a hint for a drawing that is no path.
    :raises HTTPException: 403 for the line of somebody else.
    """
    refuse_assistant(ctx, _("Das Unterschreiben von Protokollen"))
    target = sign_path(ctx, meeting, "#unterschriften")
    try:
        role = SignatureRole(form.role)
        kind = SignatureKind(form.kind)
    except ValueError:
        return refuse(
            request, CommitteeError(_("Bitte eine Zeile zum Unterschreiben wählen.")), target
        )
    try:
        sign_minutes(
            db,
            ctx.group,
            meeting,
            ctx.user,
            role=role,
            kind=kind,
            drawing=form.svg or None,
            snapshot_sha256=form.snapshot_sha256.strip().lower(),
        )
    except SignatureForbidden as error:
        db.rollback()
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(error)) from None
    except SignatureConflict as error:
        db.rollback()
        db.refresh(meeting)
        notice = (
            _(
                "Das Protokoll hat sich geändert, seit du die Seite geöffnet hast. Unten steht "
                "die aktuelle Fassung. Bitte lies sie und unterzeichne noch einmal."
            )
            if error.field == "snapshot_sha256"
            else str(error)
        )
        return render_sign_page(
            request, ctx, db, meeting, notice=notice, code=status.HTTP_409_CONFLICT
        )
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    db.refresh(meeting)
    if meeting.status == MeetingStatus.FINAL:
        flash(request, _("Das Protokoll ist abgeschlossen."))
    else:
        flash(request, _("Die Unterschrift ist gespeichert."))
    return redirect_to(target)


@router.get("/meetings/{meeting_id}/verify", response_class=HTMLResponse)
def show_verification(
    request: Request, ctx: SigningAccess, db: DbSession, meeting: SigningMeeting
) -> HTMLResponse:
    """Shows who signed when, how, the checksum and whether the stored text still fits it.

    The drawings are shown here and in the PDF only.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.lesen`` or ``ausschuss.eigene``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The page; 404 like the page to sign.
    """
    return templates.TemplateResponse(
        request,
        "ausschuss/verify.html",
        {
            "ctx": ctx,
            "meeting": meeting,
            "page": verify_page(db, ctx, meeting, can_read=ctx.can(READ)),
            "status_labels": MEETING_STATUS_LABELS,
            "base": meeting_path(ctx, meeting),
            "short_checksum": short_checksum,
            "can_read": ctx.can(READ),
        },
    )


@settings_router.get(
    "/meetings/{meeting_id}/versions/{meeting_version_id}", response_class=HTMLResponse
)
def show_version(
    request: Request,
    meeting_version_id: uuid.UUID,
    ctx: GroupAccess,
    db: DbSession,
    meeting: MeetingByPath,
) -> HTMLResponse:
    """Shows an earlier closed version of the minutes as they were then, read-only.

    :param request: Current request.
    :param meeting_version_id: Version from the path.
    :param ctx: Group context with the read permission of the module.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The page; confidential items are missing without ``ausschuss.vertraulich``.
    :raises HTTPException: 404 for a version of another meeting.
    """
    version = next(
        (each for each in versions_of(db, meeting) if each.id == meeting_version_id), None
    )
    if version is None:
        raise not_found()
    return templates.TemplateResponse(
        request,
        "ausschuss/version.html",
        {
            "ctx": ctx,
            "meeting": meeting,
            "version": version,
            "document": version_document(db, version, ctx.can(CONFIDENTIAL)),
            "attendance_labels": ATTENDANCE_STATUS_LABELS,
            "outcome_labels": ITEM_OUTCOME_LABELS,
            "base": meeting_path(ctx, meeting),
            "short_checksum": short_checksum,
        },
    )


@settings_router.post("/signing-settings", response_model=None)
def save_signing_settings(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    form: Annotated[SigningSettingsForm, Form()],
) -> RedirectResponse:
    """Saves what the group allows when signing the minutes.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param form: The two checkboxes.
    :return: Redirect to the page of the offices, with a toast.
    """
    store_signing_settings(
        db, ctx.group, SigningSettings(form.sign_without_drawing, form.sign_on_device)
    )
    db.commit()
    flash(request, _("Einstellungen gespeichert."))
    return redirect_to(f"{committee_path(ctx, '/offices')}#signing-heading")
