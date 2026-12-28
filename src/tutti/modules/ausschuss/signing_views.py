# SPDX-License-Identifier: AGPL-3.0-or-later
"""Data for the pages of signing the minutes (#756): the page to sign, the verification page and an
earlier version.

``signing_routes`` keeps the routes, this file collects what the templates show. The text of the
minutes is read from the stored snapshot (``minutes.document_of_snapshot``), for a reader without
``ausschuss.vertraulich`` without the confidential items, the same filter every other reader of
the minutes has. A drawing is never put into a template as markup: the view hands over the path
data after ``signature_drawing.safe_drawing`` (empty when the stored value is no plain path any
more) and the template writes it into the attribute ``d`` of an SVG ``<path>``, escaped like any
other value.
"""

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.models import (
    CommitteeMeeting,
    CommitteeMeetingVersion,
    CommitteeSignature,
    MeetingStatus,
    SignatureKind,
)
from tutti.modules.ausschuss.access import CONFIDENTIAL, RELEASE
from tutti.modules.ausschuss.common import person_label
from tutti.modules.ausschuss.minutes import document_of_snapshot
from tutti.modules.ausschuss.signature_checksum import shown_name
from tutti.modules.ausschuss.signature_drawing import drawing_bounds, safe_drawing
from tutti.modules.ausschuss.signing import (
    Check,
    Signer,
    SigningSettings,
    Verification,
    may_sign_for,
    required_signers,
    revoked_signatures,
    role_label,
    signatures_of_version,
    signing_progress,
    signing_settings,
    unsignable_signers,
    verify,
    versions_of,
)
from tutti.modules.ausschuss.snapshot import snapshot_checksum
from tutti.modules.ausschuss.visibility import confidential_object_ids, leaves_items_out

# Characters of the checksum shown short, before the full value
SHORT_CHECKSUM = 12


def short_checksum(value: str | None) -> str:
    """Shortens a checksum for a line of text.

    :param value: The SHA-256 as hex, ``None`` without one.
    :return: The first characters and an ellipsis; empty without a checksum.
    """
    if not value:
        return ""
    return f"{value[:SHORT_CHECKSUM]}…"


def view_box(path: str) -> str:
    """Names the part of the drawing area a stored drawing is shown in.

    :param path: A path ``safe_drawing`` returned.
    :return: The value of the ``viewBox`` attribute: the box around the drawing, so a small one
        is shown large enough to read.
    """
    left, top, width, height = drawing_bounds(path)
    return f"{left:.1f} {top:.1f} {width:.1f} {height:.1f}"


@dataclass(frozen=True)
class SigningHint:
    """What the page of the minutes tells about signing.

    :param signers: The lines somebody has to sign (while in review: who will have to).
    :param signed: Signatures given.
    :param required: Signatures required.
    :param unsignable: Lines of people without an account that nobody can sign for.
    :param can_sign: Whether the reader has a line to sign now, or holds the device for one.
    """

    signers: list[Signer]
    signed: int
    required: int
    unsignable: list[Signer]
    can_sign: bool

    @property
    def progress(self) -> tuple[int, int]:
        """Gives the progress the badge shows.

        :return: Signed and required.
        """
        return self.signed, self.required


def signing_hint(db: Session, ctx: GroupContext, meeting: CommitteeMeeting) -> SigningHint:
    """Collects what the page of the minutes says about signing.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param meeting: The meeting, in ``review``, ``signing`` or ``final``.
    :return: The hint; without signers when nobody has to sign.
    """
    settings = signing_settings(db, ctx.group)
    signers = required_signers(db, meeting)
    signed, required = signing_progress(db, meeting)
    waiting = meeting.status == MeetingStatus.SIGNING
    return SigningHint(
        signers=signers,
        signed=signed,
        required=required,
        unsignable=unsignable_signers(db, meeting, settings)
        if meeting.status != MeetingStatus.FINAL
        else [],
        can_sign=waiting
        and any(
            each.signature is None and may_sign_for(db, meeting, each, ctx.user, settings)
            for each in signers
        ),
    )


@dataclass(frozen=True)
class SignatureShown:
    """A signature as a page shows it.

    :param signature: The stored signature.
    :param label: German label of the line.
    :param person: Who signed.
    :param drawing: The checked path, empty for a confirmation (or a stored value that is no
        path any more).
    :param box: ``viewBox`` of the drawing.
    :param drawn: Whether it is a drawn signature.
    :param matches: Whether the signature is unchanged (snapshot and own fields); ``None`` for a
        signature that is revoked and no longer compared.
    :param snapshot_matches: Whether its checksum is the one of the snapshot stored now.
    :param fields_match: Whether its own fields still give the checksum stored with it.
    """

    signature: CommitteeSignature
    label: str
    person: str
    drawing: str
    box: str
    drawn: bool
    matches: bool | None = None
    snapshot_matches: bool | None = None
    fields_match: bool | None = None


def signature_shown(
    db: Session,
    meeting: CommitteeMeeting,
    signature: CommitteeSignature,
    check: Check | None = None,
) -> SignatureShown:
    """Prepares a signature for a template.

    :param db: Database session.
    :param meeting: The meeting.
    :param signature: The signature.
    :param check: Result of ``verify`` for this signature, ``None`` when not compared.
    :return: The signature with its label, name and checked drawing.
    """
    path = safe_drawing(signature.drawing)
    return SignatureShown(
        signature=signature,
        label=signature.role_label or role_label(meeting, signature.role.value),
        person=person_label(db, signature.membership_id, shown_name(signature)) or "",
        drawing=path,
        box=view_box(path) if path else "",
        drawn=signature.kind == SignatureKind.DRAWN,
        matches=check.matches if check else None,
        snapshot_matches=check.snapshot_matches if check else None,
        fields_match=check.fields_match if check else None,
    )


@dataclass(frozen=True)
class SignerRow:
    """One line to sign on the page.

    :param signer: The line with its valid signature, if any.
    :param shown: The signature as shown, ``None`` while the line waits.
    :param can_sign: Whether the reader may give this signature now.
    :param on_device: Whether the person has no account, so the keeper holds the device.
    """

    signer: Signer
    shown: SignatureShown | None
    can_sign: bool
    on_device: bool


@dataclass
class SigningPage:
    """What the page to sign shows.

    :param document: The snapshot as a document (``minutes.document_of_snapshot``), without
        confidential items for a reader who may not see them.
    :param checksum: Checksum of the snapshot stored now; the one a signature has to send.
    :param rows: The lines to sign with their state.
    :param settings: What the group allows.
    :param signing: Whether the minutes wait for signatures now.
    :param complete: Whether every required signature is there.
    :param signed: Signatures given.
    :param required: Signatures required.
    :param unsignable: Lines of people without an account that nobody can sign for.
    :param can_release: Whether the reader may reopen the minutes.
    :param keeper: Display name of the keeper of the minutes, the holder of the device.
    :param confidential_left_out: Whether the reader sees no confidential items although the
        snapshot may hold some.
    """

    document: dict[str, Any]
    checksum: str
    rows: list[SignerRow]
    settings: SigningSettings
    signing: bool
    complete: bool
    signed: int
    required: int
    unsignable: list[Signer] = field(default_factory=list)
    can_release: bool = False
    keeper: str = ""
    confidential_left_out: bool = False


def signing_page(db: Session, ctx: GroupContext, meeting: CommitteeMeeting) -> SigningPage:
    """Collects the data of the page to sign.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param meeting: The meeting in ``signing`` or ``final``, with its snapshot.
    :return: The data.
    """
    settings = signing_settings(db, ctx.group)
    signers = required_signers(db, meeting)
    waiting = meeting.status == MeetingStatus.SIGNING
    rows = [
        SignerRow(
            signer=each,
            shown=(
                signature_shown(db, meeting, each.signature) if each.signature is not None else None
            ),
            can_sign=waiting
            and each.signature is None
            and may_sign_for(db, meeting, each, ctx.user, settings),
            on_device=each.user_id is None,
        )
        for each in signers
    ]
    signed, required = signing_progress(db, meeting)
    snapshot = meeting.snapshot or {}
    can_confidential = ctx.can(CONFIDENTIAL)
    hidden = () if can_confidential else confidential_object_ids(db, meeting.group_id)
    document = document_of_snapshot(db, meeting.group_id, snapshot, can_confidential, hidden)
    return SigningPage(
        document=document,
        checksum=snapshot_checksum(snapshot) if snapshot else "",
        rows=rows,
        settings=settings,
        signing=waiting,
        complete=bool(signers) and signed == required,
        signed=signed,
        required=required,
        unsignable=unsignable_signers(db, meeting, settings) if waiting else [],
        can_release=ctx.can(RELEASE),
        keeper=person_label(db, meeting.minutes_by_membership_id, meeting.minutes_by_name) or "",
        confidential_left_out=leaves_items_out(snapshot, can_confidential, hidden),
    )


@dataclass(frozen=True)
class VersionShown:
    """An earlier closed version with its revoked signatures.

    :param version: The version.
    :param signatures: The signatures given for it, all revoked.
    :param short: The checksum of the version, shortened.
    """

    version: CommitteeMeetingVersion
    signatures: list[SignatureShown]
    short: str


@dataclass
class VerifyPage:
    """What the verification page shows.

    :param result: The comparison of the stored checksums with the snapshot.
    :param valid: The valid signatures with the result of the comparison.
    :param missing: German labels of the lines still to sign.
    :param revoked: Revoked signatures of the current meeting that belong to no version (a
        meeting reopened before versions were kept).
    :param versions: Earlier versions with the signatures that lapsed.
    :param checksum: Checksum of the snapshot stored now, ``None`` without one.
    :param can_read: Whether the reader may open the earlier versions (``ausschuss.lesen``).
    """

    result: Verification
    valid: list[SignatureShown]
    missing: list[str]
    revoked: list[SignatureShown]
    versions: list[VersionShown]
    checksum: str | None
    can_read: bool = False


def verify_page(
    db: Session, ctx: GroupContext, meeting: CommitteeMeeting, *, can_read: bool
) -> VerifyPage:
    """Collects the data of the verification page.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param meeting: The meeting in ``signing`` or ``final``.
    :param can_read: Whether the reader holds ``ausschuss.lesen``.
    :return: The data.
    """
    del ctx
    result = verify(db, meeting)
    versions = versions_of(db, meeting)
    missing = [each.label for each in required_signers(db, meeting) if each.signature is None]
    return VerifyPage(
        result=result,
        valid=[signature_shown(db, meeting, check.signature, check) for check in result.checks],
        missing=missing,
        revoked=[
            signature_shown(db, meeting, each)
            for each in revoked_signatures(db, meeting)
            if each.meeting_version_id is None
        ],
        versions=[
            VersionShown(
                version=version,
                signatures=[
                    signature_shown(db, meeting, each)
                    for each in signatures_of_version(db, version)
                ],
                short=short_checksum(version.snapshot_sha256),
            )
            for version in versions
        ],
        checksum=result.snapshot_sha256,
        can_read=can_read,
    )


def version_document(
    db: Session, version: CommitteeMeetingVersion, can_confidential: bool
) -> dict[str, Any]:
    """Lays the snapshot of an earlier version out as a document.

    :param db: Database session.
    :param version: The version.
    :param can_confidential: Whether the reader holds ``ausschuss.vertraulich``.
    :return: The document; confidential items are left out for a reader without the right.
    """
    return document_of_snapshot(db, version.group_id, version.snapshot, can_confidential)
