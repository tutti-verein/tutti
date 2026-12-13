# SPDX-License-Identifier: AGPL-3.0-or-later
"""Turns an uploaded SVG logo into a small PNG for printed PDFs (#681).

An SVG logo is uploaded without a check and the browser shows it sandboxed, but PyMuPDF (MuPDF)
resolves references of an SVG itself: an ``<image href>`` may name a local file or a URL. So the
SVG is never handed to MuPDF as uploaded. ``sanitize_svg`` parses it with ``defusedxml`` (a
``<!DOCTYPE>`` line is allowed, as Illustrator and Affinity write one, but no entity declarations
and no external DTD; expat never loads it), removes everything active (scripts,
``foreignObject``, animations, event attributes) and every reference that does not stay inside
the document (only ``#fragment`` survives, also inside CSS ``url()``; ``data:`` URIs are dropped,
so embedded raster images and nested documents are left out of the print logo, a vector logo needs
neither). The size is bounded too: few elements, few ``<use>``, and no reference whose target
multiplies again (nested ``<use>`` or patterns would draw exponentially often).
``rasterize_svg`` draws the cleaned SVG with a capped edge length, so the result is bounded in
pixels, never in the uploaded size alone.

Any problem raises ``UnprintableSvg``; the caller prints without a logo and tells the user.
"""

import re
import xml.etree.ElementTree as ET  # noqa: S405 - only used to build and write, parsing is defusedxml

import pymupdf
from defusedxml import ElementTree as SafeET
from defusedxml.common import DefusedXmlException

SVG_NAMESPACE = "http://www.w3.org/2000/svg"
XLINK_NAMESPACE = "http://www.w3.org/1999/xlink"
# Elements that run code, embed other documents or change attributes (animations could set an href)
FORBIDDEN_ELEMENTS = frozenset(
    {
        "script",
        "foreignobject",
        "iframe",
        "embed",
        "object",
        "audio",
        "video",
        "animate",
        "set",
        "animatetransform",
        "animatemotion",
        "handler",
        "listener",
    }
)
# Most pixels MuPDF may be asked to draw on the long edge, however large the SVG claims to be
MAX_EDGE = 2000
# Most elements of an SVG logo and most ``<use>`` among them; a logo is far below both
MAX_ELEMENTS = 5000
MAX_USES = 200
# Most elements MuPDF may draw in total, counting every reference's target subtree each time
MAX_DRAWN = 20000
# Elements that draw their content again for every reference to them
MULTIPLYING_TARGETS = frozenset({"pattern", "mask", "clippath", "marker", "filter"})
CSS_URL_REFERENCE = re.compile(r"""url\(\s*['"]?\s*#([^'")\s]+)""", re.IGNORECASE)
# A reference in CSS that leaves the document: ``url(...)`` not pointing to a fragment
CSS_EXTERNAL_URL = re.compile(r"""url\(\s*(?!['"]?\s*#)[^)]*\)""", re.IGNORECASE)
CSS_IMPORT = re.compile(r"@import[^;]*;?", re.IGNORECASE)
CSS_FONT_FACE = re.compile(r"@font-face\s*\{[^}]*\}", re.IGNORECASE)


class UnprintableSvg(Exception):
    """Raised when an SVG is unsafe or cannot be drawn; the logo is then left off printed sheets."""


def local_name(name: str) -> str:
    """Strips the namespace of an element or attribute name.

    :param name: Name like ``{http://www.w3.org/2000/svg}image`` or ``href``.
    :return: The name in lower case without namespace.
    """
    return name.rsplit("}", 1)[-1].lower()


def clean_css(text: str) -> str:
    """Removes every reference from CSS that would load something from outside the document.

    :param text: Content of a ``<style>`` element or a ``style`` attribute.
    :return: The CSS without ``@import``, ``@font-face`` and ``url()`` other than ``#…``.
    """
    text = CSS_IMPORT.sub("", text)
    text = CSS_FONT_FACE.sub("", text)
    return CSS_EXTERNAL_URL.sub("none", text)


def is_local_reference(element_name: str, attribute: str, value: str) -> bool:
    """Tells whether a link attribute stays inside the document.

    :param element_name: Local name of the element carrying the attribute.
    :param attribute: Local name of the attribute.
    :param value: Its value.
    :return: ``True`` for a fragment (``#id``) and for non-link attributes. ``data:`` URIs are
        no local reference: they can carry a huge raster image or a whole nested document. An
        ``<image>`` never keeps an ``href``, not even ``#id``: it can only name a picture.
    """
    if attribute != "href":
        return True
    if element_name == "image":
        return False
    return value.strip().startswith("#")


def clean_element(element: ET.Element) -> None:
    """Cleans an element and its children in place.

    :param element: Element of the parsed SVG.
    """
    for child in list(element):
        if not isinstance(child.tag, str) or local_name(child.tag) in FORBIDDEN_ELEMENTS:
            element.remove(child)
            continue
        clean_element(child)
    for name in list(element.attrib):
        attribute = local_name(name)
        value = element.attrib[name]
        if attribute.startswith("on") or not is_local_reference(
            local_name(element.tag), attribute, value
        ):
            del element.attrib[name]
        elif attribute != "href":
            # fill, stroke, mask, filter, clip-path, marker-* and style may all hold ``url()``
            element.attrib[name] = clean_css(value)
    if local_name(element.tag) == "style" and element.text:
        element.text = clean_css(element.text)


def multiplying_references(element: ET.Element, targets: dict[str, ET.Element]) -> bool:
    """Tells whether a subtree has a reference that draws other content again.

    :param element: Root of the subtree, itself included.
    :param targets: All elements by ``id``.
    :return: ``True`` for a ``<use>`` or a ``url(#id)`` to a pattern, mask, clip path, marker or
        filter inside the subtree.
    """
    for node in element.iter():
        if local_name(node.tag) == "use":
            return True
        for name, value in node.attrib.items():
            if local_name(name) == "href":
                continue
            for target_id in CSS_URL_REFERENCE.findall(value):
                target = targets.get(target_id)
                if target is not None and local_name(target.tag) in MULTIPLYING_TARGETS:
                    return True
    return False


def subtree_size(element: ET.Element) -> int:
    """Counts an element and everything below it.

    :param element: Root of the subtree.
    :return: Number of elements.
    """
    return sum(1 for _ in element.iter())


def limit_work(root: ET.Element) -> None:
    """Rejects an SVG whose drawing cost can explode (a fan of nested references).

    Each reference must point to content without further multiplying references, and the
    elements drawn in total (the direct ones plus the target subtree of every reference) stay
    below ``MAX_DRAWN``, so the cost is bounded and not exponential in the nesting.

    :param root: Root of the cleaned SVG.
    :raises UnprintableSvg: When it has too many elements or ``<use>``, duplicate ``id`` values
        (MuPDF resolves the first, a decoy could hide a nested reference), nested references or
        too much drawn content.
    """
    nodes = list(root.iter())
    if len(nodes) > MAX_ELEMENTS:
        raise UnprintableSvg("SVG has too many elements")
    uses = [node for node in nodes if local_name(node.tag) == "use"]
    if len(uses) > MAX_USES:
        raise UnprintableSvg("SVG has too many <use> elements")
    targets: dict[str, ET.Element] = {}
    for node in nodes:
        if "id" in node.attrib:
            if node.attrib["id"] in targets:
                raise UnprintableSvg("SVG has duplicate ids")
            targets[node.attrib["id"]] = node
    drawn = len(nodes)
    for node in nodes:
        references = []
        for name, value in node.attrib.items():
            if local_name(name) == "href" and local_name(node.tag) == "use":
                references.append(targets.get(value.strip().lstrip("#")))
            else:
                for target_id in CSS_URL_REFERENCE.findall(value):
                    target = targets.get(target_id)
                    if target is not None and local_name(target.tag) in MULTIPLYING_TARGETS:
                        references.append(target)
        for target in references:
            if target is None:
                continue
            if multiplying_references(target, targets):
                raise UnprintableSvg("SVG has nested references")
            drawn += subtree_size(target)
        if drawn > MAX_DRAWN:
            raise UnprintableSvg("SVG draws too much")


def sanitize_svg(content: bytes) -> bytes:
    """Parses an SVG safely and removes everything active or external.

    :param content: The uploaded file.
    :return: A cleaned SVG document.
    :raises UnprintableSvg: When it is no well-formed SVG, declares entities, or is nested too
        deeply to read.
    """
    # Editors write ``<!DOCTYPE svg PUBLIC …>``, so a DOCTYPE alone is fine (#832). It is harmless:
    # expat does not fetch the external DTD, entity declarations (the real risk) are still refused,
    # and ``ET.tostring`` below writes no DOCTYPE, so MuPDF never sees one.
    try:
        root = SafeET.fromstring(
            content, forbid_dtd=False, forbid_entities=True, forbid_external=True
        )
        if local_name(root.tag) != "svg":
            raise UnprintableSvg("not an SVG document")
        clean_element(root)
        limit_work(root)
    except UnprintableSvg:
        raise
    except (DefusedXmlException, ET.ParseError, RecursionError, ValueError) as error:
        raise UnprintableSvg(f"SVG rejected: {type(error).__name__}") from error
    ET.register_namespace("", SVG_NAMESPACE)
    ET.register_namespace("xlink", XLINK_NAMESPACE)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def rasterize_svg(content: bytes, edge: int) -> bytes:
    """Draws an SVG logo as a PNG with transparent background.

    :param content: The uploaded SVG; it is cleaned with ``sanitize_svg`` first.
    :param edge: Pixels on the long edge of the PNG, at most ``MAX_EDGE``.
    :return: The PNG.
    :raises UnprintableSvg: When the SVG is unsafe, empty or MuPDF cannot draw it.
    """
    cleaned = sanitize_svg(content)
    try:
        document = pymupdf.open(stream=cleaned, filetype="svg")
        rect = document[0].rect
        longest = max(rect.width, rect.height)
        if not 0 < longest < float("inf") or min(rect.width, rect.height) <= 0:
            raise UnprintableSvg("SVG has no size")
        zoom = min(edge, MAX_EDGE) / longest
        pixmap = document[0].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=True)
        return pixmap.tobytes("png")
    except UnprintableSvg:
        raise
    except Exception as error:  # MuPDF raises its own error classes (FzErrorBase)
        raise UnprintableSvg(f"SVG not drawable: {type(error).__name__}") from error
