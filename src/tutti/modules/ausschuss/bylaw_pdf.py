# SPDX-License-Identifier: AGPL-3.0-or-later
"""PDF of a version of a regulation and of the comparison of two versions (#752, part 3).

Both are drawn in the print design of the group with the letterhead, the page writer and the
footer of the committee PDF (``pdf_render.Drawing``, #599); this file adds what a regulation needs:

- the version: title, name of the version and its facts (status, adopted on and by, in force from),
  then every section as ``§ n heading`` with its paragraphs, numbered in the left column and
  written from the Markdown source (paragraphs, lists, bold and italic). A draft or adopted version
  carries the watermark "Entwurf", a superseded one "Abgelöst" and a note that it no longer
  applies.
- the comparison, meant as an attachment of the invitation to the general assembly: per section
  what was added, changed, removed or moved; in changed paragraphs the words added are bold and
  green, the words removed red and slanted (the legend says so, colour is never the only mark:
  the kind of change stands in words next to each section and paragraph).

The functions answer with the file; who may see which version is decided by ``bylaw_read`` before
they are called, they never load a version themselves.
"""

import re
from collections.abc import Callable
from dataclasses import replace

from fastapi import Request, Response
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.config import Settings, get_settings
from tutti.filestore import content_disposition, file_store
from tutti.i18n import _
from tutti.i18n import format_day as localized_day
from tutti.loans.slip_render import CONTENT_WIDTH, GREY, MARGIN, draw_footers, draw_head
from tutti.models import BylawStatus, CommitteeBylaw, CommitteeBylawVersion
from tutti.modules.ausschuss import bylaws
from tutti.modules.ausschuss.bylaw_read import CHANGE_LABELS, DiffOp, DiffPiece, spaced, word_diff
from tutti.modules.ausschuss.bylaws import Change, ParagraphChange, SectionChange, SectionView
from tutti.modules.ausschuss.pdf_render import (
    BODY,
    LEADING,
    NUMBER_WIDTH,
    TITLE_SIZE,
    Content,
    Drawing,
    PdfSheet,
    RenderOptions,
)
from tutti.modules.ausschuss.pdf_text import RGB, Run
from tutti.print_design import BLACK, load_print_design
from tutti.ratelimit import enforce

# Font size of the heading of a section
SECTION_SIZE = 11.5
# Colours of the comparison: words added and words removed
ADDED_RGB: RGB = (0.07, 0.45, 0.2)
REMOVED_RGB: RGB = (0.7, 0.1, 0.1)
# Characters a file name keeps
_FILENAME_UNSAFE = re.compile(r"[^0-9A-Za-z]+")


def _filename(bylaw: CommitteeBylaw, *parts: str | None) -> str:
    """Builds a plain ASCII file name.

    :param bylaw: The regulation, its title starts the name.
    :param parts: Further parts such as the name of the version; empty ones are left out.
    :return: ``Satzung_Fassung_2027.pdf``.
    """
    words = [_FILENAME_UNSAFE.sub("_", each).strip("_") for each in (bylaw.title, *parts) if each]
    return "_".join(each for each in words if each) + ".pdf"


def _version_name(version: CommitteeBylawVersion) -> str:
    """Names a version for a heading.

    :param version: The version.
    :return: Its name, or the day it came in force, or a generic word.
    """
    if version.label:
        return version.label
    if version.in_force_from:
        return _("Fassung vom {day}").format(day=localized_day(version.in_force_from))
    return _("Fassung ohne Namen")


class BylawDrawing(Drawing):
    """Draws a version or a comparison of regulations on the pages of the committee PDF."""

    def __init__(self, content: Content, status: BylawStatus | None) -> None:
        """Starts the first page.

        :param content: Sheet and options; the document is not used.
        :param status: Status of the version drawn, decides the watermark; ``None`` for none.
        """
        super().__init__(content)
        self.status = status

    def watermark_text(self) -> str:
        """Names the watermark: drafts and adopted versions are no text in force yet.

        :return: ``Abgelöst`` for a superseded version, else ``Entwurf``.
        """
        return _("Abgelöst") if self.status == BylawStatus.SUPERSEDED else _("Entwurf")

    # --- Pieces -----------------------------------------------------------------------------

    def title_block(self, title: str) -> None:
        """Draws the letterhead and the title of the document.

        :param title: Name of the version or of the comparison.
        """
        draw_head(self.writer, self.content.sheet)
        self.writer.y += TITLE_SIZE
        self.paragraph((Run(title, True),), MARGIN, CONTENT_WIDTH, TITLE_SIZE, BLACK)
        self.writer.y += 6

    def version_facts(self, version: CommitteeBylawVersion, label: str = "") -> None:
        """Writes the facts of a version.

        :param version: The version.
        :param label: Label of the first fact; the status label stays when empty.
        """
        statuses = {
            BylawStatus.DRAFT: _("Entwurf"),
            BylawStatus.ADOPTED: _("Beschlossen"),
            BylawStatus.IN_FORCE: _("In Kraft"),
            BylawStatus.SUPERSEDED: _("Abgelöst"),
        }
        self.fact(label or _("Status"), statuses[version.status])
        if version.adopted_on:
            self.fact(_("Beschlossen am"), localized_day(version.adopted_on))
        self.fact(_("Beschlossen von"), version.adopted_by or "")
        if version.in_force_from:
            self.fact(_("In Kraft ab"), localized_day(version.in_force_from))

    def section_line(self, number: str, runs: tuple[Run, ...], tag: str = "") -> None:
        """Writes the heading line of a section.

        :param number: Number of the section.
        :param runs: The heading in styled pieces.
        :param tag: Kind of change in words (comparison only).
        """
        self.writer.ensure(SECTION_SIZE * LEADING * 4)
        self.gap(SECTION_SIZE * 1.2)
        lead = Run(f"§ {number} ", True, False, self.accent)
        tail = (Run(f"  [{tag}]", False, False, GREY),) if tag else ()
        self.paragraph(
            (lead, *runs, *tail), MARGIN, CONTENT_WIDTH, SECTION_SIZE, self.accent, keep=3
        )
        self.writer.y += 2

    def numbered(self, number: str | None, write: Callable[[float, float], None]) -> None:
        """Writes a paragraph with its number in the left column.

        :param number: Number of the paragraph, ``None`` without one.
        :param write: Callable that draws the text at the given left edge and width.
        """
        self.writer.ensure(BODY * LEADING * 3)
        if number:
            top = self.writer.y
            self.writer.y = top + BODY * LEADING
            self.writer.text(MARGIN, f"({number})", "regular", BODY, NUMBER_WIDTH - 4, GREY)
            self.writer.y = top
        write(MARGIN + NUMBER_WIDTH, CONTENT_WIDTH - NUMBER_WIDTH)

    # --- A version --------------------------------------------------------------------------

    def draw_version(self, version: CommitteeBylawVersion, outline: list[SectionView]) -> bytes:
        """Draws a version.

        :param version: The version.
        :param outline: Its sections.
        :return: The PDF file.
        """
        self.title_block(_version_name(version))
        self.version_facts(version)
        if version.status == BylawStatus.SUPERSEDED:
            self.fact(_("Hinweis"), _("Diese Fassung gilt nicht mehr."), REMOVED_RGB, True)
        elif version.status != BylawStatus.IN_FORCE:
            self.fact(_("Hinweis"), _("Diese Fassung gilt noch nicht."), REMOVED_RGB, True)
        for section in outline:
            self.section_line(section.number, (Run(section.heading or "", True),))
            for paragraph in section.paragraphs:
                self.numbered(
                    paragraph.number,
                    lambda x, width, text=paragraph.text: self.text_blocks(text, x, width),
                )
        return self.finish(version.status != BylawStatus.IN_FORCE)

    # --- A comparison -----------------------------------------------------------------------

    @staticmethod
    def runs_of(pieces: list[DiffPiece]) -> tuple[Run, ...]:
        """Turns a word diff into styled pieces.

        :param pieces: The diff.
        :return: Words added bold and green, words removed slanted and red.
        """
        return tuple(
            Run(piece.text, piece.op == DiffOp.ADDED, piece.op == DiffOp.REMOVED, colour)
            if (colour := {DiffOp.ADDED: ADDED_RGB, DiffOp.REMOVED: REMOVED_RGB}.get(piece.op))
            else Run(piece.text)
            for piece in spaced(pieces)
        )

    def draw_compare(
        self,
        earlier: CommitteeBylawVersion,
        later: CommitteeBylawVersion,
        changes: list[SectionChange],
    ) -> bytes:
        """Draws the comparison of two versions.

        :param earlier: The earlier version.
        :param later: The later version.
        :param changes: What ``bylaws.compare`` found; unchanged sections are left out.
        :return: The PDF file.
        """
        self.title_block(_("Vergleich der Fassungen"))
        self.fact(_("Bisher"), _version_name(earlier))
        self.fact(_("Neu"), _version_name(later))
        if later.adopted_on:
            self.fact(_("Beschlossen am"), localized_day(later.adopted_on))
        self.fact(_("Beschlossen von"), later.adopted_by or "")
        self.fact(
            _("Zeichen"),
            _("Neue Wörter sind fett und grün, entfallene rot und schräg."),
        )
        shown = [each for each in changes if each.change != Change.UNCHANGED]
        if not shown:
            self.writer.y += 10
            self.paragraph(
                (Run(_("Die beiden Fassungen sind gleich."), True),), MARGIN, CONTENT_WIDTH
            )
        for section in shown:
            heading = word_diff(section.heading_before, section.heading_after)
            if section.change == Change.MOVED:
                heading = word_diff(section.heading_after, section.heading_after)
            self.section_line(
                section.number,
                tuple(replace(run, bold=True) for run in self.runs_of(heading)),
                str(CHANGE_LABELS[section.change]),
            )
            for paragraph in section.paragraphs:
                if paragraph.change == Change.UNCHANGED:
                    continue
                self.numbered(
                    paragraph.number,
                    lambda x, width, entry=paragraph: self.changed_text(entry, x, width),
                )
        return self.finish(later.status != BylawStatus.IN_FORCE)

    def changed_text(self, entry: ParagraphChange, x: float, width: float) -> None:
        """Writes one changed paragraph with the kind of change in front.

        :param entry: The change of the paragraph.
        :param x: Left edge.
        :param width: Available width.
        """
        pieces = word_diff(entry.before, entry.after)
        if entry.change == Change.MOVED:
            pieces = word_diff(entry.after, entry.after)
        tag = Run(f"[{CHANGE_LABELS[entry.change]}] ", False, False, GREY)
        self.paragraph((tag, *self.runs_of(pieces)), x, width, BODY, BLACK, keep=2)
        self.writer.y += BODY * 0.5

    # --- The file ---------------------------------------------------------------------------

    def finish(self, watermark: bool) -> bytes:
        """Adds the footers and the watermark and returns the file.

        :param watermark: Whether the pages carry the watermark.
        :return: The PDF file.
        """
        draw_footers(self.document, self.content.sheet)
        if watermark:
            self.watermark()
        self.document.set_metadata({"title": self.content.sheet.title})
        data = self.document.tobytes(garbage=3, deflate=True)
        self.document.close()
        return data


def _sheet(db: Session, ctx: GroupContext, title: str, settings: Settings | None) -> PdfSheet:
    """Builds the letterhead data of a sheet.

    :param db: Database session (unused, the design comes from the file store).
    :param ctx: Group context of the caller.
    :param title: Title of the sheet.
    :param settings: Settings naming the file store; the process settings without.
    :return: Head and footer data in the print design of the group.
    """
    design = load_print_design(file_store(settings or get_settings()), ctx.group)
    return PdfSheet(
        title=title,
        group_name=ctx.group.name,
        logo=design.logo,
        created_on=today(),
        color=design.color,
        heading_font=design.heading_font,
    )


def version_pdf(
    db: Session,
    ctx: GroupContext,
    bylaw: CommitteeBylaw,
    version: CommitteeBylawVersion,
    settings: Settings | None = None,
) -> tuple[bytes, str]:
    """Draws one version of a regulation.

    :param db: Database session.
    :param ctx: Group context of the caller.
    :param bylaw: The regulation.
    :param version: A version the caller may see (``bylaw_read.readable_version``).
    :param settings: Settings naming the file store; the process settings without.
    :return: The PDF bytes and the file name.
    """
    content = Content("bylaw", {}, _sheet(db, ctx, bylaw.title, settings), RenderOptions())
    data = BylawDrawing(content, version.status).draw_version(
        version, bylaws.outline_of(db, version)
    )
    return data, _filename(bylaw, _version_name(version))


def compare_pdf(
    db: Session,
    ctx: GroupContext,
    bylaw: CommitteeBylaw,
    earlier: CommitteeBylawVersion,
    later: CommitteeBylawVersion,
    settings: Settings | None = None,
) -> tuple[bytes, str]:
    """Draws the comparison of two versions of a regulation.

    :param db: Database session.
    :param ctx: Group context of the caller.
    :param bylaw: The regulation.
    :param earlier: The earlier version, one the caller may see.
    :param later: The later version, one the caller may see.
    :param settings: Settings naming the file store; the process settings without.
    :return: The PDF bytes and the file name.
    """
    changes = bylaws.compare(bylaws.outline_of(db, earlier), bylaws.outline_of(db, later))
    sheet = _sheet(db, ctx, bylaw.title, settings)
    data = BylawDrawing(Content("bylaw", {}, sheet, RenderOptions()), later.status).draw_compare(
        earlier, later, changes
    )
    return data, _filename(bylaw, _("Vergleich"), _version_name(earlier), _version_name(later))


def pdf_answer(request: Request, ctx: GroupContext, data: bytes, filename: str) -> Response:
    """Wraps a drawn PDF in the answer of a page or API route.

    :param request: Current request, for the rate limit.
    :param ctx: Group context of the caller.
    :param data: The PDF file.
    :param filename: Name of the file.
    :return: The PDF, shown in the browser and never cached.
    """
    return Response(
        data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": content_disposition("inline", filename),
            "Cache-Control": "private, no-store",
        },
    )


def draw_version_answer(
    request: Request,
    db: Session,
    ctx: GroupContext,
    bylaw: CommitteeBylaw,
    version: CommitteeBylawVersion,
) -> Response:
    """Draws a version and answers with it, within the limit of the committee PDFs.

    :param request: Current request.
    :param db: Database session.
    :param ctx: Group context of the caller.
    :param bylaw: The regulation.
    :param version: A version the caller may see.
    :return: The PDF.
    :raises HTTPException: 429 above the limit.
    """
    enforce(request, "committee_pdf", str(ctx.user.id))
    data, filename = version_pdf(db, ctx, bylaw, version, request.app.state.settings)
    return pdf_answer(request, ctx, data, filename)


def draw_compare_answer(
    request: Request,
    db: Session,
    ctx: GroupContext,
    bylaw: CommitteeBylaw,
    earlier: CommitteeBylawVersion,
    later: CommitteeBylawVersion,
) -> Response:
    """Draws a comparison and answers with it, within the limit of the committee PDFs.

    :param request: Current request.
    :param db: Database session.
    :param ctx: Group context of the caller.
    :param bylaw: The regulation.
    :param earlier: The earlier version, one the caller may see.
    :param later: The later version, one the caller may see.
    :return: The PDF.
    :raises HTTPException: 429 above the limit.
    """
    enforce(request, "committee_pdf", str(ctx.user.id))
    data, filename = compare_pdf(db, ctx, bylaw, earlier, later, request.app.state.settings)
    return pdf_answer(request, ctx, data, filename)
