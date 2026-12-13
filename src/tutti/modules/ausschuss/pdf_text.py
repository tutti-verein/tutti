# SPDX-License-Identifier: AGPL-3.0-or-later
"""Text of the committee PDF: Markdown to styled runs and word wrapping (#599).

The preparation and the result of an item are Markdown (``markdown_text``). A PDF has no HTML, so
``markdown_blocks`` reads the tokens of the same parser into simple blocks: paragraphs, headings
and list items (with the nesting depth and the bullet), each a list of ``Run`` pieces in regular,
bold or italic. ``wrap_runs`` then breaks such a block into lines of a width; a word wider than the
line is broken letter by letter, so nothing runs over the edge and nothing is cut off.

Inter has no italic cut, so italic text is drawn slanted by the renderer (``pdf_render``).
"""

from dataclasses import dataclass
from typing import NamedTuple

from markdown_it.token import Token

from tutti.labels.render import measuring_font
from tutti.markdown_text import parse_markdown

RGB = tuple[float, float, float]
# Deepest list nesting that is indented further; deeper lists share the last level
MAX_DEPTH = 4


@dataclass(frozen=True)
class Run:
    """A piece of text in one style.

    :param text: The text; may hold spaces.
    :param bold: Bold weight.
    :param italic: Slanted.
    :param color: Colour of the piece, ``None`` for the colour of the line.
    """

    text: str
    bold: bool = False
    italic: bool = False
    color: RGB | None = None


@dataclass(frozen=True)
class TextBlock:
    """A block of Markdown text as the PDF draws it.

    :param kind: ``paragraph``, ``heading`` or ``item``.
    :param runs: The text in pieces of one style each.
    :param depth: Nesting level for lists and quotes, from 0.
    :param bullet: Mark at the first line of a list item (``•`` or ``1.``), empty otherwise.
    """

    kind: str
    runs: tuple[Run, ...]
    depth: int = 0
    bullet: str = ""


class Piece(NamedTuple):
    """A word or space of a wrapped line with its style.

    :param text: The text.
    :param bold: Bold weight.
    :param italic: Slanted.
    :param color: Colour of the piece, ``None`` for the colour of the line.
    :param x: Left edge relative to the start of the line, in points.
    """

    text: str
    bold: bool
    italic: bool
    color: RGB | None
    x: float


def _inline_runs(token: Token, base_bold: bool) -> list[Run]:
    """Reads the children of an ``inline`` token into runs.

    :param token: The inline token.
    :param base_bold: Whether the whole block is bold (a heading).
    :return: The runs; line breaks stay as ``\\n``.
    """
    runs: list[Run] = []
    bold = 0
    italic = 0
    link_target = ""
    link_text = ""
    for child in token.children or []:
        if child.type == "strong_open":
            bold += 1
        elif child.type == "strong_close":
            bold -= 1
        elif child.type == "em_open":
            italic += 1
        elif child.type == "em_close":
            italic -= 1
        elif child.type == "link_open":
            link_target = str(child.attrGet("href") or "")
            link_text = ""
        elif child.type == "link_close":
            # On paper a link is only worth its address: add it when the text differs from it
            if link_target and link_text.strip() != link_target:
                runs.append(Run(f" ({link_target})", base_bold, False))
            link_target = ""
        elif child.type in ("softbreak", "hardbreak"):
            runs.append(Run("\n" if child.type == "hardbreak" else " ", base_bold))
        elif child.type in ("text", "code_inline"):
            if link_target:
                link_text += child.content
            runs.append(Run(child.content, base_bold or bold > 0, italic > 0))
    return runs


def markdown_blocks(text: str | None) -> list[TextBlock]:
    """Reads a Markdown text into blocks the PDF can draw.

    Paragraphs, headings, bullet and numbered lists (nested), block quotes and code blocks are
    kept; horizontal rules and everything else vanish. Raw HTML never arrives here, the parser
    treats it as text.

    :param text: The Markdown source, may be empty.
    :return: The blocks in order, empty for no text.
    """
    blocks: list[TextBlock] = []
    # One entry per open list: ordered or not, and the number of the next item
    lists: list[list[int | bool]] = []
    quote = 0
    pending_bullet = ""
    in_heading = False
    for token in parse_markdown(text):
        if token.type in ("bullet_list_open", "ordered_list_open"):
            lists.append([token.type == "ordered_list_open", int(token.attrGet("start") or 1)])
        elif token.type in ("bullet_list_close", "ordered_list_close"):
            lists.pop()
        elif token.type == "list_item_open":
            ordered, number = lists[-1]
            pending_bullet = f"{number}." if ordered else "•"
            lists[-1][1] = int(number) + 1
        elif token.type in ("heading_open", "heading_close"):
            in_heading = token.type == "heading_open"
        elif token.type == "blockquote_open":
            quote += 1
        elif token.type == "blockquote_close":
            quote -= 1
        elif token.type == "inline":
            heading = in_heading
            runs = _inline_runs(token, heading)
            if not runs:
                continue
            depth = min(len(lists) - 1 + quote, MAX_DEPTH) if lists else min(quote, MAX_DEPTH)
            if lists:
                kind = "item"
                bullet, pending_bullet = pending_bullet, ""
            else:
                kind = "heading" if heading else "paragraph"
                bullet = ""
            blocks.append(TextBlock(kind, tuple(runs), max(depth, 0), bullet))
        elif token.type in ("fence", "code_block"):
            for line in token.content.rstrip("\n").split("\n"):
                blocks.append(TextBlock("paragraph", (Run(line),), min(quote, MAX_DEPTH)))
    return blocks


def _piece_width(text: str, bold: bool, size: float) -> float:
    """Measures a piece of text.

    :param text: The text.
    :param bold: Bold weight.
    :param size: Font size in points.
    :return: Width in points.
    """
    return measuring_font("bold" if bold else "regular").text_length(text, fontsize=size)


def _words(runs: tuple[Run, ...]) -> list[Run]:
    """Splits runs into words and single spaces, keeping each style.

    :param runs: The runs of a block.
    :return: Words and spaces; a hard line break is the word ``\\n``.
    """
    words: list[Run] = []
    for run in runs:
        for part in _split_keep(run.text):
            words.append(Run(part, run.bold, run.italic, run.color))
    return words


def _split_keep(text: str) -> list[str]:
    """Splits a text at spaces and line breaks, keeping them as pieces of their own.

    :param text: The text.
    :return: Words, single spaces and ``\\n``.
    """
    parts: list[str] = []
    word = ""
    for char in text:
        if char in " \t\n":
            if word:
                parts.append(word)
                word = ""
            parts.append("\n" if char == "\n" else " ")
        else:
            word += char
    if word:
        parts.append(word)
    return parts


def wrap_runs(runs: tuple[Run, ...], size: float, width: float) -> list[list[Piece]]:
    """Breaks styled text into lines of at most a width.

    Lines break at spaces; a hard line break (``\\n``) starts a new line. A word wider than the
    width is broken letter by letter. Spaces at the start and end of a line are dropped.

    :param runs: The text in pieces of one style each.
    :param size: Font size in points.
    :param width: Available width in points.
    :return: The lines, each a list of pieces with their left edge; an empty text gives no line.
    """
    lines: list[list[Piece]] = []
    current: list[Piece] = []
    x = 0.0

    def flush() -> None:
        nonlocal current, x
        while current and current[-1].text == " ":
            current.pop()
        if current:
            lines.append(current)
        current, x = [], 0.0

    for word in _words(runs):
        if word.text == "\n":
            flush()
            continue
        if word.text == " ":
            if current:
                space = _piece_width(" ", word.bold, size)
                current.append(Piece(" ", word.bold, word.italic, word.color, x))
                x += space
            continue
        length = _piece_width(word.text, word.bold, size)
        if x + length > width and current:
            flush()
        if length <= width:
            current.append(Piece(word.text, word.bold, word.italic, word.color, x))
            x += length
            continue
        # A word wider than the line: letter by letter, as many as fit on each line
        chunk = ""
        for char in word.text:
            if chunk and _piece_width(chunk + char, word.bold, size) > width - x:
                current.append(Piece(chunk, word.bold, word.italic, word.color, x))
                flush()
                chunk = ""
            chunk += char
        if chunk:
            current.append(Piece(chunk, word.bold, word.italic, word.color, x))
            x += _piece_width(chunk, word.bold, size)
    flush()
    return lines
