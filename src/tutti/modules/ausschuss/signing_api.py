# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for signing the minutes below ``/api/v1/g/{slug}/committee`` (#756).

Two routers. The personal one (``ModuleSpec.load_personal_api_routers``: the registry checks the
module switch only, every route names its right) holds ``GET`` and ``POST
/meetings/{meeting_id}/signatures`` and ``GET /meetings/{meeting_id}/verify``: who has to sign, who
has, who was revoked, giving the own signature and the check of the stored checksums. They are open
to whoever reads the module (``ausschuss.lesen``) and to the people the signature is asked of (also
with ``ausschuss.eigene`` alone); anybody else gets 404, like a meeting of another group. It also
holds ``GET /meetings/{meeting_id}/minutes``, for readers at any time and for the people asked to
sign while the minutes are closed, with what the web page to sign shows (#1352). The
regular router holds the earlier versions of reopened minutes (``GET …/versions``, reading right)
and the settings of the group (``GET`` and ``PUT /signing-settings``, ``ausschuss.vorlagen`` to
write).

Signing is for oneself: 403 for the line of another person, always 403 for a call through the MCP
server (an assistant never signs, ``refuse_assistant``), 409 when the minutes do not wait for
signatures, the line is signed or the checksum sent is not the one of the snapshot stored, 422 for
a drawing that is no plain path. The drawing leaves the server in the PDF, on the verification
page and (for the move to another instance) in the group export; in the API only the caller's
own signature carries it (``is_own_signature``), and for a call through the MCP server every
``drawing`` is empty.
"""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import Field
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess, GroupContext, RequireApiRight
from tutti.api.errors import refusal
from tutti.api.models import RequestModel, ResponseModel
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import (
    CommitteeMeeting,
    CommitteeMeetingVersion,
    CommitteeSignature,
    MeetingKind,
    MeetingStatus,
    SignatureKind,
    SignatureRole,
)
from tutti.modules.ausschuss.access import (
    CONFIDENTIAL,
    OWN,
    READ,
    ApiCommitteeTemplatesAccess,
    refuse_assistant,
)
from tutti.modules.ausschuss.api import not_found, unprocessable
from tutti.modules.ausschuss.common import CommitteeError, person_label
from tutti.modules.ausschuss.loading import meeting_in_group
from tutti.modules.ausschuss.meetings_api import MeetingByPath, get_meeting
from tutti.modules.ausschuss.minutes import document_of_snapshot
from tutti.modules.ausschuss.minutes_api import (
    CommitteeMinutesOut,
    minutes_out,
    with_clock_times,
)
from tutti.modules.ausschuss.project_links import hide_projects, visible_provider
from tutti.modules.ausschuss.signature_checksum import shown_name
from tutti.modules.ausschuss.signature_drawing import MAX_DRAWING
from tutti.modules.ausschuss.signing import (
    SignatureConflict,
    SignatureForbidden,
    Signer,
    SigningSettings,
    Verification,
    involved_user_ids,
    may_sign_for,
    required_signers,
    revoked_signatures,
    role_label,
    sign_minutes,
    signatures_of_version,
    signing_settings,
    store_signing_settings,
    valid_signatures,
    verify,
    versions_of,
)
from tutti.modules.ausschuss.snapshot import snapshot_checksum
from tutti.modules.ausschuss.visibility import confidential_object_ids, leaves_items_out

personal_router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])
router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])

# Status the header of an earlier version carries in the minutes it is read as
SUPERSEDED = "superseded"


# --- Inputs and answers ---------------------------------------------------------------------


class CommitteeSignInput(RequestModel):
    """The own signature under the minutes."""

    role: SignatureRole = Field(description="The line to sign: `chair` or `minutes`")
    kind: SignatureKind = Field(
        SignatureKind.DRAWN,
        description="`drawn` with `svg`, or `confirmed` without a drawing where the group "
        "allows it",
    )
    svg: str | None = Field(
        None,
        max_length=MAX_DRAWING,
        description="The drawing as SVG path data: the commands `M L C Q Z` with plain numbers, "
        "nothing else (no markup); required for `drawn`",
    )
    snapshot_sha256: str = Field(
        pattern=r"^[0-9a-f]{64}$",
        description="Checksum of the snapshot the person saw (`snapshot_sha256` of the minutes "
        "or of `GET …/signatures`)",
    )


class CommitteeSignatureOut(ResponseModel):
    """A signature under the minutes."""

    id: uuid.UUID
    role: SignatureRole = Field(description="`chair`, `minutes` or `other`")
    label: str = Field(description="German label of the line, e.g. `Versammlungsleitung`")
    person: str | None = Field(description="Display name of the person who signed")
    membership_id: uuid.UUID | None = Field(description="Member; empty for a free-text name")
    kind: SignatureKind = Field(description="`drawn` or `confirmed`")
    drawing: str | None = Field(
        description="SVG path data of a drawn signature, only for the caller's own signature "
        "(own account, or the device they held); empty for a confirmation, for the signature "
        "of anybody else and always for a call through the MCP server"
    )
    snapshot_sha256: str = Field(description="Checksum of the snapshot that was signed")
    signed_at: datetime
    on_device_name: str | None = Field(
        description="Set when the person has no account and signed on the device of this member "
        "(`am Gerät von …`)"
    )
    revoked_at: datetime | None = Field(description="Set when the minutes were opened again")
    revoked_reason: str | None


class CommitteeRequiredSignatureOut(ResponseModel):
    """A line somebody has to sign."""

    role: SignatureRole = Field(description="`chair` or `minutes`")
    label: str
    person: str = Field(description="Display name of the person who has to sign")
    membership_id: uuid.UUID | None
    name: str | None = Field(description="Free-text name of a person without an account")
    signed: bool
    can_sign: bool = Field(
        description="Whether the caller may give this signature now: the person themselves, or "
        "the keeper of the minutes on their device for a person without an account where the "
        "group allows it; always `false` for the MCP server and once signed"
    )
    on_device: bool = Field(description="The person has no account: it is signed on a device")


class CommitteeSignaturesOut(ResponseModel):
    """The state of the signatures of a meeting."""

    status: MeetingStatus
    snapshot_sha256: str | None = Field(
        description="Checksum of the snapshot stored now; empty before the minutes are closed"
    )
    complete: bool = Field(description="Every required signature is there")
    required: list[CommitteeRequiredSignatureOut]
    signatures: list[CommitteeSignatureOut] = Field(description="Valid signatures")
    revoked: list[CommitteeSignatureOut] = Field(
        description="Revoked signatures of earlier versions, the latest revoked first; empty for "
        "a caller without `ausschuss.lesen`"
    )
    sign_without_drawing: bool = Field(
        description="The group accepts a confirmation without a drawing (`kind: confirmed`)"
    )
    confidential_left_out: bool = Field(
        description="The minutes hold confidential items the caller does not get to read "
        "(`GET …/minutes` leaves them out); a signature covers them too. Never says how many or "
        "which"
    )


class CommitteeVerifySignatureOut(ResponseModel):
    """The check of one valid signature."""

    id: uuid.UUID
    role: SignatureRole
    person: str | None
    snapshot_sha256: str = Field(description="Checksum stored with the signature")
    matches: bool = Field(description="It is the checksum of the snapshot stored now")


class CommitteeVerifyOut(ResponseModel):
    """Whether the stored checksums fit the snapshot as stored now."""

    status: MeetingStatus
    ok: bool = Field(
        description="`true` when the minutes are closed, every valid signature fits and, once "
        "`final`, none is missing"
    )
    snapshot_sha256: str | None = Field(description="Checksum of the snapshot stored now")
    signatures: list[CommitteeVerifySignatureOut]
    missing: list[SignatureRole] = Field(description="Lines still to sign")


class CommitteeMeetingVersionOut(ResponseModel):
    """An earlier closed version of reopened minutes."""

    id: uuid.UUID
    snapshot_sha256: str
    finalised_at: datetime | None
    reopened_at: datetime
    reopened_reason: str
    signatures: list[CommitteeSignatureOut] = Field(
        description="The signatures given for it, revoked"
    )


class CommitteeSigningSettingsBody(RequestModel):
    """What the group allows when signing the minutes."""

    sign_without_drawing: bool = Field(
        False, description="A confirmation without a drawing is accepted (default off)"
    )
    sign_on_device: bool = Field(
        True,
        description="The keeper of the minutes collects the signature of a person without an "
        "account on their device (default on)",
    )


# --- Helpers --------------------------------------------------------------------------------


def is_own_signature(each: CommitteeSignature, ctx: GroupContext) -> bool:
    """Tells whether the caller gave the signature: with their own account or, for a person
    without an account, on their device.

    :param each: The signature.
    :param ctx: Group context of the request.
    :return: ``True`` for an own signature; always ``False`` for the MCP server.
    """
    if ctx.assistant:
        return False
    return ctx.user.id in (each.signed_by_id, each.on_device_of_id)


def signature_out(
    db: Session, meeting: CommitteeMeeting, each: CommitteeSignature, *, with_drawing: bool
) -> CommitteeSignatureOut:
    """Converts a signature.

    :param db: Database session.
    :param meeting: The meeting.
    :param each: The signature.
    :param with_drawing: ``False`` leaves the drawing out (not the caller's own signature).
    :return: The answer.
    """
    return CommitteeSignatureOut(
        id=each.id,
        role=each.role,
        label=each.role_label or role_label(meeting, each.role.value),
        person=person_label(db, each.membership_id, shown_name(each)),
        membership_id=each.membership_id,
        kind=each.kind,
        drawing=each.drawing if with_drawing else None,
        snapshot_sha256=each.snapshot_sha256,
        signed_at=each.signed_at,
        on_device_name=each.on_device_name,
        revoked_at=each.revoked_at,
        revoked_reason=each.revoked_reason,
    )


def required_out(
    db: Session, ctx: GroupContext, meeting: CommitteeMeeting, signer: Signer
) -> CommitteeRequiredSignatureOut:
    """Converts a line to sign.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param meeting: The meeting.
    :param signer: The line.
    :return: The answer, with whether the caller may sign it now.
    """
    settings = signing_settings(db, ctx.group)
    can_sign = (
        meeting.status == MeetingStatus.SIGNING
        and signer.signature is None
        and not ctx.assistant
        and may_sign_for(db, meeting, signer, ctx.user, settings)
    )
    return CommitteeRequiredSignatureOut(
        role=signer.role,
        label=signer.label,
        person=signer.display_name,
        membership_id=signer.membership_id,
        name=signer.name,
        signed=signer.signature is not None,
        can_sign=can_sign,
        on_device=signer.user_id is None,
    )


def signatures_out(
    db: Session, ctx: GroupContext, meeting: CommitteeMeeting
) -> CommitteeSignaturesOut:
    """Builds the state of the signatures of a meeting for the caller.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param meeting: The meeting.
    :return: Required lines, valid signatures and, for a reader of the module, the revoked ones;
        the drawing only of the caller's own signatures.
    """
    signers = required_signers(db, meeting)
    can_confidential = ctx.can(CONFIDENTIAL)
    hidden = () if can_confidential else confidential_object_ids(db, meeting.group_id)
    return CommitteeSignaturesOut(
        status=meeting.status,
        snapshot_sha256=snapshot_checksum(meeting.snapshot) if meeting.snapshot else None,
        complete=bool(signers) and all(each.signature is not None for each in signers),
        required=[required_out(db, ctx, meeting, each) for each in signers],
        signatures=[
            signature_out(db, meeting, each, with_drawing=is_own_signature(each, ctx))
            for each in valid_signatures(db, meeting)
        ],
        revoked=[
            signature_out(db, meeting, each, with_drawing=is_own_signature(each, ctx))
            for each in revoked_signatures(db, meeting)
        ]
        if ctx.can(READ)
        else [],
        sign_without_drawing=signing_settings(db, ctx.group).sign_without_drawing,
        confidential_left_out=leaves_items_out(meeting.snapshot, can_confidential, hidden),
    )


def can_open_signatures(ctx: GroupContext) -> bool:
    """Tells whether the caller may reach the routes of the signatures at all.

    :param ctx: Group context of the request.
    :return: ``True`` with ``ausschuss.lesen`` or ``ausschuss.eigene``; whether the caller has a
        part in the meeting is decided per meeting (``get_signing_meeting``).
    """
    return ctx.can(READ) or ctx.can(OWN)


ApiSigningAccess = Annotated[GroupContext, Depends(RequireApiRight(OWN, can_open_signatures))]


def get_signing_meeting(
    meeting_id: uuid.UUID, ctx: ApiSigningAccess, db: DbSession
) -> CommitteeMeeting:
    """Loads the meeting of the path for a reader or a person asked to sign.

    :param meeting_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The meeting.
    :raises HTTPException: 404 for a meeting of another group, for minutes that are not closed
        (not ``signing`` or ``final``), and for a caller who neither reads the module nor is
        asked to sign (or to hold the device) in this meeting.
    """
    try:
        meeting = meeting_in_group(db, ctx.group, meeting_id)
    except LookupError:
        raise not_found() from None
    if (
        meeting.status not in (MeetingStatus.SIGNING, MeetingStatus.FINAL)
        or meeting.snapshot is None
    ):
        raise not_found()
    if ctx.can(READ):
        return meeting
    if ctx.can(OWN) and ctx.is_member and ctx.user.id in involved_user_ids(db, meeting):
        return meeting
    raise not_found()


SigningMeeting = Annotated[CommitteeMeeting, Depends(get_signing_meeting)]


def get_minutes_meeting(
    meeting_id: uuid.UUID, ctx: ApiSigningAccess, db: DbSession
) -> CommitteeMeeting:
    """Loads the meeting of the path for a reader of its minutes (#1352).

    :param meeting_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The meeting: any for ``ausschuss.lesen``, otherwise closed minutes the caller is asked
        to sign (the rule of ``get_signing_meeting``).
    :raises HTTPException: 404 for a reader and a meeting of another group; 403 for everybody else,
        whether the meeting exists or not.
    """
    if ctx.can(READ):
        return get_meeting(meeting_id, ctx, db)
    try:
        return get_signing_meeting(meeting_id, ctx, db)
    except HTTPException:
        raise HTTPException(status.HTTP_403_FORBIDDEN) from None


MinutesMeeting = Annotated[CommitteeMeeting, Depends(get_minutes_meeting)]


# --- Route: the minutes to read -------------------------------------------------------------


def signer_minutes(document: CommitteeMinutesOut) -> CommitteeMinutesOut:
    """Leaves out of closed minutes what the web page to sign does not show either (#1352).

    :param document: The minutes for a person asked to sign who may not read the module.
    :return: The minutes without the work of the committee around the meeting, without the link to
        join online, the notes of the tasks and, for a general meeting, the names of who was there
        (the page shows the head counts only).
    """
    assembly = document.meeting.kind == MeetingKind.GENERAL_ASSEMBLY and document.meeting.assembly
    return document.model_copy(
        update={
            "meeting": document.meeting.model_copy(update={"online_url": None}),
            "attendance": [] if assembly else document.attendance,
            "tasks": [each.model_copy(update={"note": None}) for each in document.tasks],
            "appointments": [],
            "birthdays": [],
            "links": [],
            "decision_links": [],
            "deferred_topics": [],
            "wanted_topics": [],
        }
    )


@personal_router.get("/meetings/{meeting_id}/minutes")
def get_minutes(
    ctx: ApiSigningAccess, db: DbSession, meeting: MinutesMeeting
) -> CommitteeMinutesOut:
    """Reads the minutes in one piece for the app or an assistant.

    A closed meeting answers from its snapshot, so later changes of names, rubrics or
    appointments do not show. Confidential entries are missing without `ausschuss.vertraulich`.
    A person asked to sign (also with `ausschuss.eigene` alone) reads closed minutes (`signing`,
    `final`) too. Without `ausschuss.lesen` these parts are empty, as they are missing on the page
    to sign on the web: `appointments`, `birthdays`, `links`, `decision_links`, `deferred_topics`,
    `wanted_topics`, `meeting.online_url`, `note` of the tasks and, for a general meeting, the
    names in `attendance`.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: Header, attendance, sections with numbered items, decisions, tasks and the rest.
    :raises HTTPException: 403 without `ausschuss.lesen` for minutes the caller is not asked to
        sign or that are not closed, 404 for a meeting of another group.
    """
    document = minutes_out(
        db,
        meeting,
        ctx.can(CONFIDENTIAL),
        can_see_projects=visible_provider(ctx) is not None,
    )
    return document if ctx.can(READ) else signer_minutes(document)


# --- Routes: signing ------------------------------------------------------------------------


@personal_router.get("/meetings/{meeting_id}/signatures")
def get_signatures(
    ctx: ApiSigningAccess, db: DbSession, meeting: SigningMeeting
) -> CommitteeSignaturesOut:
    """Reads who has to sign the minutes, who has signed and which signatures were revoked.

    Open to whoever holds `ausschuss.lesen` and to the people the signature is asked of (also with
    `ausschuss.eigene` alone). `required` lists the lines with a person named on the meeting
    (`chair`, `minutes`), in the order of the lines to sign, with `can_sign` for the caller.
    `snapshot_sha256` is the checksum a signature has to send. `confidential_left_out` tells that
    the minutes hold more than the caller gets to read, as the page to sign does. `drawing` is set
    only for the caller's own signature (and never through the MCP server), `revoked` only for a
    reader of the module (`ausschuss.lesen`). Minutes that are not `signing` or `final` answer 404.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The state of the signatures.
    :raises HTTPException: 404 for a meeting of another group, one the caller has no part in, or
        minutes that are not `signing` or `final`.
    """
    return signatures_out(db, ctx, meeting)


@personal_router.post("/meetings/{meeting_id}/signatures", status_code=status.HTTP_201_CREATED)
def post_signature(
    body: CommitteeSignInput, ctx: ApiSigningAccess, db: DbSession, meeting: SigningMeeting
) -> CommitteeSignaturesOut:
    """Gives the own signature under the minutes; after the last one they become `final`.

    Only the person named on the meeting signs, logged in with their own account. A person without
    an account (a free-text name) signs on the device of the keeper of the minutes, who is logged
    in; the signature then says `on_device_name`. A group can switch that off and can allow
    `confirmed` without a drawing.

    :param body: Line, kind, the drawing and the checksum seen.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The state of the signatures after this one.
    :raises HTTPException: 403 for the line of another person and always for a call through the
        MCP server, 404 for a meeting the caller has no part in, 409 when the minutes do not wait
        for signatures, the line is signed or `snapshot_sha256` is not the one stored, 422 for a
        role without a line, a kind the group does not allow or a drawing that is no path.
    """
    refuse_assistant(ctx, _("Das Unterschreiben von Protokollen"))
    try:
        sign_minutes(
            db,
            ctx.group,
            meeting,
            ctx.user,
            role=body.role,
            kind=body.kind,
            drawing=body.svg,
            snapshot_sha256=body.snapshot_sha256,
            assistant=ctx.assistant,
        )
    except SignatureForbidden as error:
        db.rollback()
        raise refusal(status.HTTP_403_FORBIDDEN, error) from None
    except SignatureConflict as error:
        db.rollback()
        raise refusal(status.HTTP_409_CONFLICT, error) from None
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    db.refresh(meeting)
    return signatures_out(db, ctx, meeting)


@personal_router.get("/meetings/{meeting_id}/verify")
def get_verification(
    ctx: ApiSigningAccess, db: DbSession, meeting: SigningMeeting
) -> CommitteeVerifyOut:
    """Compares the checksums stored with the signatures with the snapshot as stored now.

    A change of the snapshot in the database shows as `ok: false` and `matches: false`.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The result per valid signature.
    :raises HTTPException: 404 for a meeting of another group or one the caller has no part in.
    """
    del ctx  # checked by the dependency
    return verification_out(db, meeting, verify(db, meeting))


def verification_out(
    db: Session, meeting: CommitteeMeeting, result: Verification
) -> CommitteeVerifyOut:
    """Converts the result of ``verify``.

    :param db: Database session.
    :param meeting: The meeting.
    :param result: The result.
    :return: The answer.
    """
    del meeting
    return CommitteeVerifyOut(
        status=result.status,
        ok=result.ok,
        snapshot_sha256=result.snapshot_sha256,
        signatures=[
            CommitteeVerifySignatureOut(
                id=check.signature.id,
                role=check.signature.role,
                person=person_label(db, check.signature.membership_id, shown_name(check.signature)),
                snapshot_sha256=check.signature.snapshot_sha256,
                matches=check.matches,
            )
            for check in result.checks
        ],
        missing=result.missing,
    )


# --- Routes: earlier versions and settings --------------------------------------------------


@router.get("/meetings/{meeting_id}/versions")
def list_minutes_versions(
    ctx: ApiGroupAccess, db: DbSession, meeting: MeetingByPath
) -> list[CommitteeMeetingVersionOut]:
    """Lists the earlier closed versions of the minutes, kept when they were opened again.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The versions, the latest reopened first, with their revoked signatures.
    """
    return [
        CommitteeMeetingVersionOut(
            id=version.id,
            snapshot_sha256=version.snapshot_sha256,
            finalised_at=version.finalised_at,
            reopened_at=version.reopened_at,
            reopened_reason=version.reopened_reason,
            signatures=[
                signature_out(db, meeting, each, with_drawing=is_own_signature(each, ctx))
                for each in signatures_of_version(db, version)
            ],
        )
        for version in versions_of(db, meeting)
    ]


def _version_of(
    db: Session, meeting: CommitteeMeeting, version_id: uuid.UUID
) -> CommitteeMeetingVersion:
    """Finds a version of a meeting.

    :param db: Database session.
    :param meeting: The meeting.
    :param version_id: Id from the path.
    :return: The version.
    :raises HTTPException: 404 for a version of another meeting.
    """
    for version in versions_of(db, meeting):
        if version.id == version_id:
            return version
    raise not_found()


@router.get("/meetings/{meeting_id}/versions/{meeting_version_id}/minutes")
def get_version_minutes(
    meeting_version_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession, meeting: MeetingByPath
) -> CommitteeMinutesOut:
    """Reads an earlier closed version of the minutes as the minutes were then.

    The answer has the layout of `GET …/minutes`, the header has the status `superseded`.
    Confidential entries are missing without `ausschuss.vertraulich`, linked projects keep no
    title and no state without `organisation.lesen`.

    :param meeting_version_id: Version from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The minutes of the version.
    :raises HTTPException: 404 for a version of another meeting.
    """
    version = _version_of(db, meeting, meeting_version_id)
    document = with_clock_times(
        document_of_snapshot(db, meeting.group_id, version.snapshot, ctx.can(CONFIDENTIAL))
    )
    header = document["meeting"]
    header.setdefault("online_url", None)
    header["status"] = SUPERSEDED
    header["imported"] = False
    header["finalised_at"] = version.finalised_at.isoformat() if version.finalised_at else None
    header["snapshot_sha256"] = version.snapshot_sha256
    if visible_provider(ctx) is None:
        # Without ``organisation.lesen`` a linked project keeps no title and no state (#772)
        hide_projects(document)
    return CommitteeMinutesOut.model_validate(document)


@router.get("/signing-settings")
def get_signing_settings(ctx: ApiGroupAccess, db: DbSession) -> CommitteeSigningSettingsBody:
    """Reads what the group allows when signing the minutes.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The settings; the defaults while none were set.
    """
    return CommitteeSigningSettingsBody(**vars(signing_settings(db, ctx.group)))


@router.put("/signing-settings")
def put_signing_settings(
    body: CommitteeSigningSettingsBody, ctx: ApiCommitteeTemplatesAccess, db: DbSession
) -> CommitteeSigningSettingsBody:
    """Sets what the group allows when signing the minutes.

    :param body: The whole settings.
    :param ctx: Group context with `ausschuss.vorlagen`.
    :param db: Database session of the request.
    :return: The settings as stored.
    :raises HTTPException: 403 for an AI assistant (#602): what a group allows when signing is
        decided by a person, the assistant only reads it.
    """
    refuse_assistant(ctx, _("Das Ändern der Einstellungen zum Unterschreiben"))
    store_signing_settings(db, ctx.group, SigningSettings(**body.model_dump()))
    db.commit()
    return CommitteeSigningSettingsBody(**vars(signing_settings(db, ctx.group)))
