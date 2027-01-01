# SPDX-License-Identifier: AGPL-3.0-or-later
"""PDF of the agenda and the minutes of a meeting (#599): the interface sending and pages use.

The layout is drawn by ``pdf_render`` (A4 in the print design of the group, like the loan slip).
This file collects the data for it from ``minutes.minutes`` (live for an open meeting, from the
snapshot for a closed one, so both give the same document), applies the version and the rights
and answers the routes. The contract:

- ``confidential=False`` leaves out every confidential item with its decisions, tasks and
  documents, whatever the reader holds; the mail of the module always asks for this version.
- ``confidential=True`` is for a reader with ``ausschuss.vertraulich`` only: the routes answer 403
  and the functions raise ``ConfidentialRequired`` themselves, they never trust the parameter.
- The watermark "Entwurf" is on the minutes until they are closed, "Nicht unterzeichnet" while they
  wait for signatures (``signing``, #756), not on an agenda. Signatures are printed at the lines to
  sign with name, role, time and the checksum; the drawing itself only for a download of a reader
  (``PdfOptions.with_drawings``), never in the PDF of the mail or for an AI assistant.
- The file name tells the two versions apart (``pdf_filename``).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from fastapi import HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.config import Settings, get_settings
from tutti.filestore import content_disposition, file_store
from tutti.i18n import _
from tutti.models import CommitteeMeeting, Group, MeetingKind, MeetingStatus, SignatureKind
from tutti.modules.ausschuss.access import CONFIDENTIAL
from tutti.modules.ausschuss.common import CommitteeError, person_label, seat_label
from tutti.modules.ausschuss.minutes import minutes
from tutti.modules.ausschuss.pdf_render import (
    AGENDA,
    MINUTES,
    Content,
    PdfSheet,
    PdfSignature,
    RenderOptions,
    render,
)
from tutti.modules.ausschuss.project_links import hide_projects, visible_provider
from tutti.modules.ausschuss.quorum import person_key, seats_on_day
from tutti.modules.ausschuss.seats import seats_of
from tutti.modules.ausschuss.signature_checksum import shown_name
from tutti.modules.ausschuss.signature_drawing import safe_drawing
from tutti.modules.ausschuss.signing import role_label, valid_signatures
from tutti.print_design import load_print_design
from tutti.ratelimit import enforce


class ConfidentialRequired(CommitteeError):
    """The full version was asked for by somebody without ``ausschuss.vertraulich``."""

    def __init__(self) -> None:
        super().__init__(_("Für vertrauliche Punkte fehlt das Recht."))


@dataclass(frozen=True)
class PdfOptions:
    """Choices for the layout of a PDF.

    :param hide_empty: Leave out rubrics without content.
    :param omit_preparation: Leave out the preparation of the items.
    :param signature_lines: Add lines for signatures at the end.
    :param with_drawings: Print the drawn signatures; off for the mail and for an assistant, the
        names, times and the checksum are printed anyway (#756).
    :param for_members: The minutes for the members of the club (#755): the course of the meeting
        without tasks, dates, birthdays, links and topic lists, the work of the committee.
    """

    hide_empty: bool = False
    omit_preparation: bool = False
    signature_lines: bool = False
    for_members: bool = False
    with_drawings: bool = False


def pdf_signatures(
    db: Session, meeting: CommitteeMeeting, with_drawings: bool
) -> list[PdfSignature]:
    """Collects the valid signatures of a meeting for the lines to sign.

    :param db: Database session.
    :param meeting: The meeting, in ``signing`` or ``final``.
    :param with_drawings: Whether the drawings are printed; without, a drawn signature carries
        its name and time only.
    :return: One entry per valid signature, the earliest first.
    """
    return [
        PdfSignature(
            role=each.role.value,
            label=each.role_label or role_label(meeting, each.role.value),
            person=person_label(db, each.membership_id, shown_name(each)) or "",
            signed_at=each.signed_at,
            drawn=each.kind == SignatureKind.DRAWN,
            drawing=safe_drawing(each.drawing) if with_drawings else "",
            on_device_name=each.on_device_name,
            snapshot_sha256=each.snapshot_sha256,
        )
        for each in valid_signatures(db, meeting)
    ]


def pdf_filename(meeting: CommitteeMeeting, *, confidential: bool) -> str:
    """Builds the file name in the pattern of the old minutes.

    :param meeting: The meeting.
    :param confidential: Whether the version holds the confidential items.
    :return: ``2026_09_08_Ausschusssitzung.pdf`` (``Mitgliederversammlung`` for a general
        meeting), with ``_ohne_Vertrauliches`` for the version without the confidential items.
    """
    suffix = "" if confidential else "_ohne_Vertrauliches"
    name = (
        "Mitgliederversammlung"
        if meeting.kind == MeetingKind.GENERAL_ASSEMBLY
        else "Ausschusssitzung"
    )
    return f"{meeting.day:%Y_%m_%d}_{name}{suffix}.pdf"


def _draw(
    db: Session,
    ctx: GroupContext,
    meeting: CommitteeMeeting,
    kind: str,
    confidential: bool,
    options: PdfOptions | None,
    settings: Settings | None,
) -> tuple[bytes, str]:
    """Draws one of the two PDFs.

    :param db: Database session.
    :param ctx: Group context of the caller.
    :param meeting: The meeting.
    :param kind: ``agenda`` or ``minutes``.
    :param confidential: Whether the confidential items are part of it.
    :param options: Layout choices.
    :param settings: Settings naming the file store (logo, heading font); the process settings
        without.
    :return: The PDF bytes and the file name.
    :raises ConfidentialRequired: for the full version without ``ausschuss.vertraulich``.
    """
    if confidential and not ctx.can(CONFIDENTIAL):
        raise ConfidentialRequired
    options = options or PdfOptions()
    design = load_print_design(file_store(settings or get_settings()), ctx.group)
    document = minutes(db, meeting, confidential)
    if options.for_members:
        document = {
            **document,
            "tasks": [],
            "appointments": [],
            "birthdays": [],
            "links": [],
            "deferred_topics": [],
            "wanted_topics": [],
        }
    if visible_provider(ctx) is None:
        # Without ``organisation.lesen`` a linked project keeps no title and no state (#772)
        document = {**document}
        hide_projects(document)
    invited = []
    if kind == AGENDA:
        invited = _invited(db, ctx.group, meeting, document["attendance"])
    signatures = (
        pdf_signatures(db, meeting, options.with_drawings)
        if kind == MINUTES and meeting.status in (MeetingStatus.SIGNING, MeetingStatus.FINAL)
        else []
    )
    sheet = PdfSheet(
        title=_("Tagesordnung") if kind == AGENDA else _("Protokoll"),
        group_name=ctx.group.name,
        logo=design.logo,
        created_on=today(),
        color=design.color,
        heading_font=design.heading_font,
    )
    content = Content(
        kind,
        document,
        sheet,
        RenderOptions(
            hide_empty=options.hide_empty,
            omit_preparation=options.omit_preparation,
            signature_lines=options.signature_lines and kind == MINUTES,
            draft=kind == MINUTES
            and meeting.status not in (MeetingStatus.SIGNING, MeetingStatus.FINAL),
            unsigned=kind == MINUTES and meeting.status == MeetingStatus.SIGNING,
            confidential=confidential,
        ),
        invited,
        signatures,
    )
    return render(content), pdf_filename(meeting, confidential=confidential)


def _invited(
    db: Session, group: Group, meeting: CommitteeMeeting, attendance: Sequence[Mapping[str, Any]]
) -> list[str]:
    """Names who is invited: the people of the attendance list (#1452).

    That is the committee without auditors, plus whoever was added by hand and without whoever was
    taken off. A meeting without a list, such as an old one, names the committee of that day.

    :param db: Database session.
    :param group: Group of the committee.
    :param meeting: The meeting.
    :param attendance: The list as the minutes hold it, with ``membership_id`` and ``name``.
    :return: One entry per person: the committee in the order of its offices, then the others. Who
        has a seat on that day is named with it.
    """
    listed = {person_key(entry["membership_id"], entry["name"]): entry for entry in attendance}
    committee = [seat for seat, _is_chair, _order in seats_on_day(db, meeting)]
    seats = [*committee, *seats_of(db, group, on=meeting.day)] if listed else committee
    labels: dict[str, str] = {}
    for seat in seats:
        key = person_key(seat.membership_id, seat.name)
        if key is not None and key not in labels and (not listed or key in listed):
            labels[key] = seat_label(db, seat)
    for key, entry in listed.items():
        if key is not None and key not in labels:
            labels[key] = entry["name"] or ""
    return [label for label in labels.values() if label]


def agenda_pdf(
    db: Session,
    ctx: GroupContext,
    meeting: CommitteeMeeting,
    *,
    confidential: bool,
    options: PdfOptions | None = None,
    settings: Settings | None = None,
) -> tuple[bytes, str]:
    """Draws the agenda of a meeting.

    :param db: Database session.
    :param ctx: Group context of the caller (letterhead, language, rights).
    :param meeting: The meeting.
    :param confidential: Whether the confidential items are part of it.
    :param options: Layout choices.
    :param settings: Settings naming the file store; the process settings without.
    :return: The PDF bytes and the file name.
    :raises ConfidentialRequired: when ``confidential`` is set and the caller lacks the right.
    """
    return _draw(db, ctx, meeting, AGENDA, confidential, options, settings)


def minutes_pdf(
    db: Session,
    ctx: GroupContext,
    meeting: CommitteeMeeting,
    *,
    confidential: bool,
    options: PdfOptions | None = None,
    settings: Settings | None = None,
) -> tuple[bytes, str]:
    """Draws the minutes of a meeting.

    :param db: Database session.
    :param ctx: Group context of the caller (letterhead, language, rights).
    :param meeting: The meeting.
    :param confidential: Whether the confidential items are part of it.
    :param options: Layout choices.
    :param settings: Settings naming the file store; the process settings without.
    :return: The PDF bytes and the file name.
    :raises ConfidentialRequired: when ``confidential`` is set and the caller lacks the right.
    """
    return _draw(db, ctx, meeting, MINUTES, confidential, options, settings)


def pdf_response(
    request: Request,
    db: Session,
    ctx: GroupContext,
    meeting: CommitteeMeeting,
    *,
    what: str,
    confidential: bool,
    options: PdfOptions,
) -> Response:
    """Answers a page or API request with the PDF, shared by both kinds of route.

    :param request: Current request, for the settings and the rate limit.
    :param db: Database session.
    :param ctx: Group context of the caller; the registry has checked the read permission.
    :param meeting: Meeting from the path.
    :param what: ``agenda`` or ``minutes``.
    :param confidential: Whether the full version is asked for.
    :param options: Layout choices from the query.
    :return: The PDF, shown in the browser and never cached.
    :raises HTTPException: 403 for the full version without ``ausschuss.vertraulich``, 429 above
        the limit.
    """
    enforce(request, "committee_pdf", str(ctx.user.id))
    # A drawn signature is personal: only in the download of a reader, never for an assistant
    options = replace(options, with_drawings=not ctx.assistant)
    make = agenda_pdf if what == AGENDA else minutes_pdf
    try:
        content, filename = make(
            db,
            ctx,
            meeting,
            confidential=confidential,
            options=options,
            settings=request.app.state.settings,
        )
    except ConfidentialRequired as error:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(error)) from None
    return Response(
        content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": content_disposition("inline", filename),
            "Cache-Control": "private, no-store",
        },
    )
