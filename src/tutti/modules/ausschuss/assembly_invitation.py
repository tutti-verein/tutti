# SPDX-License-Identifier: AGPL-3.0-or-later
"""The invitation to a general meeting as text and as PDF (#755, part 3).

``invitation_of`` collects what the invitation says from the meeting: the kind (ordinary or
extraordinary), day, time and place, the agenda without the confidential points, the last day for
motions and the changes of the statute the agenda announces. ``invitation_text`` writes it as plain
text for the gazette or the website, ``invitation_pdf`` draws it on the letterhead of the group
with the layout of the agenda (``pdf_render.Drawing``). Both come from the same lines, so the two
say the same. Nothing confidential is ever in it, whoever asks.
"""

from dataclasses import dataclass, field
from datetime import date, time, timedelta

from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.config import Settings, get_settings
from tutti.filestore import file_store
from tutti.i18n import _
from tutti.i18n import format_day as localized_day
from tutti.models import CommitteeBylaw, CommitteeBylawVersion, CommitteeMeeting
from tutti.modules.ausschuss import assembly
from tutti.modules.ausschuss.assembly_member_api import member_agenda
from tutti.modules.ausschuss.pdf_render import (
    BODY,
    Content,
    Drawing,
    PdfSheet,
    RenderOptions,
    _meeting_time,
)
from tutti.print_design import load_print_design

# Kind of a line of the invitation: the title, a fact (label and value), a heading, a numbered
# point of the agenda, a paragraph of running text
TITLE = "title"
FACT = "fact"
HEADING = "heading"
POINT = "point"
PARAGRAPH = "paragraph"


@dataclass(frozen=True)
class Announcement:
    """A change of the statute the invitation announces.

    :param statute: Title of the regulations.
    :param version: Name of the new version.
    """

    statute: str
    version: str


@dataclass(frozen=True)
class Invitation:
    """What the invitation says.

    :param group_name: Name of the club.
    :param title: Title of the meeting.
    :param extraordinary: Whether it is an extraordinary meeting.
    :param day: Day of the meeting.
    :param starts_at: Start, ``None`` when not set.
    :param ends_at: End, ``None`` when not set.
    :param location: Place, ``None`` when not set.
    :param online_url: Link to take part online, ``None`` without one.
    :param notice_form: How the invitation is published ("Amtsblatt"), ``None`` when not set.
    :param published_on: Day it was published, ``None`` before.
    :param motion_deadline: Last day for motions, ``None`` without a period.
    :param sections: Headings of the agenda with the titles of their points.
    :param announcements: Changes of the statute on the agenda.
    """

    group_name: str
    title: str
    extraordinary: bool
    day: date
    starts_at: time | None
    ends_at: time | None
    location: str | None
    online_url: str | None
    notice_form: str | None
    published_on: date | None
    motion_deadline: date | None
    sections: list[tuple[str, list[str]]] = field(default_factory=list)
    announcements: list[Announcement] = field(default_factory=list)


def invitation_of(db: Session, group_name: str, meeting: CommitteeMeeting) -> Invitation:
    """Collects the invitation of a general meeting.

    :param db: Database session.
    :param group_name: Name of the club.
    :param meeting: The general meeting.
    :return: The invitation; the agenda holds no confidential point and no preparation text.
    """
    announcements = []
    for decision in assembly.bylaw_changes(db, meeting, can_confidential=False):
        version = (
            db.get(CommitteeBylawVersion, decision.bylaw_version_id)
            if decision.bylaw_version_id
            else None
        )
        bylaw = db.get(CommitteeBylaw, version.bylaw_id) if version else None
        if version is not None and bylaw is not None:
            announcements.append(Announcement(bylaw.title, version.label or _("Entwurf")))
    deadline = (
        meeting.day - timedelta(days=meeting.motion_days)
        if meeting.motion_days is not None
        else None
    )
    return Invitation(
        group_name=group_name,
        title=meeting.title,
        extraordinary=meeting.extraordinary,
        day=meeting.day,
        starts_at=meeting.starts_at,
        ends_at=meeting.ends_at,
        location=meeting.location,
        online_url=meeting.online_url,
        notice_form=meeting.notice_form,
        published_on=meeting.published_on,
        motion_deadline=deadline,
        sections=[
            (each.name, [item.title for item in each.items]) for each in member_agenda(db, meeting)
        ],
        announcements=announcements,
    )


def invitation_lines(invitation: Invitation) -> list[tuple[str, str, str]]:
    """Writes the invitation as lines of a kind, shared by the text and the PDF.

    :param invitation: The invitation.
    :return: Triples of kind (``TITLE``, ``FACT``, ``HEADING``, ``POINT``, ``PARAGRAPH``), label
        (the label of a fact, the number of a point, else empty) and text.
    """
    lines: list[tuple[str, str, str]] = []
    title = (
        _("Einladung zur außerordentlichen Mitgliederversammlung")
        if invitation.extraordinary
        else _("Einladung zur ordentlichen Mitgliederversammlung")
    )
    lines.append((TITLE, "", title))
    lines.append((PARAGRAPH, "", invitation.group_name))
    when = _meeting_time(
        {
            "day": invitation.day.isoformat(),
            "starts_at": invitation.starts_at.isoformat() if invitation.starts_at else None,
            "ends_at": invitation.ends_at.isoformat() if invitation.ends_at else None,
        }
    )
    lines.append((FACT, _("Termin"), when))
    if invitation.location:
        lines.append((FACT, _("Ort"), invitation.location))
    if invitation.online_url:
        lines.append((FACT, _("Online"), invitation.online_url))
    lines.append((HEADING, "", _("Tagesordnung")))
    if not invitation.sections:
        lines.append((PARAGRAPH, "", _("Die Tagesordnung folgt.")))
    for number, (name, titles) in enumerate(invitation.sections, start=1):
        lines.append((POINT, str(number), name))
        for index, title in enumerate(titles, start=1):
            lines.append((POINT, f"{number}.{index}", title))
    if invitation.motion_deadline is not None:
        lines.append((HEADING, "", _("Anträge")))
        lines.append(
            (
                PARAGRAPH,
                "",
                _("Anträge von Mitgliedern bis spätestens {day}.").format(
                    day=localized_day(invitation.motion_deadline)
                ),
            )
        )
    if invitation.announcements:
        lines.append((HEADING, "", _("Satzungsänderung")))
        for each in invitation.announcements:
            lines.append(
                (
                    PARAGRAPH,
                    "",
                    _("Entwurf der neuen Fassung „{version}“").format(version=each.version),
                )
            )
    if invitation.published_on is not None:
        text = _("Bekannt gemacht am {day}").format(day=localized_day(invitation.published_on))
        if invitation.notice_form:
            text += f" ({invitation.notice_form})"
        lines.append((PARAGRAPH, "", text + "."))
    return lines


def invitation_text(invitation: Invitation) -> str:
    """Writes the invitation as plain text for the gazette or the website.

    :param invitation: The invitation.
    :return: The text, lines separated by line breaks, UTF-8.
    """
    out: list[str] = []
    for kind, label, text in invitation_lines(invitation):
        if kind == TITLE:
            out += [text, "=" * len(text), ""]
        elif kind == FACT:
            out.append(f"{label}: {text}")
        elif kind == HEADING:
            out += ["", text, "-" * len(text)]
        elif kind == POINT:
            out.append(f"{label}  {text}" if "." not in label else f"    {label}  {text}")
        else:
            out.append(text)
    return "\n".join(out).strip() + "\n"


class InvitationDrawing(Drawing):
    """Draws the invitation on the letterhead of the group."""

    def draw(self) -> bytes:
        """Draws the whole PDF.

        :return: The PDF file.
        """
        from tutti.loans.slip_render import CONTENT_WIDTH, MARGIN, draw_footers, draw_head

        invitation: Invitation = self.content.document["invitation"]  # type: ignore[assignment]
        draw_head(self.writer, self.content.sheet)
        for kind, label, text in invitation_lines(invitation):
            if kind == TITLE:
                self.writer.y += 15
                self.writer.text(MARGIN, text, "bold", 15, CONTENT_WIDTH)
                self.writer.y += 8
            elif kind == FACT:
                self.fact(label, text)
            elif kind == HEADING:
                self.heading(text)
            elif kind == POINT:
                nested = "." in label
                indent = 52 if nested else 36
                self.paragraph(
                    _runs(text, bold=not nested),
                    MARGIN + indent,
                    CONTENT_WIDTH - indent,
                    BODY - 0.5 if nested else BODY,
                    self.accent if not nested else (0.2, 0.2, 0.2),
                    bullet=label,
                )
            else:
                self.paragraph(_runs(text), MARGIN, CONTENT_WIDTH)
                self.writer.y += 3
        draw_footers(self.document, self.content.sheet)
        self.document.set_metadata({"title": f"{self.content.sheet.title}: {invitation.title}"})
        data = self.document.tobytes(garbage=3, deflate=True)
        self.document.close()
        return data


def _runs(text: str, bold: bool = False) -> tuple:
    """Makes one run of text for a paragraph.

    :param text: The text.
    :param bold: Bold weight.
    :return: A tuple with the run.
    """
    from tutti.modules.ausschuss.pdf_text import Run

    return (Run(text, bold),)


def invitation_filename(meeting: CommitteeMeeting, extension: str) -> str:
    """Builds the file name of the invitation.

    :param meeting: The general meeting.
    :param extension: ``pdf`` or ``txt``.
    :return: E.g. ``2027_05_12_Einladung_Mitgliederversammlung.pdf``.
    """
    return f"{meeting.day:%Y_%m_%d}_Einladung_Mitgliederversammlung.{extension}"


def invitation_pdf(
    db: Session,
    ctx: GroupContext,
    meeting: CommitteeMeeting,
    settings: Settings | None = None,
) -> tuple[bytes, str]:
    """Draws the invitation as an A4 PDF in the print design of the group.

    :param db: Database session.
    :param ctx: Group context of the caller (letterhead, language).
    :param meeting: The general meeting.
    :param settings: Settings naming the file store; the process settings without.
    :return: The PDF bytes and the file name.
    """
    design = load_print_design(file_store(settings or get_settings()), ctx.group)
    invitation = invitation_of(db, ctx.group.name, meeting)
    sheet = PdfSheet(
        title=_("Einladung"),
        group_name=ctx.group.name,
        logo=design.logo,
        created_on=today(),
        color=design.color,
        heading_font=design.heading_font,
    )
    content = Content("invitation", {"invitation": invitation}, sheet, RenderOptions())
    return InvitationDrawing(content).draw(), invitation_filename(meeting, "pdf")
