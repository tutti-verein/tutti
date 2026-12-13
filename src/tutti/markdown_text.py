# SPDX-License-Identifier: AGPL-3.0-or-later
"""Markdown rendering for free texts such as the preparation of an agenda item (#594).

The API delivers the Markdown source (#592), pages render it with the ``markdown`` Jinja filter.
Raw HTML in the source is escaped, images are off and only http, https and mailto links survive,
so a text can never inject markup or scripts.
"""

import re
from collections.abc import Callable, Sequence
from urllib.parse import urlsplit

from jinja2 import Undefined
from markdown_it import MarkdownIt
from markdown_it.renderer import RendererHTML
from markdown_it.rules_core import StateCore
from markdown_it.token import Token
from markdown_it.utils import EnvType, OptionsDict
from markupsafe import Markup, escape

# Splits a plain text into pieces: the text and, for a piece that became a link, its target. A
# module hands one in to make references in texts clickable (e.g. "§ 8" of the regulations, #752)
# while this file stays free of module logic.
TextLinker = Callable[[str], Sequence[tuple[str, str | None]]]
# Key of the linker in the ``env`` of a render
_LINKER_KEY = "text_linker"
ALLOWED_SCHEMES = frozenset({"http", "https", "mailto"})
WEB_SCHEMES = frozenset({"http", "https"})


def link_has_scheme(url: str, schemes: frozenset[str]) -> bool:
    """Say whether a link target uses one of the given schemes (shared by all link checks).

    :param url: the link to check.
    :param schemes: allowed schemes in lower case.
    :return: True when the scheme is one of them, False otherwise including relative targets.
    """
    return urlsplit(url.strip()).scheme.lower() in schemes


def is_web_link(url: str) -> bool:
    """Say whether a link target is an absolute http or https address.

    :param url: the link to check.
    :return: True for http and https links with a host, False for everything else.
    """
    return link_has_scheme(url, WEB_SCHEMES) and bool(urlsplit(url.strip()).netloc)


def _is_allowed_link(url: str) -> bool:
    """Say whether a link target uses one of the allowed schemes.

    :param url: the (already normalised) target of a link.
    :return: True for http, https and mailto, False for everything else including relative targets.
    """
    return link_has_scheme(url, ALLOWED_SCHEMES)


def _render_link_open(
    self: RendererHTML, tokens: list[Token], idx: int, options: OptionsDict, env: EnvType
) -> str:
    """Render an opening link tag with ``rel="noopener nofollow"`` (markdown-it render rule)."""
    tokens[idx].attrSet("rel", "noopener nofollow")
    return self.renderToken(tokens, idx, options, env)


def _linked_tokens(content: str, linker: TextLinker) -> list[Token] | None:
    """Splits the text of one token into text and link tokens.

    :param content: Text of a ``text`` token outside of links.
    :param linker: Tells which pieces are links.
    :return: The tokens that replace it, ``None`` when the text holds no link.
    """
    pieces = linker(content)
    if not any(target for _text, target in pieces):
        return None
    tokens: list[Token] = []
    for text, target in pieces:
        if target is None:
            tokens.append(Token("text", "", 0, content=text))
            continue
        opening = Token("link_open", "a", 1, attrs={"href": target})
        opening.markup = "reference"
        tokens.append(opening)
        tokens.append(Token("text", "", 0, content=text))
        tokens.append(Token("link_close", "a", -1))
    return tokens


def _link_references(state: StateCore) -> None:
    """Core rule: turns the references a ``TextLinker`` finds into links (after parsing).

    Only plain text is touched: text inside a link or in code stays as written. Without a linker
    in the env the rule does nothing.

    :param state: State of the parse, its env may hold the linker.
    """
    linker = state.env.get(_LINKER_KEY)
    if linker is None:
        return
    for block in state.tokens:
        if block.type != "inline" or not block.children:
            continue
        depth = 0
        children: list[Token] = []
        for token in block.children:
            if token.type == "link_open":
                depth += 1
            elif token.type == "link_close":
                depth -= 1
            replacement = (
                _linked_tokens(token.content, linker)
                if token.type == "text" and depth == 0
                else None
            )
            children.extend(replacement if replacement is not None else [token])
        block.children = children


def _build_parser() -> MarkdownIt:
    """Build the parser: CommonMark, no HTML, no linkify, no tables, no images, checked links.

    :return: the configured parser.
    """
    parser = MarkdownIt("commonmark", {"html": False, "linkify": False})
    parser.disable("table")
    parser.disable("image")
    parser.validateLink = _is_allowed_link
    parser.add_render_rule("link_open", _render_link_open)
    parser.core.ruler.push("link_references", _link_references)
    return parser


_PARSER = _build_parser()


def render_markdown(text: str | None, linker: TextLinker | None = None) -> Markup:
    """Render Markdown to safe HTML.

    :param text: the Markdown source, may be empty or None.
    :param linker: makes references in the plain text clickable (#752); the targets come from the
        caller and are never taken from the text. ``None`` leaves every text as written.
    :return: markup that can be output without further escaping.
    """
    if not text:
        return Markup("")
    return Markup(_PARSER.render(text, {_LINKER_KEY: linker} if linker else {}))


def render_linked_text(text: str | None, linker: TextLinker | None = None) -> Markup:
    """Escape a plain text and make the references in it clickable.

    :param text: plain text such as the wording of a decision, may be empty or None.
    :param linker: see ``render_markdown``; ``None`` just escapes.
    :return: markup that can be output without further escaping.
    """
    if not text:
        return Markup("")
    if linker is None:
        return Markup(escape(text))
    parts = []
    for piece, target in linker(text):
        if target is None:
            parts.append(escape(piece))
        else:
            parts.append(
                Markup('<a href="{}" rel="noopener nofollow">{}</a>').format(target, piece)
            )
    return Markup("").join(parts)


def text_linker(links: object, day: object) -> TextLinker | None:
    """Gets the linker a page offers for a day, for templates (global ``text_linker``).

    :param links: object a route put in the context with a ``linker_for(day)`` method, or anything
        else (e.g. undefined in a partial that has none).
    :param day: the day the references are read at; ``None`` means today.
    :return: the linker, ``None`` when the page offers none or the reader may not follow links.
    """
    if isinstance(links, Undefined):
        return None
    finder = getattr(links, "linker_for", None)
    return finder(None if isinstance(day, Undefined) else day) if callable(finder) else None


def parse_markdown(text: str | None) -> list[Token]:
    """Parse Markdown into tokens for renderers other than HTML (the PDF of the committee, #599).

    The same parser as ``render_markdown``: raw HTML is plain text, images and tables are off.

    :param text: the Markdown source, may be empty or None.
    :return: the block tokens, empty for no text.
    """
    if not text:
        return []
    return _PARSER.parse(text)


# Markdown of a short text that is shown as plain text; only the syntax goes, never the words: a
# list, heading or quote sign at the start of a line becomes a separator (" · "), pairs of
# emphasis and code lose their signs, a link keeps its text. A lone ">", "_" or "|" in the
# middle of a sentence stays ("Beitrag > 50 €", "a_b").
_LINE_SIGN = re.compile(r"(?m)^\s*(?:[-+*]|\d+[.)]|#{1,6}|>)\s+")
_EMPHASIS = (
    re.compile(r"(?<![\w*])\*\*(?=\S)(.+?)(?<=\S)\*\*(?![\w*])", re.DOTALL),
    re.compile(r"(?<![\w_])__(?=\S)(.+?)(?<=\S)__(?![\w_])", re.DOTALL),
    re.compile(r"(?<![\w*])\*(?=\S)(.+?)(?<=\S)\*(?![\w*])", re.DOTALL),
    re.compile(r"(?<![\w_])_(?=\S)(.+?)(?<=\S)_(?![\w_])", re.DOTALL),
    re.compile(r"`([^`]+)`"),
)
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)\s]*\)")
_BLANKS = re.compile(r"\s+")


def _separator(match: re.Match[str]) -> str:
    """Give what replaces a list, heading or quote sign at the start of a line.

    :param match: the sign with the blanks around it.
    :return: nothing at the start of the text, else a separator between the lines.
    """
    before = match.string[: match.start()]
    return " · " if before.strip() else ""


def plain_text(text: str) -> str:
    """Turn Markdown source into plain text for a short excerpt, line by line, words untouched.

    :param text: the Markdown source, e.g. a note or the headline of a search hit.
    :return: the text without the syntax of Markdown, blanks collapsed to one (a blank may remain at
        either end).
    """
    text = _LINE_SIGN.sub(_separator, text)
    text = _LINK.sub(r"\1", text)
    for pattern in _EMPHASIS:
        text = pattern.sub(r"\1", text)
    return _BLANKS.sub(" ", text)
