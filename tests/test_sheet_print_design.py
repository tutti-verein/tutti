# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the print design of the loan sheets: heading font, primary colour and logo place.

The slip (``render_slip``), the receipt (``render_receipt``) and the combined slip
(``render_statement``) draw the head with the heading font of the group, the title in its primary
colour and the logo at the top right. Without a font, or with one PyMuPDF rejects, Inter bold is
used. ``build_slip`` takes colour and font from the group. Groups and people are invented
(Stadtkapelle Beispielstadt).
"""

import io
from dataclasses import replace

import pymupdf
import pytest
from PIL import Image
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_score_set, make_user
from tests.test_loan_slip import make_slip, put_loan
from tests.test_loan_statement import StatementLine, StatementSection
from tests.test_return_receipt import make_receipt
from tutti.access import load_group_context
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.labels.render import font_buffer
from tutti.loans import slip_render
from tutti.loans.receipt_render import render_receipt
from tutti.loans.slip import SlipLine, SlipTerms, build_slip
from tutti.loans.slip_render import LOGO_MAX_WIDTH, MARGIN, PAGE_WIDTH, render_slip
from tutti.loans.statement import Statement
from tutti.loans.statement_render import render_statement
from tutti.models import Role
from tutti.print_design import HEADING_FONT

WINE = "#7a1f3d"
WINE_RGB = (0x7A / 255, 0x1F / 255, 0x3D / 255)
WINE_INT = 0x7A1F3D


def png_logo() -> bytes:
    """Draws a tiny synthetic PNG to stand in for a group logo.

    :return: The PNG file.
    """
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), False)
    pixmap.set_rect(pixmap.irect, (200, 30, 30))
    return pixmap.tobytes("png")


def one_line() -> tuple[SlipLine, ...]:
    """Gives a slip line to draw.

    :return: One line.
    """
    return (SlipLine("Böhmischer Traum", "gut", None),)


def spans(data: bytes) -> list[dict]:
    """Collects the text spans of the first page.

    :param data: The PDF file.
    :return: The spans with text, colour and font.
    """
    with pymupdf.open(stream=data, filetype="pdf") as document:
        blocks = document[0].get_text("dict")["blocks"]
    return [s for b in blocks for line in b.get("lines", []) for s in line["spans"]]


def title_span(data: bytes, title: str) -> dict:
    """Finds the span of a title.

    :param data: The PDF file.
    :param title: Text of the title.
    :return: The span.
    """
    found = [s for s in spans(data) if s["text"].strip() == title]
    assert found, f"{title} not on the page"
    return found[0]


def statement(**extra: object) -> Statement:
    """Builds a combined slip without database.

    :param extra: Fields to set, like ``color``.
    :return: The statement.
    """
    lines = (StatementLine("Tuba", "", None, "gut", None),)
    return Statement(
        group_name="Stadtkapelle Beispielstadt",
        logo=None,
        recipient="Erika Muster",
        contact="",
        created_on=make_slip(()).created_on,
        sections=(StatementSection("Gegenstand", "Gegenstände", lines),),
        **extra,  # type: ignore[arg-type]
    )


def test_slip_embeds_the_heading_font_and_colours_the_title() -> None:
    """A slip with a heading font embeds ``nw-heading`` and prints the title in colour."""
    slip = replace(make_slip(one_line()), heading_font=font_buffer("bold"), color=WINE_RGB)
    data = render_slip(slip)
    with pymupdf.open(stream=data, filetype="pdf") as document:
        names = [font[4] for font in document[0].get_fonts()]
    assert HEADING_FONT in names
    title = title_span(data, slip.title)
    assert title["color"] == WINE_INT


def test_slip_without_a_heading_font_uses_inter_and_still_colours_the_title() -> None:
    """Without a heading font no ``nw-heading`` is embedded and the title keeps the colour."""
    slip = replace(make_slip(one_line()), color=WINE_RGB)
    data = render_slip(slip)
    with pymupdf.open(stream=data, filetype="pdf") as document:
        names = [font[4] for font in document[0].get_fonts()]
    assert HEADING_FONT not in names
    assert title_span(data, slip.title)["color"] == WINE_INT


def test_slip_with_a_rejected_heading_font_falls_back_to_inter() -> None:
    """Bytes that are no font give a valid PDF with a readable title and no exception."""
    slip = replace(make_slip(one_line()), heading_font=b"not a font", color=WINE_RGB)
    data = render_slip(slip)
    assert data.startswith(b"%PDF")
    text = "\n".join(s["text"] for s in spans(data))
    assert "Leihschein" in text and "Stadtkapelle Beispielstadt" in text
    with pymupdf.open(stream=data, filetype="pdf") as document:
        assert HEADING_FONT not in [font[4] for font in document[0].get_fonts()]


def test_slip_logo_stands_at_the_top_right() -> None:
    """The logo box starts right of the page middle and ends at the right margin."""
    data = render_slip(replace(make_slip(one_line()), logo=png_logo()))
    with pymupdf.open(stream=data, filetype="pdf") as document:
        rects = [info["bbox"] for info in document[0].get_image_info()]
    assert rects
    x0, y0, x1, _y1 = rects[0]
    assert x0 > PAGE_WIDTH / 2
    assert x1 < PAGE_WIDTH
    assert y0 < 100


def test_receipt_title_has_the_colour() -> None:
    """The Rücknahmebeleg prints its title in the primary colour of the group."""
    receipt = replace(make_receipt(), color=WINE_RGB, heading_font=font_buffer("bold"))
    data = render_receipt(receipt)
    assert title_span(data, receipt.title)["color"] == WINE_INT


def test_statement_title_has_the_colour() -> None:
    """The combined slip prints its title in the primary colour of the group."""
    sheet = statement(color=WINE_RGB, heading_font=font_buffer("bold"))
    data = render_statement(sheet)
    assert title_span(data, sheet.title)["color"] == WINE_INT


def test_build_slip_takes_the_colour_of_the_group_and_no_font_without_one(
    db_session: Session, settings: Settings
) -> None:
    """``build_slip`` carries ``print_primary_color`` as RGB and no heading font without a file."""
    group = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    group.print_primary_color = WINE
    user = make_user(db_session, "Iris Beispiel")
    add_member(db_session, group, user, Role.EDITOR)
    db_session.commit()
    loan = put_loan(db_session, group, make_score_set(db_session, group).id)
    ctx = load_group_context(group.slug, user, db_session)

    slip = build_slip(db_session, ctx, file_store(settings), loan.id, settings.base_url)

    assert slip.color == WINE_RGB
    assert slip.heading_font is None


def test_slip_renders_with_the_title_when_embedding_the_heading_font_always_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If the heading font cannot be embedded the PDF still exists, without ``nw-heading``."""
    monkeypatch.setattr(slip_render, "embed_heading_font", lambda page, buffer: False)
    slip = replace(make_slip(one_line()), heading_font=font_buffer("bold"), color=WINE_RGB)

    data = render_slip(slip)

    assert data.startswith(b"%PDF")
    with pymupdf.open(stream=data, filetype="pdf") as document:
        for page in document:
            assert HEADING_FONT not in [font[4] for font in page.get_fonts()]
    assert title_span(data, slip.title)["color"] == WINE_INT


def test_multi_page_slip_survives_embedding_the_heading_font_failing_after_page_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Embedding works on page 1 and fails later: no exception, page 1 keeps the title font."""
    real = slip_render.embed_heading_font
    calls: list[int] = []

    def first_time_only(page: pymupdf.Page, buffer: bytes) -> bool:
        """Embeds the font for the first page only."""
        calls.append(1)
        return real(page, buffer) if len(calls) == 1 else False

    monkeypatch.setattr(slip_render, "embed_heading_font", first_time_only)
    terms = (SlipTerms("Instrumente", "Nach dem Spielen trocknen und sauber halten. " * 400),)
    slip = replace(
        make_slip(one_line()), heading_font=font_buffer("bold"), color=WINE_RGB, terms=terms
    )

    data = render_slip(slip)

    assert len(calls) >= 2
    with pymupdf.open(stream=data, filetype="pdf") as document:
        assert document.page_count > 1
        assert HEADING_FONT in [font[4] for font in document[0].get_fonts()]
    assert title_span(data, slip.title)["color"] == WINE_INT


def test_wide_logo_and_long_names_keep_the_head_apart() -> None:
    """A 400x20 logo ends at the right margin within its maximum width, the text stops before it."""
    buffer = io.BytesIO()
    Image.new("RGB", (400, 20), (200, 30, 30)).save(buffer, format="PNG")
    name = "Stadtkapelle Beispielstadt und Umgebung " * 6
    title = "Leihschein für sehr viele wertvolle Gegenstände " * 4
    slip = replace(make_slip(one_line()), logo=buffer.getvalue(), group_name=name, title=title)

    data = render_slip(slip)

    with pymupdf.open(stream=data, filetype="pdf") as document:
        page = document[0]
        infos = page.get_image_info()
        blocks = page.get_text("dict")["blocks"]
    assert infos
    x0, _y0, x1, _y1 = infos[0]["bbox"]
    assert x1 == pytest.approx(PAGE_WIDTH - MARGIN, abs=1)
    assert x1 - x0 <= LOGO_MAX_WIDTH + 1
    head = [
        s
        for b in blocks
        for line in b.get("lines", [])
        for s in line["spans"]
        if s["bbox"][1] < 115 and s["text"].strip().startswith(("Stadtkapelle", "Leihschein für"))
    ]
    assert len(head) == 2  # name and title; the footer below the head is left out
    assert all(s["bbox"][2] < x0 for s in head)
