# SPDX-License-Identifier: AGPL-3.0-or-later
"""Signing the minutes in Tutti (#756): who has to sign, the signature itself and its check.

Closing the minutes writes the snapshot and, when the meeting has lines to sign for people named on
it, sets the status ``signing`` (``needs_signatures``, ``minutes.change_status``); without such a
line the meeting becomes ``final`` at once. The people to sign come from the lines of the meeting
(``signature_lines``, #754): ``chair`` is the chair of the meeting (the leader of a general
meeting, #755), ``minutes`` the keeper of the minutes. A line without a person on the meeting is
only printed (a PDF with lines to sign stays available), and ``other`` is such a line: nobody is
named for it. After the last required signature ``meetings.complete_signing`` makes the meeting
``final``.

A signature is the electronic signature in its simple form, not a qualified one. Only the person
named on the meeting signs, logged in with their own account. A person without an account (a
free-text name) signs on the device of the keeper of the minutes, who is logged in; the signature
says so (``on_device_name``). A group can switch that off (``sign_on_device``) and can allow a plain
confirmation without a drawing (``sign_without_drawing``). Each signature carries the SHA-256 of
the canonical JSON of the snapshot (``snapshot.snapshot_checksum``); a client sends the checksum it
showed, so a signature never covers a text the person did not see (409 otherwise). ``verify``
compares the stored checksums with the snapshot as stored now, so a change in the database shows.

The drawing is an SVG path (``signature_drawing.checked_drawing``): the path commands
``M L C Q Z`` with numbers and nothing else, so it can never carry markup or script. It is a
personal feature: it goes into the PDF, the verification page and the export of the own account,
never into mails, exports for third parties, the offline sync or the MCP server; an AI assistant
never signs (``refuse_assistant`` in the routes, and ``assistant`` here as a second lock).

Reopening revokes every signature with the reason and keeps the closed snapshot as a version
(``meetings.reopen_meeting``); ``versions_of`` lists the versions with their revoked signatures.
"""

import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from tutti.error_codes import coded
from tutti.history.service import record_event
from tutti.i18n import N_, _
from tutti.models import (
    CommitteeMeeting,
    CommitteeMeetingVersion,
    CommitteeSettings,
    CommitteeSignature,
    Group,
    MeetingKind,
    MeetingStatus,
    Membership,
    SignatureKind,
    SignatureRole,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.ausschuss.common import CommitteeError, lock_meeting, person_label
from tutti.modules.ausschuss.history import MEETING_KIND
from tutti.modules.ausschuss.meetings import complete_signing
from tutti.modules.ausschuss.quorum import SIGNATURE_ROLE_LABELS
from tutti.modules.ausschuss.signature_checksum import is_unchanged, seal
from tutti.modules.ausschuss.signature_drawing import checked_drawing
from tutti.modules.ausschuss.snapshot import snapshot_checksum

# Roles somebody is named for on the meeting; ``other`` has no person and is only a printed line
SIGNING_ROLES: tuple[str, ...] = (SignatureRole.CHAIR.value, SignatureRole.MINUTES.value)
# Label of the chair line of a general meeting (#755)
ASSEMBLY_CHAIR_LABEL = N_("Versammlungsleitung")


class SignatureForbidden(CommitteeError):
    """The caller may not sign this line (403): somebody else's, or an assistant."""


class SignatureConflict(CommitteeError):
    """The signature does not fit the minutes as they are now (409).

    The status is not ``signing``, the line is signed already, or the checksum sent is not the one
    of the snapshot stored.
    """


@dataclass(frozen=True)
class SigningSettings:
    """What a group allows when signing the minutes.

    :param sign_without_drawing: A plain confirmation without a drawing is accepted.
    :param sign_on_device: The keeper of the minutes collects the signature of a person without an
        account on their own device.
    """

    sign_without_drawing: bool = False
    sign_on_device: bool = True


@dataclass(frozen=True)
class Signer:
    """One line of the minutes somebody has to sign.

    :param role: The role of the line, ``chair`` or ``minutes``.
    :param label: German label of the line (``Versammlungsleitung`` for a general meeting).
    :param membership_id: Membership of the person, ``None`` for a free-text name.
    :param name: Free-text name of a person without an account.
    :param display_name: The name as the minutes show it.
    :param user_id: Account of the person; ``None`` for a free-text name.
    :param signature: The valid signature of the line, ``None`` while it waits.
    """

    role: SignatureRole
    label: str
    membership_id: uuid.UUID | None
    name: str | None
    display_name: str
    user_id: uuid.UUID | None
    signature: CommitteeSignature | None = None


@dataclass(frozen=True)
class Check:
    """The result of ``verify`` for one valid signature.

    :param signature: The signature.
    :param snapshot_matches: Whether its checksum is the one of the snapshot stored now.
    :param fields_match: Whether the fields of the signature (person, drawing, time, ...) still
        give the checksum stored when it was given.
    """

    signature: CommitteeSignature
    snapshot_matches: bool
    fields_match: bool = True

    @property
    def matches(self) -> bool:
        """Tells whether the signature is unchanged: the snapshot and its own fields fit.

        :return: ``True`` when both checksums fit.
        """
        return self.snapshot_matches and self.fields_match


@dataclass(frozen=True)
class Verification:
    """The result of ``verify``: do the stored checksums fit the snapshot stored now.

    :param status: Status of the meeting.
    :param snapshot_sha256: Checksum of the snapshot as stored now, ``None`` without a snapshot.
    :param checks: One entry per valid signature.
    :param missing: Roles still to sign.
    """

    status: MeetingStatus
    snapshot_sha256: str | None
    checks: list[Check]
    missing: list[SignatureRole]

    @property
    def ok(self) -> bool:
        """Tells whether every valid signature fits and, once final, none is missing.

        :return: ``False`` for no snapshot where one is needed, a signature that does not fit, or
            a final meeting with a signature missing.
        """
        if self.status not in (MeetingStatus.SIGNING, MeetingStatus.FINAL):
            return False
        if self.snapshot_sha256 is None:
            return False
        if self.status == MeetingStatus.FINAL and self.missing:
            return False
        return all(check.matches for check in self.checks)


# --- Settings -------------------------------------------------------------------------------


def signing_settings(db: Session, group: Group) -> SigningSettings:
    """Reads what the group allows when signing; a missing row means the defaults.

    :param db: Database session.
    :param group: Group of the committee.
    :return: The settings.
    """
    row = db.get(CommitteeSettings, group.id)
    if row is None:
        return SigningSettings()
    return SigningSettings(row.sign_without_drawing, row.sign_on_device)


def store_signing_settings(db: Session, group: Group, values: SigningSettings) -> SigningSettings:
    """Writes what the group allows when signing; the other settings stay as they are.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param values: The new settings.
    :return: The settings as stored.
    """
    row = db.get(CommitteeSettings, group.id)
    if row is None:
        row = CommitteeSettings(group_id=group.id)
        db.add(row)
    row.sign_without_drawing = values.sign_without_drawing
    row.sign_on_device = values.sign_on_device
    db.flush()
    return values


# --- Who has to sign ------------------------------------------------------------------------


def valid_signatures(db: Session, meeting: CommitteeMeeting) -> list[CommitteeSignature]:
    """Lists the signatures of a meeting that were not revoked, the earliest first.

    :param db: Database session.
    :param meeting: The meeting.
    :return: The valid signatures.
    """
    return list(
        db.scalars(
            select(CommitteeSignature)
            .where(
                CommitteeSignature.meeting_id == meeting.id, CommitteeSignature.revoked_at.is_(None)
            )
            .order_by(CommitteeSignature.signed_at, CommitteeSignature.id)
        )
    )


def revoked_signatures(db: Session, meeting: CommitteeMeeting) -> list[CommitteeSignature]:
    """Lists the signatures of a meeting that were revoked, the latest revoked first.

    :param db: Database session.
    :param meeting: The meeting.
    :return: The revoked signatures.
    """
    return list(
        db.scalars(
            select(CommitteeSignature)
            .where(
                CommitteeSignature.meeting_id == meeting.id,
                CommitteeSignature.revoked_at.is_not(None),
            )
            .order_by(
                CommitteeSignature.revoked_at.desc(),
                CommitteeSignature.signed_at.desc(),
                CommitteeSignature.id.desc(),
            )
        )
    )


def role_label(meeting: CommitteeMeeting, role: str) -> str:
    """Names the line of a role as the minutes print it.

    :param meeting: The meeting; a general meeting calls its chair the leader of the meeting.
    :param role: A ``SignatureRole`` value.
    :return: The German label.
    """
    if role == SignatureRole.CHAIR.value and meeting.kind == MeetingKind.GENERAL_ASSEMBLY:
        return str(_(ASSEMBLY_CHAIR_LABEL))
    return str(_(SIGNATURE_ROLE_LABELS[role]))


def required_signers(
    db: Session, meeting: CommitteeMeeting, given: Sequence[CommitteeSignature] | None = None
) -> list[Signer]:
    """Lists who has to sign, in the order of the lines of the meeting.

    A line counts when the meeting names a person for its role (a member or a free-text name);
    the valid signature of the line is attached. ``other`` and lines without a person are not
    listed: nobody can be asked for them.

    :param db: Database session.
    :param meeting: The meeting.
    :param given: Its valid signatures when the caller has loaded them for several meetings at
        once, ``None`` to load them here.
    :return: The signers; empty when nobody has to sign.
    """
    persons = {
        SignatureRole.CHAIR.value: (meeting.chair_membership_id, meeting.chair_name),
        SignatureRole.MINUTES.value: (meeting.minutes_by_membership_id, meeting.minutes_by_name),
    }
    if given is None:
        given = valid_signatures(db, meeting)
    valid = {each.role.value: each for each in given}
    signers: list[Signer] = []
    for role in meeting.signature_lines or ():
        if role not in SIGNING_ROLES or any(each.role.value == role for each in signers):
            continue
        membership_id, name = persons[role]
        display_name = person_label(db, membership_id, name)
        if display_name is None:
            continue
        membership = db.get(Membership, membership_id) if membership_id is not None else None
        signers.append(
            Signer(
                role=SignatureRole(role),
                label=role_label(meeting, role),
                membership_id=membership_id if membership is not None else None,
                name=None if membership is not None else display_name,
                display_name=display_name,
                user_id=membership.user_id if membership is not None else None,
                signature=valid.get(role),
            )
        )
    return signers


def needs_signatures(db: Session, meeting: CommitteeMeeting) -> bool:
    """Tells whether closing the minutes leads to ``signing`` instead of ``final``.

    :param db: Database session.
    :param meeting: The meeting in ``review``.
    :return: ``True`` when somebody is named for a line to sign; taken-over minutes never wait.
    """
    return not meeting.imported and bool(required_signers(db, meeting))


def keeper_user_id(db: Session, meeting: CommitteeMeeting) -> uuid.UUID | None:
    """Finds the account of the keeper of the minutes.

    :param db: Database session.
    :param meeting: The meeting.
    :return: The account, ``None`` when the keeper is a free-text name or nobody.
    """
    if meeting.minutes_by_membership_id is None:
        return None
    membership = db.get(Membership, meeting.minutes_by_membership_id)
    return membership.user_id if membership is not None else None


def may_sign_for(
    db: Session, meeting: CommitteeMeeting, signer: Signer, user: User, settings: SigningSettings
) -> bool:
    """Tells whether the user may give the signature of a line.

    :param db: Database session.
    :param meeting: The meeting.
    :param signer: The line.
    :param user: The logged-in account.
    :param settings: What the group allows.
    :return: ``True`` for the person themselves, or for the keeper of the minutes on their device
        when the line belongs to a person without an account and the group allows it.
    """
    if signer.user_id is not None:
        return signer.user_id == user.id
    return settings.sign_on_device and keeper_user_id(db, meeting) == user.id


def unsignable_signers(
    db: Session, meeting: CommitteeMeeting, settings: SigningSettings
) -> list[Signer]:
    """Lists the lines nobody can sign: a person without an account and nobody to hold the device.

    That is the case when the keeper of the minutes is a free-text name too, or when the group
    switched signing on the device off. Closing the minutes then waits for a signature that never
    comes; the minutes have to be reopened and the person changed (#756).

    :param db: Database session.
    :param meeting: The meeting.
    :param settings: What the group allows.
    :return: The lines of people without an account that no logged-in person can sign for.
    """
    holder = keeper_user_id(db, meeting) if settings.sign_on_device else None
    return [
        each
        for each in required_signers(db, meeting)
        if each.user_id is None and holder is None and each.signature is None
    ]


def signing_progress(db: Session, meeting: CommitteeMeeting) -> tuple[int, int]:
    """Counts the signatures given and the ones required.

    :param db: Database session.
    :param meeting: The meeting.
    :return: Lines signed and lines in all; ``(0, 0)`` when nobody has to sign.
    """
    signers = required_signers(db, meeting)
    return sum(1 for each in signers if each.signature is not None), len(signers)


def involved_user_ids(
    db: Session, meeting: CommitteeMeeting, settings: SigningSettings | None = None
) -> set[uuid.UUID]:
    """Lists the accounts that are asked to sign, or hold the device for somebody who is.

    The keeper of the minutes counts as involved when they have a line of their own, or when the
    group allows signing on the device and a line of a person without an account is still open.

    :param db: Database session.
    :param meeting: The meeting.
    :param settings: What the group allows; read from the group of the meeting when missing.
    :return: Accounts of the signers with an account and, where it applies, of the keeper.
    """
    signers = required_signers(db, meeting)
    users = {each.user_id for each in signers if each.user_id is not None}
    keeper = keeper_user_id(db, meeting)
    if keeper is None:
        return users
    if settings is None:
        row = db.get(CommitteeSettings, meeting.group_id)
        settings = (
            SigningSettings()
            if row is None
            else SigningSettings(row.sign_without_drawing, row.sign_on_device)
        )
    if settings.sign_on_device and any(
        each.user_id is None and each.signature is None for each in signers
    ):
        users.add(keeper)
    return users


# --- Signing --------------------------------------------------------------------------------


def sign_minutes(
    db: Session,
    group: Group,
    meeting: CommitteeMeeting,
    user: User,
    *,
    role: SignatureRole,
    kind: SignatureKind,
    drawing: str | None,
    snapshot_sha256: str,
    assistant: bool = False,
) -> CommitteeSignature:
    """Gives the signature of one line; after the last one the minutes become ``final``.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param meeting: The meeting, in ``signing``.
    :param user: The logged-in account that signs.
    :param role: The line to sign, ``chair`` or ``minutes``.
    :param kind: ``drawn`` with a drawing, ``confirmed`` without (when the group allows it).
    :param drawing: The SVG path of a drawn signature; ``None`` for a confirmation.
    :param snapshot_sha256: Checksum of the snapshot the person saw.
    :param assistant: The call comes through the MCP server: refused always.
    :return: The new signature, flushed.
    :raises SignatureForbidden: for an assistant, or a line of somebody else (also on a device the
        keeper does not hold, or where the group switched the device off).
    :raises SignatureConflict: when the minutes do not wait for signatures, the line is signed or
        the checksum is not the one of the snapshot stored.
    :raises CommitteeError: for a role without a line, a kind the group does not allow or a drawing
        that is no path.
    """
    if assistant:
        raise SignatureForbidden(
            _("Ein KI-Assistent kann keine Unterschrift geben. Bitte direkt in Tutti erledigen.")
        )
    locked = lock_meeting(db, meeting.id)
    if locked.status != MeetingStatus.SIGNING or locked.snapshot is None:
        raise coded(
            SignatureConflict(_("Das Protokoll wartet nicht auf Unterschriften."), "status"),
            "closed",
        )
    signer = next((each for each in required_signers(db, locked) if each.role == role), None)
    if signer is None:
        raise CommitteeError(_("Für diese Rolle ist keine Unterschrift vorgesehen."), "role")
    settings = signing_settings(db, group)
    if not may_sign_for(db, locked, signer, user, settings):
        raise SignatureForbidden(_("Du kannst nur für dich selbst unterschreiben."))
    if signer.signature is not None:
        raise coded(
            SignatureConflict(_("Diese Zeile ist schon unterschrieben."), "role"), "already_done"
        )
    if snapshot_checksum(locked.snapshot) != snapshot_sha256:
        raise coded(
            SignatureConflict(
                _("Das Protokoll hat sich geändert. Bitte die aktuelle Fassung ansehen."),
                "snapshot_sha256",
            ),
            "version_conflict",
        )
    path = _path_for(kind, drawing, settings)
    on_device = signer.user_id is None
    signature = CommitteeSignature(
        group_id=group.id,
        meeting_id=locked.id,
        role=role,
        membership_id=signer.membership_id,
        name=signer.name,
        signed_by_id=None if on_device else user.id,
        on_device_of_id=user.id if on_device else None,
        on_device_name=user.display_name if on_device else None,
        kind=kind,
        drawing=path,
        snapshot_sha256=snapshot_sha256,
        signed_at=utc_now(),
    )
    seal(signature, signer.display_name)
    db.add(signature)
    db.flush()
    record_event(
        db,
        group_id=group.id,
        kind=MEETING_KIND,
        object_id=locked.id,
        event="signed",
        data={
            "role": role,
            "assembly": locked.kind == MeetingKind.GENERAL_ASSEMBLY,
            "person": signer.display_name,
            "kind": kind,
            "snapshot_sha256": snapshot_sha256,
            "on_device_of": user.display_name if on_device else None,
        },
    )
    if all(each.signature is not None for each in required_signers(db, locked)):
        complete_signing(db, locked)
    return signature


def _path_for(kind: SignatureKind, drawing: str | None, settings: SigningSettings) -> str | None:
    """Checks kind and drawing together.

    :param kind: The kind sent.
    :param drawing: The path sent.
    :param settings: What the group allows.
    :return: The checked path for a drawn signature, ``None`` for a confirmation.
    :raises CommitteeError: for a confirmation the group does not allow, a confirmation with a
        drawing, or a drawing that is no path.
    """
    if kind == SignatureKind.CONFIRMED:
        if not settings.sign_without_drawing:
            raise CommitteeError(
                _("In dieser Gruppe wird das Protokoll mit einer Zeichnung unterschrieben."),
                "kind",
            )
        if drawing:
            raise CommitteeError(_("Eine Bestätigung trägt keine Zeichnung."), "svg")
        return None
    return checked_drawing(drawing)


# --- Verifying ------------------------------------------------------------------------------


def verify(db: Session, meeting: CommitteeMeeting) -> Verification:
    """Compares the checksums stored with the signatures with the snapshot as stored now.

    A change of the snapshot in the database, by hand or by a fault, gives another checksum and
    shows here.

    :param db: Database session.
    :param meeting: The meeting.
    :return: The result per valid signature and the roles still missing.
    """
    current = snapshot_checksum(meeting.snapshot) if meeting.snapshot else None
    checks = [
        Check(
            each,
            each.snapshot_sha256 == current,
            is_unchanged(each),
        )
        for each in valid_signatures(db, meeting)
    ]
    missing = [each.role for each in required_signers(db, meeting) if each.signature is None]
    return Verification(meeting.status, current, checks, missing)


# --- Versions and the overview --------------------------------------------------------------


def versions_of(db: Session, meeting: CommitteeMeeting) -> list[CommitteeMeetingVersion]:
    """Lists the earlier closed versions of the minutes, the latest reopened first.

    :param db: Database session.
    :param meeting: The meeting.
    :return: The versions.
    """
    return list(
        db.scalars(
            select(CommitteeMeetingVersion)
            .where(CommitteeMeetingVersion.meeting_id == meeting.id)
            .order_by(CommitteeMeetingVersion.reopened_at.desc(), CommitteeMeetingVersion.id)
        )
    )


def signatures_of_version(
    db: Session, version: CommitteeMeetingVersion
) -> list[CommitteeSignature]:
    """Lists the signatures given for the snapshot of a version, the earliest first.

    They are revoked, as every signature of a version that was reopened.

    :param db: Database session.
    :param version: The version.
    :return: The signatures linked to the version (``meeting_version_id``), so two closings of an
        unchanged text stay apart.
    """
    return list(
        db.scalars(
            select(CommitteeSignature)
            .where(CommitteeSignature.meeting_version_id == version.id)
            .order_by(CommitteeSignature.signed_at, CommitteeSignature.id)
        )
    )


@dataclass(frozen=True)
class AwaitingSignature:
    """A line the member is asked to sign, for "Für mich" (#600).

    :param meeting: The meeting in ``signing``.
    :param role: The line.
    :param label: German label of the line.
    :param person: Who signs: the member themselves or, on their device, the person named.
    :param on_device: ``True`` when the member holds the device for a person without an account.
    """

    meeting: CommitteeMeeting
    role: SignatureRole
    label: str
    person: str
    on_device: bool


def awaiting_signature(
    db: Session, group: Group, user: User, membership: Membership
) -> list[AwaitingSignature]:
    """Lists the lines that wait for the member's signature, the latest meeting first.

    That are the member's own lines and, for the keeper of the minutes, the lines of people
    without an account while the group allows signing on the device.

    :param db: Database session.
    :param group: Group of the committee.
    :param user: The member's account.
    :param membership: The member's membership in the group.
    :return: The open lines; empty without a meeting in ``signing``.
    """
    settings = signing_settings(db, group)
    meetings = db.scalars(
        select(CommitteeMeeting)
        .where(
            CommitteeMeeting.group_id == group.id,
            CommitteeMeeting.status == MeetingStatus.SIGNING,
            (CommitteeMeeting.chair_membership_id == membership.id)
            | (CommitteeMeeting.minutes_by_membership_id == membership.id),
        )
        .order_by(CommitteeMeeting.day.desc(), CommitteeMeeting.id)
    ).all()
    if not meetings:
        return []
    given: dict[uuid.UUID, list[CommitteeSignature]] = defaultdict(list)
    for signature in db.scalars(
        select(CommitteeSignature)
        .where(
            CommitteeSignature.meeting_id.in_([meeting.id for meeting in meetings]),
            CommitteeSignature.revoked_at.is_(None),
        )
        .order_by(CommitteeSignature.signed_at, CommitteeSignature.id)
    ):
        given[signature.meeting_id].append(signature)
    # The people named on the lines, loaded once; the lookups below find them in the session
    named = {
        each
        for meeting in meetings
        for each in (meeting.chair_membership_id, meeting.minutes_by_membership_id)
        if each is not None
    }
    _people = db.scalars(
        select(Membership).where(Membership.id.in_(named)).options(joinedload(Membership.user))
    ).all()
    waiting: list[AwaitingSignature] = []
    for meeting in meetings:
        for signer in required_signers(db, meeting, given[meeting.id]):
            if signer.signature is not None or not may_sign_for(
                db, meeting, signer, user, settings
            ):
                continue
            waiting.append(
                AwaitingSignature(
                    meeting,
                    signer.role,
                    signer.label,
                    signer.display_name,
                    on_device=signer.user_id is None,
                )
            )
    return waiting
